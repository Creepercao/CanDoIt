"""Local e-commerce support workflow using synthetic shop data."""

from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
from textwrap import dedent, indent
import unicodedata
from uuid import UUID, uuid4, uuid5

from backend.chunking import prepare_document
from backend.hierarchy import HierarchyView, _payload, _snapshot_id


DEMO_DATE = date(2026, 11, 23)
PRODUCTS = {"cream": "舒缓面霜", "cleanser": "氨基酸洁面"}
CHANNELS = {"web": "品牌商城", "live": "直播间"}
ORDERS = {
    "DEMO-1001": {"buyer": "a", "product": "cream", "channel": "web", "purchased": "2026-11-02",
                  "status": "已发货", "shipping": "模拟物流已揽收，尚无预计送达时间。"},
    "DEMO-1002": {"buyer": "a", "product": "cleanser", "channel": "web", "purchased": "2026-11-21",
                  "status": "待发货", "shipping": "暂无物流记录。"},
    "DEMO-2001": {"buyer": "b", "product": "cream", "channel": "live", "purchased": "2026-11-20",
                  "status": "已签收", "shipping": "模拟物流显示订单已签收。"},
}
RULES = (
    ("gift-nov-old", "gift", "品牌商城满赠", "web", None, "2026-11-01", "2026-11-15",
     "活动期间单笔实付满 299 元赠旅行装一份，以订单结算页显示为准。"),
    ("gift-nov-current", "gift", "品牌商城满赠", "web", None, "2026-11-15", "2026-12-01",
     "活动期间单笔实付满 399 元赠旅行装一份，以订单结算页显示为准。"),
    ("gift-live", "gift", "直播间满赠", "live", None, "2026-11-01", "2026-12-01",
     "活动期间直播间单笔实付满 499 元赠旅行装一份，以订单结算页显示为准。"),
    ("returns-web", "returns", "品牌商城退换处理", "web", None, "2026-11-01", None,
     "通过订单详情提交退换申请，由人工根据商品状态和订单记录核实。"),
    ("returns-live", "returns", "直播间退换处理", "live", None, "2026-11-01", None,
     "从直播间订单详情提交售后申请，由人工核实。"),
    ("cream-info", "product", "舒缓面霜规格", None, "cream", "2026-11-01", None,
     "舒缓面霜为 50 克罐装，商品详情页可查看完整配料表。"),
    ("cleanser-info", "product", "氨基酸洁面规格", None, "cleanser", "2026-11-01", None,
     "氨基酸洁面为 100 毫升软管装，商品详情页可查看完整配料表。"),
)
TOPIC_TERMS = {
    "gift": ("赠品", "满赠", "活动", "满多少", "赠送", "送旅行装", "优惠"),
    "returns": ("退货", "换货", "退款", "退换", "拆封"),
    "product": ("规格", "容量", "多少克", "多少毫升", "配料", "净含量"),
}
TOPIC_QUERIES = {"gift": "满赠", "returns": "退换处理", "product": "规格"}
ORDER_PATTERN = re.compile(r"(?<![A-Z0-9-])DEMO-\d{4}(?![A-Z0-9-])", re.ASCII)
SHIPPING_TERMS = ("物流", "发货", "运单", "签收", "订单状态", "到哪")
HANDOFF_TERMS = ("过敏", "不适", "红肿", "刺痛", "呼吸困难", "起疹", "投诉", "申请退款", "申请退货",
                 "转人工", "人工客服", "找人工", "联系人工", "需要人工")


def visible_order(buyer, order_id):
    order = ORDERS.get(order_id)
    if order is None or order["buyer"] != buyer:
        return None
    return {"id": order_id, "product": PRODUCTS[order["product"]], "channel": CHANNELS[order["channel"]],
            **{key: order[key] for key in ("purchased", "status", "shipping")}}


def needs_handoff(text):
    return text.strip().rstrip("。？！?!") == "人工" or any(term in text for term in HANDOFF_TERMS)


def unavailable_order():
    return {"kind": "unavailable", "text": "当前体验身份下查不到该订单，请核对订单号。"}


@lru_cache(maxsize=12)
def _rule_view(rules):
    records = []
    for rule_id, _, title, _, _, _, _, body in rules:
        body_lines = indent(body, "    ") if "\n" in body else body
        content = f"# {title}\n{body_lines}"
        snapshot = prepare_document(content, rule_id, max_chars=max(1000, len(content)))
        records.append({"id": _snapshot_id(_payload(snapshot)), "source": rule_id,
                        "document_id": snapshot["document"]["id"], "snapshot": snapshot})
    return HierarchyView(records)


def answer_message(buyer, message, product, channel, *, rules=RULES, as_of=DEMO_DATE):
    text = unicodedata.normalize("NFKC", message).strip()
    identifiers = list(dict.fromkeys(ORDER_PATTERN.findall(text.upper())))
    if len(identifiers) > 1:
        return {"kind": "clarify", "text": "请一次提供一个订单号。"}
    order_id = identifiers[0] if identifiers else None
    order = visible_order(buyer, order_id)

    # Unstructured comments can request a human, but cannot trigger refunds or order writes.
    if needs_handoff(text):
        return {"kind": "handoff", "text": "这条反馈需要人工接手。你可以提交售后工单，并补充需要客服了解的情况。",
                "order_id": order_id if order else None}
    if order_id and order is None:
        return unavailable_order()

    topics = [topic for topic, terms in TOPIC_TERMS.items() if any(term in text for term in terms)]
    if len(topics) > 1:
        return {"kind": "clarify", "text": "请先选择一项咨询：活动赠品、退换规则或商品规格。"}
    historical = any(term in text for term in ("下单时", "购买时", "买的时候"))
    shipping = any(term in text for term in SHIPPING_TERMS)
    if shipping and topics:
        return {"kind": "clarify", "text": "请分开咨询订单物流和商品或活动规则。"}
    if historical or shipping or (order_id is not None and not topics):
        if order_id is None:
            return {"kind": "clarify", "text": "请在问题中带上你的模拟订单号。"}
        if not historical or not topics:
            return {"kind": "order", "text": f"订单 {order_id} 当前{order['status']}。{order['shipping']}", "order": order}
    if not topics:
        return {"kind": "clarify", "text": "我可以帮你查活动赠品、商品规格、退换规则或订单物流。也可以输入“转人工”。"}

    topic = topics[0]
    effective_date = order["purchased"] if historical else as_of.isoformat()
    mentioned_products = [key for key, name in PRODUCTS.items() if name in text]
    mentioned_channels = [key for key, name in CHANNELS.items() if name in text]
    if len(mentioned_products) > 1 or len(mentioned_channels) > 1:
        return {"kind": "clarify", "text": "请一次咨询一个商品和渠道。"}
    if order:
        product = ORDERS[order_id]["product"]
        channel = ORDERS[order_id]["channel"]
        if (mentioned_products and product not in mentioned_products) or (mentioned_channels and channel not in mentioned_channels):
            return {"kind": "clarify", "text": "问题里的商品或渠道与订单记录不一致，请核对后再问。"}
    else:
        product = mentioned_products[0] if mentioned_products else product
        channel = mentioned_channels[0] if mentioned_channels else channel
    eligible = tuple(rule for rule in rules if rule[1] == topic
                     and rule[3] in (None, channel) and rule[4] in (None, product)
                     and rule[5] <= effective_date and (rule[6] is None or effective_date < rule[6]))
    if len(eligible) != 1:
        return {"kind": "handoff", "text": "未找到唯一适用的规则，可以请人工客服核实。", "order_id": order_id if order else None}
    rule_id, _, title, _, _, starts_at, ends_at, _ = eligible[0]
    hit = _rule_view(eligible).search(TOPIC_QUERIES[topic], top_k=1)
    if not hit:
        return {"kind": "handoff", "text": "暂时取不到规则原文，可以请人工客服核实。", "order_id": order_id if order else None}
    excerpt = dedent(hit[0]["text"].partition("\n")[2])
    return {"kind": "policy", "text": excerpt, "citation": {"title": title, "rule_id": rule_id,
            "start": starts_at, "end": ends_at, "effective_date": effective_date,
            "snapshot_id": hit[0]["snapshot_id"], "chunk_id": hit[0]["id"], "excerpt": excerpt}}


AFTER_SALE_LABELS = {"submitted": "申请已提交", "reviewing": "人工审核中", "completed": "处理完成"}
ORDER_FOLLOW_UP = re.compile(r"^(那|这单|该订单|这个订单)")
PROGRESS_TERMS = ("售后进度", "申请进度", "退款进度", "退货进度")
MIXED_JOIN = re.compile(r"[。？！?!；;]|(?:顺便|顺带|另外|再问|还想问|还有就是|以及)")
SHIPPING_SIGNAL = re.compile(r"物流|发货|运单|揽收|签收|出(?:了)?仓|包裹到哪")
RETURN_SIGNAL = re.compile(r"退换|退货|退款|换货|寄回|退回|能退|可以退")


def has_mixed_shipping_and_returns(text):
    """Recognize distinct logistics and returns questions across clause boundaries."""
    parts = MIXED_JOIN.split(text)
    return (any(SHIPPING_SIGNAL.search(part) and not RETURN_SIGNAL.search(part) for part in parts)
            and any(RETURN_SIGNAL.search(part) for part in parts))


def conversation_turn(buyer, message, product, channel, state, rules, after_sales, *, as_of=DEMO_DATE):
    """Resolve carried order/question context without trusting client-side IDs."""
    text = unicodedata.normalize("NFKC", message).strip()
    identifiers = list(dict.fromkeys(ORDER_PATTERN.findall(text.upper())))
    explicit = identifiers[0] if len(identifiers) == 1 else None
    owned = explicit if visible_order(buyer, explicit) else None
    last_order = state.get("order_id") if not identifiers else owned
    request = text
    if owned and state.get("pending") and text.upper().rstrip("。？！?!") == explicit:
        request = f"{state['pending']} {owned}"
    elif last_order and not identifiers and (ORDER_FOLLOW_UP.match(text) or any(
        word in text for word in ("下单时", "购买时", "买的时候", "物流", "发货", *PROGRESS_TERMS)
    )):
        request = f"{text} {last_order}"

    if any(word in text for word in ("能退", "可以退", "能不能退")):
        request += " 退换"
    uses_progress = any(word in request for word in PROGRESS_TERMS)
    if uses_progress and len(identifiers) <= 1 and not needs_handoff(request):
        if last_order is None:
            reply = unavailable_order() if explicit else {
                "kind": "clarify", "text": "请在问题中带上你的模拟订单号。"}
        else:
            item = after_sales.get(last_order)
            reply = {"kind": "after_sale", "text": (
                f"订单 {last_order} 的售后状态为{AFTER_SALE_LABELS[item['status']]}。" if item else
                f"订单 {last_order} 暂无售后申请。"), "after_sale": item}
    else:
        reply = answer_message(buyer, request, product, channel, rules=rules, as_of=as_of)

    next_state = {"order_id": last_order}
    if reply["kind"] == "clarify" and reply["text"] == "请在问题中带上你的模拟订单号。":
        next_state["pending"] = request
    elif state.get("pending") and explicit and not owned and reply["kind"] == "unavailable":
        next_state["pending"] = state["pending"]
    return reply, next_state


INTENT_HINTS = {
    "gift": "赠品", "past_gift": "下单时赠品", "shipping": "物流", "returns": "退换",
    "progress": "售后进度", "product": "规格",
}
GIFT_CHECKS = ["订单实付金额", "赠品出库记录"]


def support_turn(buyer, message, product, channel, state, rules, after_sales, classification, *, as_of=DEMO_DATE):
    label, source = classification
    args = (product, channel, state, rules, after_sales)
    reply, next_state = conversation_turn(buyer, message, *args, as_of=as_of)
    text = unicodedata.normalize("NFKC", message).strip()
    ids = list(dict.fromkeys(ORDER_PATTERN.findall(text.upper())))
    order_only = ORDER_PATTERN.fullmatch(text.upper().rstrip("。？！?!"))
    pending_gift = bool(order_only and state.get("gift_query"))
    if pending_gift:
        label = "missing_gift"
    needs_intent = (
        reply["kind"] == "order"
        or (label == "past_gift" and reply["kind"] == "policy")
        or (reply["kind"] == "clarify" and reply["text"].startswith("我可以帮你查"))
    )
    if len(ids) > 1 or needs_handoff(text) or reply["kind"] == "unavailable":
        if pending_gift and reply["kind"] == "unavailable":
            next_state["gift_query"] = state["gift_query"]
    elif has_mixed_shipping_and_returns(text):
        reply = {"kind": "clarify", "text": "你提到了几件事，希望我先帮你查哪一件？"}
        next_state.pop("pending", None)
        source = "rules"
    elif any(term in text for term in (*PROGRESS_TERMS, *SHIPPING_TERMS)) and (
        reply["kind"] in ("order", "after_sale") or (reply["kind"] == "clarify" and "pending" in next_state)
    ):
        # A model label must not replace an already resolved operational request.
        source = "rules"
    elif label == "mixed":
        reply = {"kind": "clarify", "text": "你提到了几件事，希望我先帮你查哪一件？"}
        next_state.pop("pending", None)
    elif label == "handoff":
        reply = {"kind": "handoff", "text": "可以请人工客服接手。请确认要提交的工单说明。",
                 "order_id": next_state.get("order_id")}
    elif label == "missing_gift":
        order_id = ids[0] if ids else state.get("order_id")
        query = state["gift_query"] if pending_gift else message
        if not order_id:
            reply = {"kind": "clarify", "text": "我可以查下单时的赠品规则，请提供你的模拟订单号。"}
            next_state = {"gift_query": query}
        else:
            # Keep explicit scope in the question so conflicting channels still require clarification.
            scope = " ".join(name for name in (*PRODUCTS.values(), *CHANNELS.values()) if name in query)
            reply = answer_message(buyer, f"{order_id} {scope} 下单时赠品", product, channel, rules=rules, as_of=as_of)
            if reply["kind"] == "policy":
                reply.update(kind="gift_review", order_id=order_id, checks=list(GIFT_CHECKS),
                             issue=query, text=f"你下单时的规则是：{reply['citation']['excerpt']} "
                             "当前记录缺少订单实付金额和赠品出库记录，还需人工核实。")
    elif label in INTENT_HINTS and needs_intent:
        request = f"{text} {INTENT_HINTS[label]}"
        if not ids and state.get("order_id") and label in ("shipping", "progress", "past_gift", "returns"):
            request += f" {state['order_id']}"
        reply, next_state = conversation_turn(buyer, request, *args, as_of=as_of)
    return {**reply, "intent_source": source}, next_state


def scenario_batch_hash(current, proposed, report):
    content = {key: value for key, value in report.items() if key != "batch_sha256"}
    encoded = json.dumps([current, proposed, content], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def published_batch_scenario_inputs(report):
    return [
        {"id": result["scenario"]["id"], "name": result["scenario"]["name"],
         "as_of": result["evaluation_date"], "buyer": result["buyer"],
         "product": result["product"], "channel": result["channel"],
         "questions": [turn["query"] for turn in result["turns"]]}
        for result in report["results"]
    ]


class SupportStore:
    """Persist demo sessions and handoffs outside the public output directory."""

    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, buyer TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tickets (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
                    request_id TEXT NOT NULL, order_id TEXT, summary TEXT NOT NULL,
                    status TEXT NOT NULL, resolution TEXT, created_at TEXT NOT NULL,
                    UNIQUE (session_id, request_id)
                );
                CREATE TABLE IF NOT EXISTS conversation_state (
                    session_id TEXT PRIMARY KEY REFERENCES sessions(id), state TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_messages (
                    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
                    query TEXT, answer TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS support_messages_session ON support_messages(session_id, id);
                CREATE TABLE IF NOT EXISTS support_staff (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS ticket_sources (
                    ticket_id TEXT PRIMARY KEY REFERENCES tickets(id),
                    message_id INTEGER NOT NULL REFERENCES support_messages(id)
                );
                CREATE INDEX IF NOT EXISTS ticket_sources_message ON ticket_sources(message_id);
                CREATE TABLE IF NOT EXISTS ticket_claims (
                    ticket_id TEXT PRIMARY KEY REFERENCES tickets(id), staff_id TEXT NOT NULL REFERENCES support_staff(id)
                );
                CREATE TABLE IF NOT EXISTS ticket_handoff_notes (
                    id INTEGER PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id),
                    staff_id TEXT NOT NULL REFERENCES support_staff(id), note TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ticket_handoff_notes_ticket ON ticket_handoff_notes(ticket_id, id);
                CREATE TABLE IF NOT EXISTS support_after_sales (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
                    order_id TEXT NOT NULL, ticket_id TEXT UNIQUE NOT NULL REFERENCES tickets(id),
                    UNIQUE (session_id, order_id)
                );
                CREATE TABLE IF NOT EXISTS support_rule_versions (
                    id TEXT PRIMARY KEY, base_rule_id TEXT UNIQUE NOT NULL,
                    starts_at TEXT NOT NULL, ends_at TEXT, body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_rule_drafts (
                    id TEXT PRIMARY KEY, base_rule_id TEXT NOT NULL, starts_at TEXT NOT NULL,
                    ends_at TEXT, body TEXT NOT NULL, published_id TEXT REFERENCES support_rule_versions(id)
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_sources (
                    draft_id TEXT PRIMARY KEY REFERENCES support_rule_drafts(id),
                    source_rule_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_lifecycle (
                    draft_id TEXT PRIMARY KEY REFERENCES support_rule_drafts(id),
                    archived_at TEXT, revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_requests (
                    staff_id TEXT NOT NULL REFERENCES support_staff(id),
                    request_id TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                    draft_id TEXT NOT NULL REFERENCES support_rule_drafts(id),
                    PRIMARY KEY (staff_id, request_id)
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_history (
                    id INTEGER PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES support_rule_drafts(id),
                    staff_id TEXT NOT NULL REFERENCES support_staff(id),
                    action TEXT NOT NULL, recorded_at TEXT NOT NULL, snapshot TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS support_rule_draft_history_draft
                    ON support_rule_draft_history(draft_id, id);
                CREATE TABLE IF NOT EXISTS support_rule_draft_scenarios (
                    id TEXT PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES support_rule_drafts(id),
                    name TEXT NOT NULL, settings TEXT NOT NULL, saved_at TEXT NOT NULL,
                    saved_draft_sha256 TEXT NOT NULL, UNIQUE (draft_id, name)
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_scenario_archives (
                    scenario_id TEXT PRIMARY KEY REFERENCES support_rule_draft_scenarios(id),
                    archived_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_rule_draft_batch_runs (
                    id INTEGER PRIMARY KEY, draft_id TEXT NOT NULL REFERENCES support_rule_drafts(id),
                    batch_sha256 TEXT NOT NULL, saved_at TEXT NOT NULL, report TEXT NOT NULL,
                    UNIQUE (draft_id, batch_sha256)
                );
                CREATE INDEX IF NOT EXISTS support_rule_draft_batch_runs_draft
                    ON support_rule_draft_batch_runs(draft_id, id);
                CREATE INDEX IF NOT EXISTS support_rule_drafts_published ON support_rule_drafts(published_id);
                CREATE TABLE IF NOT EXISTS support_rule_publications (
                    version_id TEXT PRIMARY KEY REFERENCES support_rule_versions(id),
                    staff_id TEXT NOT NULL REFERENCES support_staff(id),
                    published_at TEXT NOT NULL, note TEXT
                );
                CREATE TABLE IF NOT EXISTS support_rule_reviews (
                    version_id TEXT PRIMARY KEY REFERENCES support_rule_publications(version_id),
                    review_sha256 TEXT NOT NULL, report TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS support_rule_publication_batches (
                    version_id TEXT PRIMARY KEY REFERENCES support_rule_publications(version_id),
                    run_id INTEGER NOT NULL REFERENCES support_rule_draft_batch_runs(id)
                );
                CREATE TABLE IF NOT EXISTS support_quality_runs (
                    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, report TEXT NOT NULL
                );
            """)
            with db:
                yield db

    @staticmethod
    def session_id(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_session(self, buyer):
        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?)", (self.session_id(token), buyer))
        return token

    def buyer_for(self, token):
        with self.connect() as db:
            row = db.execute("SELECT buyer FROM sessions WHERE id = ?", (self.session_id(token),)).fetchone()
        return row["buyer"] if row else None

    @staticmethod
    def _tickets(db, session_id):
        return [dict(row) for row in db.execute("""
            SELECT id, order_id, summary, status, resolution, created_at FROM tickets
            WHERE session_id = ? ORDER BY created_at DESC, id DESC
        """, (session_id,))]

    @staticmethod
    def _messages(db, session_id):
        rows = db.execute("""SELECT * FROM (
            SELECT id, query, answer FROM support_messages WHERE session_id = ? ORDER BY id DESC LIMIT 80
        ) ORDER BY id""", (session_id,))
        return [{"id": row["id"], "query": row["query"], "answer": json.loads(row["answer"])} for row in rows]

    @staticmethod
    def _after_sales(db, session_id):
        rows = db.execute("""
            SELECT sale.id, sale.order_id, sale.ticket_id, ticket.summary, ticket.status, ticket.resolution
            FROM support_after_sales sale JOIN tickets ticket ON ticket.id = sale.ticket_id
            WHERE sale.session_id = ? ORDER BY ticket.created_at DESC
        """, (session_id,))
        statuses = {"pending": "submitted", "in_progress": "reviewing", "resolved": "completed"}
        return {row["order_id"]: {**dict(row), "status": statuses[row["status"]]} for row in rows}

    def conversation(self, token):
        session_id = self.session_id(token)
        with self.connect() as db:
            db.execute("BEGIN")
            return {"messages": self._messages(db, session_id), "tickets": self._tickets(db, session_id),
                    "after_sales": list(self._after_sales(db, session_id).values())}

    def ask(self, token, buyer, message, product, channel):
        from backend.customer_intent import classify

        session_id = self.session_id(token)
        active_query = """SELECT tickets.id FROM tickets JOIN ticket_claims ON ticket_claims.ticket_id = tickets.id
                          WHERE session_id = ? AND status = 'in_progress'"""
        with self.connect() as db:
            in_handoff = db.execute(active_query, (session_id,)).fetchone()
        classification = ("unknown", "rules") if in_handoff else classify(message)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(active_query, (session_id,)).fetchone()
            row = db.execute("SELECT state FROM conversation_state WHERE session_id = ?", (session_id,)).fetchone()
            state = json.loads(row["state"]) if row else {}
            progress = any(term in message for term in PROGRESS_TERMS)
            order_only = ORDER_PATTERN.fullmatch(unicodedata.normalize("NFKC", message).upper().rstrip("。？！?!"))
            pending_progress = order_only and any(term in state.get("pending", "") for term in PROGRESS_TERMS)
            if active and (not (progress or pending_progress) or needs_handoff(message)):
                answer = {"kind": "human_pending", "text": "消息已交给人工客服。", "ticket_id": active["id"]}
            else:
                answer, state = support_turn(buyer, message, product, channel, state,
                                             self._rules(db), self._after_sales(db, session_id), classification)
                db.execute("""INSERT INTO conversation_state VALUES (?, ?)
                    ON CONFLICT (session_id) DO UPDATE SET state = excluded.state
                """, (session_id, json.dumps(state)))
            message_row = db.execute("INSERT INTO support_messages (session_id, query, answer) VALUES (?, ?, ?)",
                                     (session_id, message, json.dumps(answer)))
            return {**answer, "message_id": message_row.lastrowid}

    def submit_ticket(self, token, request_id, order_id, summary, message_id=None):
        session_id = self.session_id(token)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if message_id is not None:
                source = db.execute("SELECT answer FROM support_messages WHERE id = ? AND session_id = ?",
                                    (message_id, session_id)).fetchone()
                answer = json.loads(source["answer"]) if source else {}
                if answer.get("kind") != "gift_review" or answer["order_id"] != order_id:
                    raise ValueError("规则依据与当前会话或订单不匹配。")
            columns = "t.id, t.order_id, t.summary, t.status, t.resolution, t.created_at"
            row = db.execute(f"""SELECT {columns}, s.message_id FROM tickets t
                LEFT JOIN ticket_sources s ON t.id = s.ticket_id
                WHERE t.session_id = ? AND t.request_id = ?
            """, (session_id, request_id)).fetchone()
            if row:
                if (row["summary"], row["order_id"], row["message_id"]) != (summary, order_id, message_id):
                    raise ValueError("该提交编号已用于另一份工单。")
                result = dict(row)
                result.pop("message_id")
                return result
            if message_id is not None:
                existing = db.execute(f"""SELECT {columns} FROM ticket_sources s JOIN tickets t ON t.id = s.ticket_id
                    WHERE s.message_id = ? AND t.session_id = ? ORDER BY t.created_at, t.id LIMIT 1
                """, (message_id, session_id)).fetchone()
                if existing:
                    return dict(existing)
            ticket_id = uuid4().hex
            created_at = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO tickets VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?)",
                       (ticket_id, session_id, request_id, order_id, summary, created_at))
            if message_id is not None:
                db.execute("INSERT INTO ticket_sources VALUES (?, ?)", (ticket_id, message_id))
            return {"id": ticket_id, "order_id": order_id, "summary": summary, "status": "pending",
                    "resolution": None, "created_at": created_at}

    def apply_after_sale(self, token, order_id, summary):
        session_id = self.session_id(token)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._after_sales(db, session_id).get(order_id)
            if existing:
                return existing
            sale_id, ticket_id = uuid4().hex, uuid4().hex
            db.execute("INSERT INTO tickets VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?)",
                       (ticket_id, session_id, f"after-sale-{sale_id}", order_id, summary, datetime.now(timezone.utc).isoformat()))
            db.execute("INSERT INTO support_after_sales VALUES (?, ?, ?, ?)", (sale_id, session_id, order_id, ticket_id))
            return self._after_sales(db, session_id)[order_id]

    def start_staff(self):
        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("INSERT INTO support_staff VALUES (?)", (self.session_id(token),))
        return token

    def staff_id(self, token):
        identifier = self.session_id(token)
        with self.connect() as db:
            return identifier if db.execute("SELECT id FROM support_staff WHERE id = ?", (identifier,)).fetchone() else None

    def queue(self, staff_id, *, status=None, search="", with_notes=False, after_sales_only=False):
        conditions = ["(c.staff_id IS NULL OR c.staff_id = ?)"]
        params = [staff_id]
        if status:
            conditions.append("t.status = ?")
            params.append(status)
        if after_sales_only:
            conditions.append("a.id IS NOT NULL")
        if with_notes:
            conditions.append("EXISTS (SELECT 1 FROM ticket_handoff_notes n WHERE n.ticket_id = t.id)")
        if search.strip():
            conditions.append("(instr(lower(t.summary), lower(?)) OR instr(lower(t.order_id), lower(?)) OR instr(t.id, lower(?)))")
            params.extend([search.strip()] * 3)
        with self.connect() as db:
            rows = db.execute(f"""
                SELECT t.id, t.summary, t.order_id, t.status, t.created_at, s.buyer, a.id AS after_sale_id,
                       (SELECT COUNT(*) FROM ticket_handoff_notes n WHERE n.ticket_id = t.id) AS handoff_count
                FROM tickets t JOIN sessions s ON s.id = t.session_id
                LEFT JOIN ticket_claims c ON c.ticket_id = t.id
                LEFT JOIN support_after_sales a ON a.ticket_id = t.id
                WHERE {" AND ".join(conditions)}
                ORDER BY CASE t.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END, t.created_at DESC, t.id
                LIMIT 100
            """, params)
            return [dict(row) for row in rows]

    @staticmethod
    def _ticket(db, ticket_id, staff_id):
        row = db.execute("""
            SELECT t.*, c.staff_id FROM tickets t LEFT JOIN ticket_claims c ON t.id = c.ticket_id WHERE t.id = ?
        """, (ticket_id,)).fetchone()
        if not row or row["staff_id"] not in (None, staff_id):
            raise LookupError("工单不存在或已由其他客服接手。")
        return row

    def ticket_detail(self, ticket_id, staff_id):
        with self.connect() as db:
            db.execute("BEGIN")
            row = self._ticket(db, ticket_id, staff_id)
            buyer = db.execute("SELECT buyer FROM sessions WHERE id = ?", (row["session_id"],)).fetchone()["buyer"]
            messages = self._messages(db, row["session_id"])
            citation = next((item["answer"]["citation"] for item in reversed(messages) if item["answer"].get("citation")), None)
            source = db.execute("""SELECT m.answer FROM ticket_sources s JOIN support_messages m ON m.id = s.message_id
                                WHERE s.ticket_id = ?""", (ticket_id,)).fetchone()
            evidence = json.loads(source["answer"]) if source else {}
            notes = db.execute("""
                SELECT id, substr(staff_id, 1, 12) AS author, note, created_at
                FROM ticket_handoff_notes WHERE ticket_id = ? ORDER BY id DESC
            """, (ticket_id,))
            return {key: row[key] for key in ("id", "summary", "status", "resolution", "created_at")} | {
                "handoff_notes": [dict(note) for note in notes],
                "buyer": buyer, "order": visible_order(buyer, row["order_id"]), "messages": messages,
                "citation": evidence.get("citation", citation), "checks": evidence.get("checks", []),
                "assigned": row["staff_id"] is not None}

    def act_on_ticket(self, ticket_id, staff_id, action, text=None, *, handoff_note=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ticket = self._ticket(db, ticket_id, staff_id)
            session_id = ticket["session_id"]
            if action == "claim":
                if ticket["status"] == "resolved" or db.execute("""
                    SELECT 1 FROM tickets t JOIN ticket_claims c ON t.id = c.ticket_id
                    WHERE t.session_id = ? AND t.id <> ? AND t.status = 'in_progress'
                """, (session_id, ticket_id)).fetchone():
                    raise ValueError("这张工单已结单，或该会话已有客服接手。")
                db.execute("INSERT OR IGNORE INTO ticket_claims VALUES (?, ?)", (ticket_id, staff_id))
                db.execute("UPDATE tickets SET status = 'in_progress' WHERE id = ?", (ticket_id,))
                return
            if ticket["staff_id"] != staff_id or ticket["status"] != "in_progress":
                raise ValueError("请先受理这张工单。")
            if action == "release":
                if handoff_note:
                    db.execute("""
                        INSERT INTO ticket_handoff_notes (ticket_id, staff_id, note, created_at)
                        VALUES (?, ?, ?, ?)
                    """, (ticket_id, staff_id, handoff_note, datetime.now(timezone.utc).isoformat()))
                db.execute("DELETE FROM ticket_claims WHERE ticket_id = ?", (ticket_id,))
                db.execute("UPDATE tickets SET status = 'pending' WHERE id = ?", (ticket_id,))
                answer = {"kind": "system", "text": "工单已回到待受理队列，新的客服接手后会继续处理。",
                          "ticket_id": ticket_id}
            else:
                answer = {"kind": "human", "text": text, "ticket_id": ticket_id, "resolved": action == "resolve"}
            if action == "resolve":
                db.execute("UPDATE tickets SET status = 'resolved', resolution = ? WHERE id = ?", (text, ticket_id))
            db.execute("INSERT INTO support_messages (session_id, query, answer) VALUES (?, NULL, ?)",
                       (session_id, json.dumps(answer)))

    @staticmethod
    def _replace_rule(base, rule_id, start, end, body):
        cutoff = min(base[6], start) if base[6] else start
        return (*base[:6], cutoff, base[7]), (rule_id, *base[1:5], start, end, body)

    @staticmethod
    def _rules(db):
        rules = {rule[0]: rule for rule in RULES}
        for row in db.execute("SELECT * FROM support_rule_versions ORDER BY rowid"):
            base = rules[row["base_rule_id"]]
            rules[base[0]], rules[row["id"]] = SupportStore._replace_rule(
                base, row["id"], row["starts_at"], row["ends_at"], row["body"])
        return tuple(rules.values())

    def rules(self):
        with self.connect() as db:
            return self._rules(db)

    @staticmethod
    def _rule_dict(rule):
        keys = ("id", "topic", "title", "channel", "product", "starts_at", "ends_at", "body")
        return dict(zip(keys, rule))

    @staticmethod
    def _rule_scope(rule):
        return rule[1], rule[3], rule[4]

    @staticmethod
    def _rule_publications(db, version_id=None):
        query = """
            SELECT p.version_id, p.published_at, substr(p.staff_id, 1, 12) AS publisher,
                   p.note, r.review_sha256, s.source_rule_id, b.run_id AS batch_run_id
            FROM support_rule_publications p
            LEFT JOIN support_rule_reviews r ON r.version_id = p.version_id
            LEFT JOIN support_rule_publication_batches b ON b.version_id = p.version_id
            LEFT JOIN support_rule_drafts d ON d.published_id = p.version_id
            LEFT JOIN support_rule_draft_sources s ON s.draft_id = d.id
        """
        rows = db.execute(query + " WHERE p.version_id = ?", (version_id,)) if version_id else db.execute(query)
        fields = ("published_at", "publisher", "note", "review_sha256", "source_rule_id")
        publications = {}
        for row in rows:
            publication = {field: row[field] for field in fields}
            if row["batch_run_id"] is not None:
                publication["batch_run_id"] = row["batch_run_id"]
            publications[row["version_id"]] = publication
        return publications

    @staticmethod
    def _rule_state(rule, day):
        if day < rule[5]:
            return "scheduled"
        if rule[6] is not None and day >= rule[6]:
            return "expired"
        return "active"

    @staticmethod
    def _rule_drafts(db, draft_id=None):
        query = """
            SELECT d.*, s.source_rule_id, lifecycle.archived_at, lifecycle.revision AS lifecycle_revision
            FROM support_rule_drafts d
            LEFT JOIN support_rule_draft_sources s ON s.draft_id = d.id
            LEFT JOIN support_rule_draft_lifecycle lifecycle ON lifecycle.draft_id = d.id
        """
        if draft_id is None:
            return db.execute(query + " ORDER BY d.rowid DESC")
        return db.execute(query + " WHERE d.id = ?", (draft_id,))

    @staticmethod
    def _draft_state(draft, latest_id):
        if draft["published_id"]:
            return "published"
        if draft["archived_at"]:
            return "archived"
        return "ready" if draft["base_rule_id"] == latest_id else "stale"

    def rule_catalog(self, *, as_of=DEMO_DATE):
        day = as_of.isoformat()
        with self.connect() as db:
            db.execute("BEGIN")
            rules = self._rules(db)
            grouped = {}
            for rule in sorted(rules, key=lambda row: row[5]):
                grouped.setdefault(self._rule_scope(rule), []).append(rule[0])
            lineage = {}
            for versions in grouped.values():
                for i, rule_id in enumerate(versions):
                    lineage[rule_id] = {"previous_id": versions[i - 1] if i else None,
                                        "next_id": versions[i + 1] if i + 1 < len(versions) else None,
                                        "replaceable": i == len(versions) - 1,
                                        "latest_id": versions[-1]}
            publications = self._rule_publications(db)
            return {"demo_date": DEMO_DATE.isoformat(), "evaluation_date": day,
                    "versions": [{**self._rule_dict(rule), **lineage[rule[0]],
                                  "state": self._rule_state(rule, day),
                                  "publication": publications.get(rule[0])} for rule in reversed(rules)],
                    "drafts": [{**dict(row), "state": self._draft_state(row, lineage[row["base_rule_id"]]["latest_id"])}
                               for row in self._rule_drafts(db)]}

    def compare_rule_versions(self, first_id, second_id):
        rules = self.rules()
        versions = {rule[0]: rule for rule in rules}
        if first_id not in versions or second_id not in versions:
            raise LookupError("找不到要比对的规则版本。")
        left, right = sorted((versions[first_id], versions[second_id]), key=lambda rule: rule[5])
        scope = self._rule_scope(left)
        if first_id == second_id or self._rule_scope(right) != scope:
            raise ValueError("请选择同一适用范围下的两个不同版本。")
        intermediate = sum(self._rule_scope(rule) == scope and left[5] < rule[5] < right[5] for rule in rules)
        gap = {"starts_at": left[6], "ends_at": right[5]} if not intermediate and left[6] and left[6] < right[5] else None
        return {"previous": self._rule_dict(left), "next": self._rule_dict(right),
                "intermediate_versions": intermediate, "gap": gap,
                "body_changes": self._rule_body_changes(left[7], right[7])}

    @staticmethod
    def _rule_body_changes(before, after):
        old_lines, new_lines = before.splitlines(), after.splitlines()
        changes = []
        for kind, old_start, old_end, new_start, new_end in SequenceMatcher(
                None, old_lines, new_lines, autojunk=False).get_opcodes():
            if kind in ("delete", "replace"):
                changes.append({"kind": "deleted", "lines": old_lines[old_start:old_end]})
            if kind in ("insert", "replace"):
                changes.append({"kind": "added", "lines": new_lines[new_start:new_end]})
            if kind == "equal":
                changes.append({"kind": "unchanged", "lines": new_lines[new_start:new_end]})
        return changes

    def rule_draft_template(self, source_id):
        rules = self.rules()
        source = next((rule for rule in rules if rule[0] == source_id), None)
        if source is None:
            raise LookupError("找不到要沿用的规则版本。")
        latest = self._latest_rule_in_scope(rules, source)
        start = self._next_rule_start(latest).isoformat()
        return {"base_rule_id": latest[0], "source_rule_id": source_id, "title": latest[2],
                "starts_at": start, "ends_at": latest[6] if latest[6] and latest[6] > start else None,
                "body": source[7]}

    @classmethod
    def _latest_rule_in_scope(cls, rules, base):
        scope = cls._rule_scope(base)
        return max((rule for rule in rules if cls._rule_scope(rule) == scope), key=lambda rule: rule[5])

    @staticmethod
    def _next_rule_start(latest):
        latest_start = date.fromisoformat(latest[5])
        if latest_start == date.max:
            raise ValueError("最新版本已使用可选的最晚生效日期。")
        return max(DEMO_DATE, latest_start + timedelta(days=1))

    @classmethod
    def _draft_rebase_plan(cls, draft, latest):
        previous_start = date.fromisoformat(draft["starts_at"])
        start = max(previous_start, cls._next_rule_start(latest))
        end = None
        if draft["ends_at"]:
            duration = date.fromisoformat(draft["ends_at"]) - previous_start
            if duration > date.max - start:
                raise ValueError("顺延后的失效日期超出可选范围。")
            end = (start + duration).isoformat()
        return {"base_rule_id": latest[0], "starts_at": start.isoformat(), "ends_at": end}

    @classmethod
    def _validate_rule_change(cls, rules, base_id, starts_at, ends_at):
        base = next((rule for rule in rules if rule[0] == base_id), None)
        if base is None:
            raise LookupError("找不到要更新的规则版本。")
        if cls._latest_rule_in_scope(rules, base)[0] != base[0]:
            raise ValueError("该规则已有更新版本，请基于最新版本建立草稿。")
        # Existing orders retain the effective rules of their purchase dates.
        if starts_at <= base[5] or starts_at < DEMO_DATE.isoformat() or (ends_at and ends_at <= starts_at):
            raise ValueError("生效日期须晚于上版开始日期且不早于演示日期，失效日期须晚于生效日期。")
        return base

    @classmethod
    def _record_draft_history(cls, db, draft_id, staff_id, action, *, source_entry_id=None):
        draft = cls._rule_drafts(db, draft_id).fetchone()
        fields = ("base_rule_id", "starts_at", "ends_at", "body", "source_rule_id", "archived_at", "published_id")
        snapshot = {key: draft[key] for key in fields}
        if source_entry_id is not None:
            snapshot["source_entry_id"] = source_entry_id
        db.execute("""
            INSERT INTO support_rule_draft_history (draft_id, staff_id, action, recorded_at, snapshot)
            VALUES (?, ?, ?, ?, ?)
        """, (draft_id, staff_id, action, datetime.now(timezone.utc).isoformat(),
              json.dumps(snapshot, ensure_ascii=False)))

    @staticmethod
    def _draft_history_entry(row):
        return {**dict(row), "snapshot": json.loads(row["snapshot"])}

    @classmethod
    def _get_draft_history_entry(cls, db, draft_id, entry_id):
        row = db.execute("""
            SELECT id, action, recorded_at, substr(staff_id, 1, 12) AS operator, snapshot
            FROM support_rule_draft_history WHERE id = ? AND draft_id = ?
        """, (entry_id, draft_id)).fetchone()
        if row is None:
            raise LookupError("找不到该草稿的历史记录。")
        return cls._draft_history_entry(row)

    def draft_history_entry(self, draft_id, entry_id):
        with self.connect() as db:
            return self._get_draft_history_entry(db, draft_id, entry_id)

    def draft_history(self, draft_id, *, limit, before=None):
        with self.connect() as db:
            db.execute("BEGIN")
            if self._rule_drafts(db, draft_id).fetchone() is None:
                raise LookupError("找不到该规则草稿。")
            query = """
                SELECT id, action, recorded_at, substr(staff_id, 1, 12) AS operator, snapshot
                FROM support_rule_draft_history WHERE draft_id = ?
            """
            params = (draft_id,)
            if before is not None:
                query += " AND id < ?"
                params += (before,)
            rows = db.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit + 1)).fetchall()
            return {"entries": [self._draft_history_entry(row) for row in rows[:limit]],
                    "next_before": rows[limit - 1]["id"] if len(rows) > limit else None}

    def compare_draft_history(self, draft_id, entry_id):
        with self.connect() as db:
            db.execute("BEGIN")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该草稿的历史记录。")
            entry = self._get_draft_history_entry(db, draft_id, entry_id)
            before = entry["snapshot"]
            fields = ("base_rule_id", "starts_at", "ends_at", "archived_at", "published_id")
            differences = [
                {"field": key, "previous": before[key], "current": draft[key]}
                for key in fields if before[key] != draft[key]
            ]
            reuse_changes = None
            if not draft["published_id"] and not draft["archived_at"] and before["body"] != draft["body"]:
                rules = self._rules(db)
                try:
                    self._validate_rule_change(rules, draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
                except ValueError:
                    pass
                else:
                    reuse_changes = self._rule_body_changes(draft["body"], before["body"])
            return {"entry": entry, "draft_sha256": self._draft_hash(draft), "field_changes": differences,
                    "published_id": draft["published_id"],
                    "body_changes": self._rule_body_changes(before["body"], draft["body"]),
                    "reuse_body_changes": reuse_changes}

    def reuse_draft_history_body(self, draft_id, entry_id, reviewed_hash, *, staff_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            self._require_unarchived(draft)
            if draft["published_id"]:
                raise ValueError("已发布的草稿不能替换正文。")
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿已被更新，请重新打开后核对正文。")
            entry = self._get_draft_history_entry(db, draft_id, entry_id)
            self._validate_rule_change(self._rules(db), draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
            body = entry["snapshot"]["body"]
            if body == draft["body"]:
                return
            db.execute("UPDATE support_rule_drafts SET body = ? WHERE id = ?", (body, draft_id))
            self._advance_draft_revision(db, draft_id)
            self._record_draft_history(db, draft_id, staff_id, "reused_body", source_entry_id=entry_id)

    def save_rule_draft(self, base_id, starts_at, ends_at, body, draft_id=None, *,
                        staff_id, reviewed_hash=None, source_rule_id=None, creation_key=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if creation_key is not None:
                payload = [base_id, starts_at, ends_at, body, source_rule_id]
                payload_hash = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()
                existing = db.execute("""
                    SELECT draft_id, payload_sha256 FROM support_rule_draft_requests
                    WHERE staff_id = ? AND request_id = ?
                """, creation_key).fetchone()
                if existing:
                    if existing["payload_sha256"] != payload_hash:
                        raise ValueError("此保存请求已使用，请以新请求提交修改后的草稿。")
                    return existing["draft_id"]
            if draft_id:
                previous = self._rule_drafts(db, draft_id).fetchone()
                if previous is None:
                    raise LookupError("找不到该规则草稿。")
                self._require_unarchived(previous)
                if previous["published_id"] or previous["base_rule_id"] != base_id:
                    raise ValueError("该草稿已发布，或拟更新的规则版本不匹配。")
                if self._draft_hash(previous) != reviewed_hash:
                    raise ValueError("草稿已被更新，请从草稿列表重新打开后编辑。")
                if source_rule_id is not None and source_rule_id != previous["source_rule_id"]:
                    raise ValueError("已保存草稿的正文来源不能修改。")
            rules = self._rules(db)
            base = self._validate_rule_change(rules, base_id, starts_at, ends_at)
            if source_rule_id is not None:
                source = next((rule for rule in rules if rule[0] == source_rule_id), None)
                if source is None or self._rule_scope(source) != self._rule_scope(base):
                    raise ValueError("正文来源须为同一适用范围的已发布版本。")
            if draft_id:
                if (previous["starts_at"], previous["ends_at"], previous["body"]) == (starts_at, ends_at, body):
                    return draft_id
                db.execute("UPDATE support_rule_drafts SET starts_at = ?, ends_at = ?, body = ? WHERE id = ?",
                           (starts_at, ends_at, body, draft_id))
                self._advance_draft_revision(db, draft_id)
                self._record_draft_history(db, draft_id, staff_id, "edited")
            else:
                draft_id = uuid4().hex
                db.execute("INSERT INTO support_rule_drafts VALUES (?, ?, ?, ?, ?, NULL)",
                           (draft_id, base_id, starts_at, ends_at, body))
                if source_rule_id is not None:
                    db.execute("INSERT INTO support_rule_draft_sources VALUES (?, ?)", (draft_id, source_rule_id))
                if creation_key is not None:
                    db.execute("INSERT INTO support_rule_draft_requests VALUES (?, ?, ?, ?)",
                               (*creation_key, payload_hash, draft_id))
                self._record_draft_history(db, draft_id, staff_id, "created")
        return draft_id

    @staticmethod
    def _require_unarchived(draft):
        if draft["archived_at"]:
            raise ValueError("草稿已归档，请恢复后再操作。")

    @staticmethod
    def _advance_draft_revision(db, draft_id, archived_at=None):
        db.execute("""
            INSERT INTO support_rule_draft_lifecycle (draft_id, archived_at, revision) VALUES (?, ?, 1)
            ON CONFLICT(draft_id) DO UPDATE SET archived_at = excluded.archived_at, revision = revision + 1
        """, (draft_id, archived_at))

    def set_rule_draft_archived(self, draft_id, reviewed_hash, archived, *, staff_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            if draft["published_id"]:
                raise ValueError("已发布的草稿不能变更归档状态。")
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿已被更新，请重新打开后操作。")
            if bool(draft["archived_at"]) == archived:
                return
            timestamp = datetime.now(timezone.utc).isoformat() if archived else None
            self._advance_draft_revision(db, draft_id, timestamp)
            self._record_draft_history(db, draft_id, staff_id, "archived" if archived else "restored")

    def rebase_rule_draft(self, draft_id, reviewed_hash, target_id, *, staff_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            self._require_unarchived(draft)
            if draft["published_id"]:
                raise ValueError("已发布的草稿不能调整基准。")
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿已被更新，请重新打开后调整基准。")
            rules = self._rules(db)
            base = next(rule for rule in rules if rule[0] == draft["base_rule_id"])
            latest = self._latest_rule_in_scope(rules, base)
            if latest[0] != target_id or latest[0] == base[0]:
                raise ValueError("规则基准已变化，请重新打开草稿核对。")
            plan = self._draft_rebase_plan(draft, latest)
            self._validate_rule_change(rules, target_id, plan["starts_at"], plan["ends_at"])
            db.execute("UPDATE support_rule_drafts SET base_rule_id = ?, starts_at = ?, ends_at = ? WHERE id = ?",
                       (target_id, plan["starts_at"], plan["ends_at"], draft_id))
            self._advance_draft_revision(db, draft_id)
            self._record_draft_history(db, draft_id, staff_id, "rebased")

    def preview_rule(self, draft_id):
        with self.connect() as db:
            db.execute("BEGIN")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            rules = self._rules(db)
            base = next(rule for rule in rules if rule[0] == draft["base_rule_id"])
            latest = self._latest_rule_in_scope(rules, base)
            impact = None
            rebase = None
            comparison_base = base
            if not draft["published_id"] and not draft["archived_at"]:
                try:
                    self._validate_rule_change(rules, base[0], draft["starts_at"], draft["ends_at"])
                except ValueError as exc:
                    impact = {"publishable": False, "reason": str(exc)}
                    if latest[0] != base[0]:
                        comparison_base = latest
                        try:
                            rebase = self._draft_rebase_plan(draft, latest)
                        except ValueError as problem:
                            impact["reason"] = str(problem)
                else:
                    previous, _ = self._replace_rule(base, draft["id"], draft["starts_at"], draft["ends_at"], draft["body"])
                    impact = {"publishable": True, "old_ends_at": previous[6], "new_starts_at": draft["starts_at"],
                              "gap": {"starts_at": previous[6], "ends_at": draft["starts_at"]}
                              if previous[6] < draft["starts_at"] else None}
            version_id = draft["published_id"]
            publication = self._rule_publications(db, version_id).get(version_id) if version_id else None
            return {"draft": dict(draft), "draft_sha256": self._draft_hash(draft), "previous": self._rule_dict(base),
                    "impact": impact, "rebase": rebase, "state": self._draft_state(draft, latest[0]),
                    "comparison_base_id": comparison_base[0],
                    "body_changes": self._rule_body_changes(comparison_base[7], draft["body"]),
                    "publication": publication,
                    "published": next((self._rule_dict(rule) for rule in rules if rule[0] == draft["published_id"]), None)}

    @staticmethod
    def _draft_hash(draft):
        content = [draft[key] for key in ("id", "base_rule_id", "starts_at", "ends_at", "body")]
        if draft["source_rule_id"] is not None:
            content.append(draft["source_rule_id"])
        if draft["lifecycle_revision"] is not None:
            content.append(draft["lifecycle_revision"])
        return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()

    @classmethod
    def _draft_for_replay(cls, db, draft_id):
        draft = cls._rule_drafts(db, draft_id).fetchone()
        if draft is None:
            raise LookupError("找不到该规则草稿。")
        cls._require_unarchived(draft)
        if draft["published_id"]:
            raise ValueError("该草稿已发布，无法试算发布前影响。")
        return draft

    @staticmethod
    def _draft_scenario(row):
        data = dict(row)
        return {**json.loads(data.pop("settings")), **data}

    @staticmethod
    def _draft_scenario_rows(db, draft_id, scenario_id=None):
        query = """
            SELECT s.*, a.archived_at FROM support_rule_draft_scenarios s
            LEFT JOIN support_rule_draft_scenario_archives a ON a.scenario_id = s.id
            WHERE s.draft_id = ?
        """
        if scenario_id is None:
            return db.execute(query + " ORDER BY s.rowid DESC", (draft_id,))
        return db.execute(query + " AND s.id = ?", (draft_id, scenario_id))

    @classmethod
    def _get_draft_scenario(cls, db, draft_id, scenario_id):
        row = cls._draft_scenario_rows(db, draft_id, scenario_id).fetchone()
        if row is None:
            raise LookupError("找不到该草稿的试跑场景。")
        return cls._draft_scenario(row)

    def draft_scenarios(self, draft_id):
        with self.connect() as db:
            db.execute("BEGIN")
            if self._rule_drafts(db, draft_id).fetchone() is None:
                raise LookupError("找不到该规则草稿。")
            return [self._draft_scenario(row) for row in self._draft_scenario_rows(db, draft_id)]

    def save_draft_scenario(self, draft_id, reviewed_hash, name, settings):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._draft_for_replay(db, draft_id)
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿已更新，请重新打开后保存场景。")
            self._validate_rule_change(self._rules(db), draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
            scenario_id = uuid4().hex
            saved_at = datetime.now(timezone.utc).isoformat()
            cursor = db.execute("""
                INSERT INTO support_rule_draft_scenarios (id, draft_id, name, settings, saved_at, saved_draft_sha256)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(draft_id, name) DO NOTHING
            """, (scenario_id, draft_id, name, json.dumps(settings, ensure_ascii=False), saved_at, reviewed_hash))
            if not cursor.rowcount:
                raise ValueError("此草稿已有同名场景，请更换名称。")
            return self._get_draft_scenario(db, draft_id, scenario_id)

    def set_draft_scenario_archived(self, draft_id, scenario_id, archived):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._draft_for_replay(db, draft_id)
            self._get_draft_scenario(db, draft_id, scenario_id)
            if archived:
                db.execute("""
                    INSERT INTO support_rule_draft_scenario_archives (scenario_id, archived_at)
                    VALUES (?, ?) ON CONFLICT(scenario_id) DO NOTHING
                """, (scenario_id, datetime.now(timezone.utc).isoformat()))
            else:
                db.execute("DELETE FROM support_rule_draft_scenario_archives WHERE scenario_id = ?", (scenario_id,))
            return self._get_draft_scenario(db, draft_id, scenario_id)

    def restore_draft_scenarios(self, draft_id, reviewed_hash, scenario_ids, restore_archives):
        """Check the reviewed selection and restore only explicitly approved archives."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._draft_for_replay(db, draft_id)
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿已更新，请重新打开后恢复场景。")
            self._validate_rule_change(self._rules(db), draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
            if not restore_archives.keys() <= set(scenario_ids):
                raise ValueError("只能恢复本次已选中的场景。")
            scenarios = [self._get_draft_scenario(db, draft_id, key) for key in scenario_ids]
            for scenario in scenarios:
                if scenario["archived_at"] != restore_archives.get(scenario["id"]):
                    raise ValueError("场景归档状态已变化，请刷新后重新确认。")
            db.executemany("""
                DELETE FROM support_rule_draft_scenario_archives WHERE scenario_id = ? AND archived_at = ?
            """, restore_archives.items())
            return [{**scenario, "archived_at": None} for scenario in scenarios]

    def _scenario_import_plan(self, db, draft_id, reviewed_hash, version_id, scenario_ids, date_mode, overrides=None):
        draft = self._draft_for_replay(db, draft_id)
        if self._draft_hash(draft) != reviewed_hash:
            raise ValueError("草稿已更新，请重新打开后导入。")
        rules = self._rules(db)
        base = self._validate_rule_change(rules, draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
        batch = self._published_rule_batch(db, version_id)
        if batch is None:
            raise LookupError("该规则版本没有绑定批量复测。")
        source = next(rule for rule in rules if rule[0] == version_id)
        if self._rule_scope(base) != self._rule_scope(source):
            raise ValueError("只能导入与草稿适用范围一致的规则场景。")
        run_id, report = batch
        inputs = {item["id"]: item for item in published_batch_scenario_inputs(report)}
        if any(scenario_id not in inputs for scenario_id in scenario_ids):
            raise LookupError("发布附件中找不到所选场景。")
        source_start = date.fromisoformat(source[5])
        draft_start = date.fromisoformat(draft["starts_at"])
        # Later publications can shorten the catalog entry. Replay uses the window originally tested.
        original_end = db.execute("SELECT ends_at FROM support_rule_versions WHERE id = ?", (version_id,)).fetchone()[0]
        overrides = overrides or {}
        if overrides.keys() - set(scenario_ids):
            raise ValueError("只能调整已选场景的日期。")
        offsets = {"keep": timedelta(0), "shift": draft_start - source_start}
        if original_end and draft["ends_at"]:
            offsets["shift_end"] = date.fromisoformat(draft["ends_at"]) - date.fromisoformat(original_end)
        planned = []
        for scenario_id in scenario_ids:
            scenario = inputs[scenario_id]
            mode = overrides.get(scenario_id, date_mode)
            if mode not in offsets:
                raise ValueError("按失效日平移需要来源规则和目标草稿都设置失效日。")
            try:
                target_date = date.fromisoformat(scenario["as_of"]) + offsets[mode]
            except OverflowError as exc:
                raise ValueError("调整后的模拟日期超出可选范围。") from exc
            planned.append({**scenario, "target_as_of": target_date.isoformat(), "date_mode": mode})
        return {"run_id": run_id, "source_starts_at": source[5], "source_ends_at": original_end,
                "draft_starts_at": draft["starts_at"], "draft_ends_at": draft["ends_at"],
                "scenarios": planned}

    @staticmethod
    def _scenario_date_boundaries(as_of, starts_at, ends_at):
        day = date.fromisoformat(as_of)
        start_delta = (day - date.fromisoformat(starts_at)).days
        end_delta = (day - date.fromisoformat(ends_at)).days if ends_at else None
        return [name for name, matches in (
            ("before_start", start_delta == -1), ("starts", start_delta == 0),
            ("last_active", end_delta == -1), ("ends", end_delta == 0),
        ) if matches]

    @staticmethod
    def _imported_scenario_id(draft_id, run_id, scenario):
        identity = f"{run_id}:{scenario['id']}"
        if scenario["target_as_of"] != scenario["as_of"]:
            identity += f":{scenario['target_as_of']}"
        return uuid5(UUID(hex=draft_id), identity).hex

    def preview_published_scenario_import(self, draft_id, reviewed_hash, version_id, scenario_ids, date_mode, overrides=None):
        with self.connect() as db:
            db.execute("BEGIN")
            plan = self._scenario_import_plan(db, draft_id, reviewed_hash, version_id, scenario_ids, date_mode, overrides)
            plan["scenarios"] = [{key: scenario[key] for key in ("id", "name", "as_of", "target_as_of", "date_mode")}
                                 for scenario in plan["scenarios"]]
            for row in plan["scenarios"]:
                scenario_id = self._imported_scenario_id(draft_id, plan["run_id"], row)
                existing = self._draft_scenario_rows(db, draft_id, scenario_id).fetchone()
                if existing:
                    origin = json.loads(existing["settings"]).get("imported_from", {})
                    row["existing_scenario"] = {"id": scenario_id, "name": existing["name"],
                                                "date_mode": origin.get("date_mode"), "archived_at": existing["archived_at"]}
                row["source_boundaries"] = self._scenario_date_boundaries(
                    row["as_of"], plan["source_starts_at"], plan["source_ends_at"])
                row["draft_boundaries"] = self._scenario_date_boundaries(
                    row["target_as_of"], plan["draft_starts_at"], plan["draft_ends_at"])
            source_days = {day for row in plan["scenarios"] for day in row["source_boundaries"]}
            draft_days = {day for row in plan["scenarios"] for day in row["draft_boundaries"]}
            plan["lost_boundaries"] = sorted(source_days - draft_days)
            return plan

    def import_published_scenarios(self, draft_id, reviewed_hash, version_id, scenario_ids, date_mode="keep",
                                   overrides=None, restore_archives=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = self._scenario_import_plan(db, draft_id, reviewed_hash, version_id, scenario_ids, date_mode, overrides)
            run_id = plan["run_id"]
            existing = {row["id"]: row["name"] for row in self._draft_scenario_rows(db, draft_id)}
            names = set(existing.values())
            saved_at = datetime.now(timezone.utc).isoformat()
            copied = []
            created = 0
            pending_restores = dict(restore_archives or {})
            for planned in plan["scenarios"]:
                source_id = planned["id"]
                target_date = planned["target_as_of"]
                scenario_id = self._imported_scenario_id(draft_id, run_id, planned)
                if scenario_id in pending_restores:
                    reviewed_at = pending_restores.pop(scenario_id)
                    current = self._draft_scenario_rows(db, draft_id, scenario_id).fetchone()
                    if current is None or (current["archived_at"] and current["archived_at"] != reviewed_at):
                        raise ValueError("场景归档状态已变化，请重新预览。")
                    db.execute("DELETE FROM support_rule_draft_scenario_archives WHERE scenario_id = ? AND archived_at = ?",
                               (scenario_id, reviewed_at))
                if scenario_id not in existing:
                    scenario = planned.copy()
                    del scenario["id"]
                    scenario["as_of"] = scenario.pop("target_as_of")
                    original_name = scenario.pop("name")
                    scenario["imported_from"] = {
                        "version_id": version_id, "run_id": run_id, "scenario_id": source_id,
                        "date_mode": scenario.pop("date_mode"),
                    }
                    if planned["date_mode"] != "keep":
                        anchor = "starts_at" if planned["date_mode"] == "shift" else "ends_at"
                        scenario["imported_from"].update(
                            source_anchor=plan[f"source_{anchor}"], draft_anchor=plan[f"draft_{anchor}"])
                    if target_date != planned["as_of"]:
                        scenario["imported_from"]["original_as_of"] = planned["as_of"]
                    name = original_name
                    index = 2
                    while name in names:
                        suffix = f" ({index})"
                        name = f"{original_name[:80 - len(suffix)]}{suffix}"
                        index += 1
                    db.execute("""
                        INSERT INTO support_rule_draft_scenarios (id, draft_id, name, settings, saved_at, saved_draft_sha256)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (scenario_id, draft_id, name, json.dumps(scenario, ensure_ascii=False), saved_at, reviewed_hash))
                    names.add(name)
                    created += 1
                copied.append(self._get_draft_scenario(db, draft_id, scenario_id))
            if pending_restores:
                raise ValueError("只能恢复本次导入将复用的场景。")
            return {"scenarios": copied, "created": created}

    def draft_scenarios_replay(self, draft_id, scenario_ids):
        with self.connect() as db:
            db.execute("BEGIN")
            draft = self._draft_for_replay(db, draft_id)
            scenarios = [self._get_draft_scenario(db, draft_id, scenario_id) for scenario_id in scenario_ids]
            if any(scenario["archived_at"] for scenario in scenarios):
                raise ValueError("试跑场景已归档，请恢复后再复测。")
            return scenarios, self._draft_quality_snapshot(self._rules(db), draft)

    def save_draft_batch_run(self, draft_id, report):
        digest = report["batch_sha256"]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO support_rule_draft_batch_runs (draft_id, batch_sha256, saved_at, report)
                VALUES (?, ?, ?, ?) ON CONFLICT(draft_id, batch_sha256) DO NOTHING
            """, (draft_id, digest, datetime.now(timezone.utc).isoformat(), json.dumps(report, ensure_ascii=False)))
            row = db.execute("""
                SELECT id, saved_at FROM support_rule_draft_batch_runs WHERE draft_id = ? AND batch_sha256 = ?
            """, (draft_id, digest)).fetchone()
            return {**dict(row), "batch_sha256": digest}

    @staticmethod
    def _get_draft_batch_run(db, draft_id, run_id):
        row = db.execute("""
            SELECT id, saved_at, report FROM support_rule_draft_batch_runs WHERE draft_id = ? AND id = ?
        """, (draft_id, run_id)).fetchone()
        if row is None:
            raise LookupError("找不到该草稿的批量复测记录。")
        return {"id": row["id"], "saved_at": row["saved_at"], "report": json.loads(row["report"])}

    def draft_batch_run(self, draft_id, run_id):
        with self.connect() as db:
            return self._get_draft_batch_run(db, draft_id, run_id)

    def draft_batch_runs(self, draft_id, *, limit, before=None, matching_run_id=None):
        with self.connect() as db:
            db.execute("BEGIN")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            query = "SELECT id, saved_at, report FROM support_rule_draft_batch_runs WHERE draft_id = ?"
            params = (draft_id,)
            if before is not None:
                query += " AND id < ?"
                params += (before,)
            if matching_run_id is not None:
                reference = self._get_draft_batch_run(db, draft_id, matching_run_id)
                ids = [item["scenario"]["id"] for item in reference["report"]["results"]]
                # Match the complete set before pagination, regardless of replay order.
                query += """
                    AND id <> ? AND json_array_length(report, '$.results') = ?
                    AND (
                        SELECT COUNT(DISTINCT json_extract(item.value, '$.scenario.id'))
                        FROM json_each(report, '$.results') AS item
                        WHERE json_extract(item.value, '$.scenario.id') IN (SELECT value FROM json_each(?))
                    ) = ?
                """
                params += (matching_run_id, len(ids), json.dumps(ids), len(ids))
            rows = db.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit + 1)).fetchall()
            snapshot = None
            if rows and not (draft["archived_at"] or draft["published_id"]):
                try:
                    snapshot = self._draft_quality_snapshot(self._rules(db), draft)
                except ValueError:
                    # A draft pending rebase can still show all of its history.
                    pass
            summaries = []
            for row in rows[:limit]:
                report = json.loads(row["report"])
                summaries.append({"id": row["id"], "saved_at": row["saved_at"],
                                  "scenarios": [result["scenario"] for result in report["results"]],
                                  "changed_scenarios": report["changed_scenarios"], "new_handoffs": report["new_handoffs"],
                                  "publication_eligible": snapshot is not None and self._batch_matches_snapshot(report, snapshot)})
            return {"runs": summaries, "next_before": rows[limit - 1]["id"] if len(rows) > limit else None}

    def draft_quality_catalogs(self, draft_id):
        with self.connect() as db:
            db.execute("BEGIN")
            draft = self._draft_for_replay(db, draft_id)
            return self._draft_quality_snapshot(self._rules(db), draft)

    @classmethod
    def _draft_quality_snapshot(cls, current, draft):
        base = cls._validate_rule_change(current, draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
        previous, candidate = cls._replace_rule(base, f"policy-{draft['id']}", draft["starts_at"],
                                                draft["ends_at"], draft["body"])
        proposed = tuple(previous if rule[0] == base[0] else rule for rule in current) + (candidate,)
        window = {"base_end": base[6], "cutoff": previous[6],
                  "starts_at": candidate[5], "ends_at": candidate[6]}
        return current, proposed, cls._draft_hash(draft), window

    @staticmethod
    def _batch_matches_snapshot(report, snapshot):
        current, proposed, draft_hash, _ = snapshot
        return (report["draft_sha256"] == draft_hash and
                report["batch_sha256"] == scenario_batch_hash(current, proposed, report))

    def publish_rule(self, draft_id, reviewed_hash, *, staff_id, note=None, build_review=None, batch_run_id=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            draft = self._rule_drafts(db, draft_id).fetchone()
            if draft is None:
                raise LookupError("找不到该规则草稿。")
            self._require_unarchived(draft)
            if self._draft_hash(draft) != reviewed_hash:
                raise ValueError("草稿有更新，请重新预览后发布。")
            if draft["published_id"]:
                return draft["published_id"]
            current = self._rules(db)
            review = None
            if build_review is not None or batch_run_id is not None:
                snapshot = self._draft_quality_snapshot(current, draft)
                if batch_run_id is not None:
                    report = self._get_draft_batch_run(db, draft_id, batch_run_id)["report"]
                    if not self._batch_matches_snapshot(report, snapshot):
                        raise ValueError("批量复测记录对应的草稿或规则目录已变化，请重新复测后发布。")
                if build_review is not None:
                    review = build_review(*snapshot)
            else:
                self._validate_rule_change(current, draft["base_rule_id"], draft["starts_at"], draft["ends_at"])
            rule_id = f"policy-{draft_id}"
            db.execute("INSERT INTO support_rule_versions VALUES (?, ?, ?, ?, ?)",
                       (rule_id, draft["base_rule_id"], draft["starts_at"], draft["ends_at"], draft["body"]))
            db.execute("UPDATE support_rule_drafts SET published_id = ? WHERE id = ?", (rule_id, draft_id))
            db.execute("INSERT INTO support_rule_publications VALUES (?, ?, ?, ?)",
                       (rule_id, staff_id, datetime.now(timezone.utc).isoformat(), note))
            if review is not None:
                db.execute("INSERT INTO support_rule_reviews VALUES (?, ?, ?)",
                           (rule_id, review["review_sha256"], json.dumps(review, ensure_ascii=False)))
            if batch_run_id is not None:
                db.execute("INSERT INTO support_rule_publication_batches VALUES (?, ?)", (rule_id, batch_run_id))
            self._record_draft_history(db, draft_id, staff_id, "published")
            return rule_id

    def get_rule_review(self, version_id):
        with self.connect() as db:
            row = db.execute("SELECT report FROM support_rule_reviews WHERE version_id = ?", (version_id,)).fetchone()
            return json.loads(row["report"]) if row else None

    @staticmethod
    def _published_rule_batch(db, version_id):
        row = db.execute("""
            SELECT run.id, run.report FROM support_rule_publication_batches publication
            JOIN support_rule_draft_batch_runs run ON run.id = publication.run_id
            WHERE publication.version_id = ?
        """, (version_id,)).fetchone()
        return (row["id"], json.loads(row["report"])) if row else None

    def get_published_rule_batch(self, version_id):
        with self.connect() as db:
            return self._published_rule_batch(db, version_id)

    def record_quality(self, report):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT id, report FROM support_quality_runs ORDER BY id DESC LIMIT 1").fetchone()
            previous_report = json.loads(previous["report"]) if previous else {}
            comparable = bool(previous and all(report[key] == previous_report.get(key)
                                               for key in ("catalog_sha256", "case_sha256", "intent_model")))
            previous_cases = {item["id"]: item["passed"] for item in previous_report["cases"]} if comparable else {}
            report["comparison_run_id"] = previous["id"] if comparable else None
            report["regressed"] = [item["id"] for item in report["cases"] if previous_cases.get(item["id"]) and not item["passed"]]
            report["recovered"] = [item["id"] for item in report["cases"] if previous_cases.get(item["id"]) is False and item["passed"]]
            report["created_at"] = datetime.now(timezone.utc).isoformat()
            cursor = db.execute("INSERT INTO support_quality_runs (created_at, report) VALUES (?, ?)",
                                (report["created_at"], json.dumps(report)))
            return {**report, "id": cursor.lastrowid}

    def quality_history(self):
        with self.connect() as db:
            rows = db.execute("SELECT id, report FROM support_quality_runs ORDER BY id DESC LIMIT 10")
            return [{**json.loads(row["report"]), "id": row["id"]} for row in rows]

    def get_quality_run(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT report FROM support_quality_runs WHERE id = ?", (run_id,)).fetchone()
            return {**json.loads(row["report"]), "id": run_id} if row else None
