import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.customer_service import get_store
from backend.customer_service import SupportStore
from backend.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = tmp_path / "support.sqlite"
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: SupportStore(store))
    return TestClient(app)


PREFIX = "/api/customer-service"


def session(api, buyer="a"):
    response = api.post(PREFIX + "/sessions", json={"buyer": buyer})
    assert response.status_code == 201
    data = response.json()
    return {"X-Demo-Session": data["token"]}, data


def ask(api, headers, text, **options):
    response = api.post(PREFIX + "/messages", headers=headers, json={"message": text, **options})
    assert response.status_code == 200
    return response.json()


def staff_session(api):
    response = api.post(PREFIX + "/staff/sessions")
    assert response.status_code == 201
    return {"X-Demo-Staff": response.json()["token"]}


def test_confirmed_gift_review_keeps_original_evidence(api, monkeypatch):
    monkeypatch.delenv("SUPPORT_INTENT_MODEL", raising=False)
    customer, _ = session(api)
    other, _ = session(api)
    assert ask(api, customer, "小样是不是漏发了？")["kind"] == "clarify"
    assert ask(api, customer, "DEMO-2001")["kind"] == "unavailable"
    answer = ask(api, customer, "DEMO-1001")
    assert answer["kind"] == "gift_review" and answer["issue"] == "小样是不是漏发了？"
    assert answer["citation"]["rule_id"] == "gift-nov-old"
    ask(api, customer, "现在的赠品规则？")
    assert api.get(PREFIX + "/session", headers=customer).json()["tickets"] == []
    body = {"request_id": str(uuid4()), "summary": answer["issue"], "order_id": "DEMO-1001",
            "message_id": answer["message_id"]}
    path = PREFIX + "/tickets"
    assert api.post(path, headers=other, json=body).status_code == 409
    assert api.post(path, headers=customer, json={**body, "order_id": "DEMO-1002"}).status_code == 409
    ticket = api.post(path, headers=customer, json=body).json()
    assert api.post(path, headers=customer, json=body).json() == ticket
    duplicate = {**body, "request_id": str(uuid4()), "summary": "再次点击原消息"}
    assert api.post(path, headers=customer, json=duplicate).json() == ticket
    assert api.get(PREFIX + "/session", headers=customer).json()["tickets"] == [ticket]
    assert api.post(path, headers=customer, json={**body, "message_id": None}).status_code == 409
    detail = api.get(PREFIX + "/staff/tickets/" + ticket["id"], headers=staff_session(api)).json()
    assert detail["citation"] == answer["citation"]
    assert detail["checks"] == ["订单实付金额", "赠品出库记录"]


@pytest.mark.parametrize("mode", ["valid", "timeout", "invalid"])
def test_model_classification_transport_and_fallback(api, monkeypatch, mode):
    import httpx
    import json
    from backend import config
    from backend.models import provider

    monkeypatch.setenv("SUPPORT_INTENT_MODEL", "test/chat")
    monkeypatch.setattr(config, "PROVIDERS", [config.ProviderConfig(name="test", base_url="http://test/v1", api_key="demo")])
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if mode == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        label = "missing_gift" if mode == "valid" else "已批准退款"
        return httpx.Response(200, json={"id": "test", "model": "test/chat", "created": 1,
            "object": "chat.completion", "choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": label}}]})

    factory = provider.create_chat_model
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(provider, "create_chat_model", lambda *a, **kw: factory(*a, **kw, http_client=client))
        customer, _ = session(api)
        query = "结账时说随箱附的小东西怎么开箱只见正装" if mode == "valid" else "旅行装没收到"
        answer = ask(api, customer, "ｄｅｍｏ－１００１ " + query + "，电话 +86 13800138000，邮箱 buyer@example.test。")
    assert len(calls) == 1
    assert calls[0]["model"] == "test/chat"
    assert calls[0]["messages"][-1]["content"] == "[订单号] " + query + ",电话 [手机号],邮箱 [邮箱]。"
    assert answer["intent_source"] == ("model" if mode == "valid" else "fallback")
    assert answer["kind"] == "gift_review" and answer["citation"]["rule_id"] == "gift-nov-old"


def test_policy_uses_effective_versions_and_own_order_scope(api):
    headers, _ = session(api)
    current = ask(api, headers, "现在满299元有赠品吗？")
    assert "399" in current["text"] and "299" not in current["text"]
    assert current["citation"]["rule_id"] == "gift-nov-current"
    historical = ask(api, headers, "DEMO-1001 下单时有什么赠品规则？", channel="live")
    assert "299" in historical["text"]
    assert historical["citation"]["effective_date"] == "2026-11-02"
    assert historical["citation"]["snapshot_id"] != current["citation"]["snapshot_id"]
    assert historical["text"] in historical["citation"]["excerpt"]
    assert "499" in ask(api, headers, "直播间的赠品规则？")["text"]
    assert "100 毫升" in ask(api, headers, "氨基酸洁面的规格？")["text"]


def test_simulated_policy_date_flows_through_intent_routing_without_changing_order_date():
    from datetime import date
    from backend.customer_service import RULES, support_turn

    def ask_at(query, label, as_of):
        reply, _ = support_turn("a", query, "cream", "web", {}, RULES, {},
                                (label, "model"), as_of=as_of)
        return reply

    revised = ask_at("现在有什么福利？", "gift", date(2026, 11, 15))
    assert revised["citation"]["rule_id"] == "gift-nov-current"
    assert revised["citation"]["effective_date"] == "2026-11-15"
    assert ask_at("现在有什么福利？", "gift", date(2026, 12, 1))["kind"] == "handoff"
    historical = ask_at("DEMO-1001 旅行装没收到", "missing_gift", date(2026, 12, 1))
    assert historical["kind"] == "gift_review"
    assert historical["citation"]["rule_id"] == "gift-nov-old"
    assert historical["citation"]["effective_date"] == "2026-11-02"


def test_order_lookup_does_not_reveal_another_buyer_order(api):
    a, data = session(api)
    b, _ = session(api, "b")
    assert {order["id"] for order in data["orders"]} == {"DEMO-1001", "DEMO-1002"}
    assert ask(api, b, "DEMO-2001 的物流")["order"]["status"] == "已签收"
    denied = ask(api, a, "查 DEMO-2001 的物流")
    unknown = ask(api, a, "查 DEMO-9999 的物流")
    assert denied["kind"] == unknown["kind"] == "unavailable"
    assert denied["text"] == unknown["text"] and "order" not in denied
    assert ask(api, a, "DEMO-2001 下单时的赠品")["kind"] == "unavailable"
    assert ask(api, a, "物流到哪了？")["kind"] == "clarify"
    assert api.get(PREFIX + "/session").status_code == 401


def test_order_policy_verifies_ownership_and_rejects_conflicting_scope(api):
    a, _ = session(api)
    b, _ = session(api, "b")
    assert ask(api, a, "DEMO-2001 退换规则是什么？")["kind"] == "unavailable"
    assert ask(api, b, "DEMO-2001 退换规则是什么？")["citation"]["rule_id"] == "returns-live"
    conflicting = ask(api, b, "DEMO-2001 的品牌商城退换规则是什么？")
    assert conflicting["kind"] == "clarify" and "citation" not in conflicting
    assert ask(api, b, "品牌商城退换规则是什么？")["citation"]["rule_id"] == "returns-web"


def test_colloquial_mixed_questions_require_selection_even_when_model_picks_one(api, monkeypatch):
    monkeypatch.setattr("backend.customer_intent.classify", lambda _: ("progress", "model"))
    headers, _ = session(api)
    mixed = ask(api, headers, "我那件出了仓没？顺带问下不合适咋寄回去？")
    assert mixed["kind"] == "clarify" and "先帮你查哪一件" in mixed["text"]
    single = ask(api, headers, "DEMO-1001 退货物流进度")
    assert "几件事" not in single["text"]


def test_model_cannot_replace_explicit_order_operations_or_their_followup(api, monkeypatch):
    monkeypatch.setattr("backend.customer_intent.classify", lambda _: ("missing_gift", "model"))
    headers, _ = session(api)
    clarification = ask(api, headers, "查物流")
    assert clarification["kind"] == "clarify" and clarification["intent_source"] == "rules"
    monkeypatch.setattr("backend.customer_intent.classify", lambda query: (
        ("unknown", "rules") if query == "DEMO-1001" else ("missing_gift", "model")
    ))
    assert ask(api, headers, "DEMO-1001")["order"]["id"] == "DEMO-1001"
    shipping = ask(api, headers, "DEMO-1001 物流")
    progress = ask(api, headers, "DEMO-1001 售后进度")
    assert (shipping["kind"], progress["kind"]) == ("order", "after_sale")
    assert shipping["intent_source"] == progress["intent_source"] == "rules"


def test_handoff_takes_priority_over_status_query(api):
    headers, _ = session(api)
    mixed = ask(api, headers, "DEMO-1001 用过以后感觉不适，顺便查一下售后进度。")
    assert mixed["kind"] == "handoff" and mixed["order_id"] == "DEMO-1001"
    status = ask(api, headers, "DEMO-1001 售后进度是人工审核中吗？")
    assert status["kind"] == "after_sale"


def test_handoff_has_explicit_creation_order_ownership_and_lifecycle(api):
    headers, _ = session(api)
    other, _ = session(api)
    result = ask(api, headers, "DEMO-1001 使用面霜后觉得不适，怎么退款？")
    assert result["kind"] == "handoff" and result["order_id"] == "DEMO-1001"
    assert api.get(PREFIX + "/session", headers=headers).json()["tickets"] == []
    body = {"request_id": uuid4().hex, "order_id": result["order_id"], "summary": "虚构售后反馈"}
    assert api.post(PREFIX + "/tickets", headers=headers, json={**body, "order_id": "DEMO-2001"}).status_code == 404
    created = api.post(PREFIX + "/tickets", headers=headers, json=body)
    assert created.status_code == 201
    ticket = created.json()
    assert api.post(PREFIX + "/tickets", headers=headers, json=body).json() == ticket
    assert api.post(PREFIX + "/tickets", headers=headers, json={**body, "summary": "不同内容"}).status_code == 409
    path = PREFIX + "/staff/tickets/" + ticket["id"]
    staff = staff_session(api)
    other_staff = staff_session(api)
    assert api.get(PREFIX + "/session", headers=other).json()["tickets"] == []
    assert api.get(path, headers=other).status_code == 401
    assert api.get(path, headers=staff).json()["order"]["id"] == "DEMO-1001"
    assert api.post(path + "/actions", headers=staff, json={"action": "resolve", "text": "已接手"}).status_code == 409
    assert api.post(path + "/actions", headers=staff, json={"action": "claim"}).json()["status"] == "in_progress"
    assert api.get(path, headers=other_staff).status_code == 404
    assert ask(api, headers, "还有一个问题")["kind"] == "human_pending"
    assert api.post(path + "/actions", headers=staff, json={"action": "reply", "text": "已查看记录"}).status_code == 200
    closed = api.post(path + "/actions", headers=staff, json={"action": "resolve", "text": "已记录并回复顾客"}).json()
    assert closed["status"] == "resolved"
    customer = api.get(PREFIX + "/session", headers=headers).json()
    assert customer["tickets"][0]["status"] == "resolved"
    assert [item["answer"]["text"] for item in customer["messages"] if item["answer"]["kind"] == "human"] == ["已查看记录", "已记录并回复顾客"]
    assert ask(api, headers, "送赠品吗？")["kind"] == "policy"


def test_multi_turn_carries_pending_intent_and_latest_verified_order(api):
    b, _ = session(api, "b")
    assert ask(api, b, "多久发货？")["kind"] == "clarify"
    assert ask(api, b, "DEMO-1001")["kind"] == "unavailable"
    assert ask(api, b, "ＤＥＭＯ－２００１。")["order"]["status"] == "已签收"
    follow_up = ask(api, b, "那能退吗？")
    assert follow_up["citation"]["rule_id"] == "returns-live"
    a, _ = session(api, "a")
    assert ask(api, a, "刚买的时候送什么赠品？")["kind"] == "clarify"
    assert ask(api, a, "DEMO-1001")["citation"]["rule_id"] == "gift-nov-old"
    assert len(api.get(PREFIX + "/session", headers=a).json()["messages"]) == 2


def test_aftersales_is_idempotent_and_tracks_claim_and_resolution(api):
    customer, _ = session(api)
    operator = staff_session(api)
    path = PREFIX + "/after-sales"
    body = {"order_id": "DEMO-1001", "summary": "模拟退换"}
    assert api.post(path, headers=customer, json={**body, "order_id": "DEMO-2001"}).status_code == 404
    sale = api.post(path, headers=customer, json=body).json()
    assert sale["status"] == "submitted"
    assert api.post(path, headers=customer, json=body).json()["id"] == sale["id"]
    ticket = PREFIX + f"/staff/tickets/{sale['ticket_id']}/actions"
    assert api.post(ticket, headers=operator, json={"action": "claim"}).status_code == 200
    current = ask(api, customer, "DEMO-1001 售后进度")
    assert current["after_sale"]["status"] == "reviewing"
    assert api.post(ticket, headers=operator, json={"action": "resolve", "text": "已处理模拟申请"}).status_code == 200
    assert ask(api, customer, "那申请进度呢？")["after_sale"]["status"] == "completed"
    assert len(api.get(PREFIX + "/session", headers=customer).json()["after_sales"]) == 1


def test_handoff_notes_follow_the_ticket_and_stay_out_of_the_shared_transcript(tmp_path):
    store = SupportStore(tmp_path / "support.sqlite")
    customer = store.create_session("a")
    first, second = [store.staff_id(store.start_staff()) for _ in range(2)]
    ticket, other = [store.submit_ticket(customer, uuid4().hex, None, name)["id"] for name in ("物流", "赠品")]
    for operator, note in [(first, "已查出库记录"), (second, "等待仓库反馈")]:
        store.act_on_ticket(ticket, operator, "claim")
        store.act_on_ticket(ticket, operator, "release", handoff_note=note)
    detail = store.ticket_detail(ticket, first)
    assert [(item["author"], item["note"]) for item in detail["handoff_notes"]] == [
        (second[:12], "等待仓库反馈"), (first[:12], "已查出库记录"),
    ]
    assert all(item["answer"]["kind"] == "system" for item in detail["messages"])
    assert "仓库反馈" not in str(detail["messages"])
    assert store.ticket_detail(other, first)["handoff_notes"] == []


def test_only_claimant_can_release_with_an_internal_note(api):
    customer, _ = session(api)
    first, second = staff_session(api), staff_session(api)
    ticket = api.post(PREFIX + "/tickets", headers=customer,
                      json={"request_id": uuid4().hex, "summary": "核对赠品"}).json()
    path = PREFIX + "/staff/tickets/" + ticket["id"]
    actions = path + "/actions"
    release = {"action": "release", "handoff_note": "  仅内部核查拣货单  "}
    assert api.post(actions, headers=first, json=release).status_code == 409
    assert api.post(actions, headers=first, json={"action": "claim"}).status_code == 200
    assert api.post(actions, headers=second, json=release).status_code == 404
    for data in ({"action": "reply", "text": "收到"}, {"text": "误填"}, {"handoff_note": " "},
                 {"handoff_note": "超" * 1001}):
        assert api.post(actions, headers=first, json={**release, **data}).status_code == 422
    assert api.post(actions, headers=first, json=release).json() == {"released": True, "id": ticket["id"]}
    assert api.post(actions, headers=first, json=release).status_code == 409
    assert api.get(path, headers=customer).status_code == 401
    assert "拣货单" not in api.get(PREFIX + "/session", headers=customer).text
    assert "拣货单" not in api.get(PREFIX + "/staff/tickets", headers=second).text
    detail = api.post(actions, headers=second, json={"action": "claim"}).json()
    assert [row["note"] for row in detail["handoff_notes"]] == ["仅内部核查拣货单"]
    assert api.get(path, headers=first).status_code == 404


def test_queue_matches_literal_search_before_limiting_results(tmp_path):
    store = SupportStore(tmp_path / "support.sqlite")
    customer = store.create_session("a")
    operator = store.staff_id(store.start_staff())
    oldest = store.submit_ticket(customer, uuid4().hex, "DEMO-1001", "补发 50%_A")["id"]
    for index in range(101):
        store.submit_ticket(customer, uuid4().hex, None, f"普通工单 {index}")
    page = store.queue(operator)
    assert len(page) == 100 and oldest not in {row["id"] for row in page}
    for term in ("  demo-1001  ", "%_a", oldest.upper()):
        assert [row["id"] for row in store.queue(operator, search=term)] == [oldest]
    assert store.queue(operator, search="50%_a", status="resolved") == []


def test_staff_queue_filters_preserve_ownership_and_do_not_search_private_notes(api):
    buyer, _ = session(api)
    first, second = staff_session(api), staff_session(api)
    sale = api.post(PREFIX + "/after-sales", headers=buyer,
                    json={"order_id": "DEMO-1001", "summary": "查询申请"}).json()
    api.post(PREFIX + "/tickets", headers=buyer, json={"request_id": uuid4().hex, "summary": "查询物流"})
    queue = PREFIX + "/staff/tickets"
    actions = f"{queue}/{sale['ticket_id']}/actions"
    filters = {"search": "查询", "status": "pending", "after_sales_only": True, "with_notes": True}
    assert api.get(queue, params=filters).status_code == 401
    for invalid in ({"status": "all"}, {"search": "x" * 101}):
        assert api.get(queue, headers=first, params=invalid).status_code == 422
    assert api.get(queue, headers=first, params=filters).json() == []
    assert len(api.get(queue, headers=first, params={"search": "查询"}).json()) == 2
    assert len(api.get(queue, headers=first, params={"after_sales_only": True}).json()) == 1
    api.post(actions, headers=first, json={"action": "claim"})
    api.post(actions, headers=first, json={"action": "release", "handoff_note": "联系仓库"})
    rows = api.get(queue, headers=second, params=filters).json()
    assert [(row["id"], row["handoff_count"]) for row in rows] == [(sale["ticket_id"], 1)]
    assert api.get(queue, headers=second, params={"search": "联系仓库"}).json() == []
    assert api.post(actions, headers=second, json={"action": "claim"}).status_code == 200
    filters["status"] = "in_progress"
    assert api.get(queue, headers=first, params=filters).json() == []
    assert len(api.get(queue, headers=second, params=filters).json()) == 1


def test_releasing_a_ticket_preserves_transcript_and_allows_another_operator(api):
    customer, _ = session(api)
    first, second = staff_session(api), staff_session(api)
    sale = api.post(PREFIX + "/after-sales", headers=customer,
                    json={"order_id": "DEMO-1001", "summary": "等待另一位客服核对"}).json()
    path = PREFIX + f"/staff/tickets/{sale['ticket_id']}/actions"
    assert api.post(path, headers=first, json={"action": "claim"}).status_code == 200
    assert api.post(path, headers=first, json={"action": "reply", "text": "正在核对订单"}).status_code == 200
    assert api.post(path, headers=second, json={"action": "release"}).status_code == 404
    assert api.post(path, headers=first, json={"action": "release"}).json()["released"] is True
    view = api.get(PREFIX + "/session", headers=customer).json()
    assert view["after_sales"][0]["status"] == "submitted"
    assert view["messages"][-1]["answer"]["kind"] == "system"
    assert api.post(path, headers=first, json={"action": "reply", "text": "工单已退回"}).status_code == 409
    handover = api.post(path, headers=second, json={"action": "claim"}).json()
    assert handover["messages"][0]["answer"]["text"] == "正在核对订单"
    assert api.post(path, headers=second, json={"action": "resolve", "text": "已核对订单"}).status_code == 200
    assert ask(api, customer, "DEMO-1001 售后进度")["after_sale"]["status"] == "completed"


def test_rule_draft_preview_publish_and_historical_preservation(api):
    customer, _ = session(api)
    operator = staff_session(api)
    before = api.post(PREFIX + "/staff/quality", headers=operator).json()
    root = PREFIX + "/staff/rules"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-23", "ends_at": "2026-12-01", "body": "实付满 459 元赠旅行装。"}
    assert api.post(root + "/drafts", headers=customer, json=model).status_code == 401
    assert api.post(root + "/drafts", headers=operator, json={**model, "starts_at": "2026-11-22"}).status_code == 409
    preview = api.post(root + "/drafts", headers=operator, json=model).json()
    assert preview["state"] == "ready"
    assert "399" in preview["previous"]["body"]
    assert preview["impact"] == {"publishable": True, "old_ends_at": "2026-11-23", "new_starts_at": "2026-11-23", "gap": None}
    scheduled = api.post(root + "/drafts", headers=operator, json={
        **model, "starts_at": "2026-12-03", "ends_at": None,
    }).json()
    assert scheduled["impact"]["gap"] == {"starts_at": "2026-12-01", "ends_at": "2026-12-03"}
    assert "399" in ask(api, customer, "现在满多少送赠品？")["text"]
    path = root + "/drafts/" + preview["draft"]["id"]
    amended = {**model, "body": "实付满 469 元赠旅行装。\n# 赠品说明\n以订单页为准。"}
    assert api.patch(path, headers=operator, json=amended).status_code == 422
    new = api.patch(path, headers=operator, json={**amended, "draft_sha256": preview["draft_sha256"]}).json()
    assert api.patch(path, headers=staff_session(api), json={**model, "draft_sha256": preview["draft_sha256"]}).status_code == 409
    assert api.get(path, headers=operator).json()["draft"]["body"] == amended["body"]
    assert api.post(path + "/publish", headers=operator, json={"draft_sha256": preview["draft_sha256"]}).status_code == 409
    published = api.post(path + "/publish", headers=operator, json={"draft_sha256": new["draft_sha256"]}).json()
    lineage = {rule["id"]: rule for rule in api.get(root, headers=operator).json()["versions"]}
    new_rule_id = published["published"]["id"]
    assert lineage["gift-nov-old"]["next_id"] == "gift-nov-current"
    assert lineage["gift-nov-current"]["next_id"] == new_rule_id
    assert lineage[new_rule_id]["previous_id"] == "gift-nov-current" and lineage[new_rule_id]["replaceable"]
    assert lineage["gift-live"]["next_id"] is None
    stale = api.get(f"{root}/drafts/{scheduled['draft']['id']}", headers=operator).json()
    assert not stale["impact"]["publishable"]
    assert published["state"] == "published" and stale["state"] == "stale"
    listing = api.get(root, headers=operator, params={"as_of": "2026-11-01"}).json()["drafts"]
    assert {row["id"]: row["state"] for row in listing} == {
        preview["draft"]["id"]: "published", scheduled["draft"]["id"]: "stale",
    }
    assert stale["rebase"] == {"base_rule_id": new_rule_id, "starts_at": "2026-12-03", "ends_at": None}
    assert api.patch(path, headers=operator, json={**model, "draft_sha256": new["draft_sha256"]}).status_code == 409
    current = ask(api, customer, "现在满多少送赠品？")
    assert current["text"] == amended["body"]
    assert current["citation"]["rule_id"] == published["published"]["id"]
    assert "299" in ask(api, customer, "DEMO-1001 下单时有什么赠品规则？")["text"]
    assert "399" in ask(api, customer, "DEMO-1002 下单时有什么赠品规则？")["text"]
    report = api.post(PREFIX + "/staff/quality", headers=operator).json()
    assert report["catalog_sha256"] != before["catalog_sha256"]
    assert report["case_sha256"] == before["case_sha256"] and report["comparison_run_id"] is None
    assert report["passed"] == report["total"] and report["policy_recall_at_1"] == 1


def test_stale_rule_draft_preview_moves_the_window_without_changing_duration(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-26",
             "body": "满赠规则草案。"}
    waiting = api.post(root, headers=operator, json=model).json()
    latest = api.post(root, headers=operator, json={**model, "starts_at": "2026-11-26", "ends_at": None,
                     "body": "其他客服发布后的正文。"}).json()
    published = api.post(f"{root}/{latest['draft']['id']}/publish", headers=operator,
                         json={"draft_sha256": latest["draft_sha256"]}).json()
    stale = api.get(f"{root}/{waiting['draft']['id']}", headers=operator).json()
    assert stale["draft"] == waiting["draft"] and stale["draft_sha256"] == waiting["draft_sha256"]
    assert stale["rebase"] == {"base_rule_id": published["published"]["id"],
                               "starts_at": "2026-11-27", "ends_at": "2026-11-29"}
    assert stale["comparison_base_id"] == published["published"]["id"]
    assert stale["body_changes"] == [
        {"kind": "deleted", "lines": ["其他客服发布后的正文。"]},
        {"kind": "added", "lines": ["满赠规则草案。"]},
    ]


def test_rebase_preserves_draft_source_and_requires_the_reviewed_latest_version(api, tmp_path):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-26",
             "body": "满赠规则草案。"}
    waiting = api.post(root, headers=operator, json={**model, "source_rule_id": "gift-nov-old"}).json()
    path = f"{root}/{waiting['draft']['id']}"
    stale_review = api.get(path + "/quality/boundaries", headers=operator).json()["review_sha256"]

    def publish_new(base, starts_at):
        draft = api.post(root, headers=operator, json={**model, "base_rule_id": base,
                         "starts_at": starts_at, "ends_at": None}).json()
        return api.post(f"{root}/{draft['draft']['id']}/publish", headers=operator,
                        json={"draft_sha256": draft["draft_sha256"]}).json()["published"]["id"]

    first = publish_new("gift-nov-current", "2026-11-25")
    latest = publish_new(first, "2026-11-26")
    request = {"draft_sha256": waiting["draft_sha256"], "target_rule_id": first}
    assert api.post(path + "/rebase", json=request).status_code == 401
    assert api.post(path + "/rebase", headers=operator, json=request).status_code == 409
    assert api.get(path, headers=operator).json()["draft"] == waiting["draft"]
    rebased = api.post(path + "/rebase", headers=operator, json={**request, "target_rule_id": latest}).json()
    assert rebased["draft"] == {**waiting["draft"], "base_rule_id": latest, "lifecycle_revision": 1,
                               "starts_at": "2026-11-27", "ends_at": "2026-11-29"}
    assert rebased["impact"]["publishable"] and rebased["rebase"] is None
    assert rebased["draft_sha256"] != waiting["draft_sha256"]
    assert api.post(path + "/rebase", headers=operator, json={**request, "target_rule_id": latest}).status_code == 409
    assert api.post(path + "/publish", headers=operator, json={
        "draft_sha256": rebased["draft_sha256"], "review_sha256": stale_review,
    }).status_code == 409
    after = api.get(path, headers=operator).json()
    assert after["published"] is None
    with SupportStore(tmp_path / "support.sqlite").connect() as db:
        history = db.execute("SELECT action, snapshot FROM support_rule_draft_history WHERE draft_id = ? ORDER BY id",
                             (waiting["draft"]["id"],)).fetchall()
    assert [row["action"] for row in history] == ["created", "rebased"]
    assert json.loads(history[-1]["snapshot"])["base_rule_id"] == latest


def test_draft_editing_back_to_original_cannot_revive_an_old_review(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "body": "原始满赠正文。"}
    first = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{first['draft']['id']}"
    review = api.get(path + "/quality/boundaries", headers=operator).json()
    edited = api.patch(path, headers=operator, json={
        **model, "body": "修改后的满赠正文。", "draft_sha256": first["draft_sha256"],
    }).json()
    reverted = api.patch(path, headers=operator, json={**model, "draft_sha256": edited["draft_sha256"]}).json()
    assert reverted["draft"]["body"] == first["draft"]["body"]
    assert len({first["draft_sha256"], edited["draft_sha256"], reverted["draft_sha256"]}) == 3
    assert api.patch(path, headers=operator, json={
        **model, "body": "旧页面的新内容", "draft_sha256": first["draft_sha256"],
    }).status_code == 409
    assert api.post(path + "/publish", headers=operator, json={
        "draft_sha256": reverted["draft_sha256"], "review_sha256": review["review_sha256"],
    }).status_code == 409


def test_archiving_draft_is_reversible_and_invalidates_previous_reviews(api, tmp_path):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    body = {"base_rule_id": "gift-nov-current", "source_rule_id": "gift-nov-old",
            "starts_at": "2026-11-24", "body": "拟恢复旧满赠规则。"}
    before = api.post(root + "/drafts", headers=operator, json=body).json()
    path = f"{root}/drafts/{before['draft']['id']}"
    review = api.get(path + "/quality/boundaries", headers=operator).json()
    archive_request = {"draft_sha256": before["draft_sha256"], "archived": True}
    assert api.patch(path + "/archive", json=archive_request).status_code == 401
    archived = api.patch(path + "/archive", headers=operator, json=archive_request).json()
    assert archived["state"] == "archived" and archived["impact"] is None and archived["rebase"] is None
    assert archived["draft"]["archived_at"]
    assert api.get(root, headers=operator).json()["drafts"][0]["state"] == "archived"
    assert api.get(path + "/quality", headers=operator).status_code == 409
    archived_hash = {"draft_sha256": archived["draft_sha256"]}
    assert api.patch(path, headers=operator, json={**body, **archived_hash}).status_code == 409
    assert api.post(path + "/rebase", headers=operator,
                    json={**archived_hash, "target_rule_id": body["base_rule_id"]}).status_code == 409
    assert api.post(path + "/publish", headers=operator, json=archived_hash).status_code == 409
    assert api.patch(path + "/archive", headers=operator,
                     json={**archive_request, "archived": False}).status_code == 409

    restored = api.patch(path + "/archive", headers=operator, json={**archived_hash, "archived": False}).json()
    assert restored["state"] == "ready" and restored["draft"]["archived_at"] is None
    assert restored["draft"]["body"] == body["body"] and restored["draft"]["source_rule_id"] == "gift-nov-old"
    assert restored["draft_sha256"] != before["draft_sha256"]
    restored_hash = {"draft_sha256": restored["draft_sha256"]}
    assert api.post(path + "/publish", headers=operator,
                    json={**restored_hash, "review_sha256": review["review_sha256"]}).status_code == 409
    released = api.post(path + "/publish", headers=operator, json=restored_hash)
    assert released.status_code == 200
    assert api.post(path + "/publish", headers=staff_session(api), json=restored_hash).status_code == 200
    assert api.patch(path + "/archive", headers=operator,
                     json={**restored_hash, "archived": True}).status_code == 409
    with SupportStore(tmp_path / "support.sqlite").connect() as db:
        history = db.execute("SELECT action, snapshot FROM support_rule_draft_history WHERE draft_id = ? ORDER BY id",
                             (before["draft"]["id"],)).fetchall()
    assert [row["action"] for row in history] == ["created", "archived", "restored", "published"]
    assert json.loads(history[1]["snapshot"])["archived_at"] == archived["draft"]["archived_at"]
    assert json.loads(history[-1]["snapshot"])["published_id"] == released.json()["published"]["id"]


def test_draft_history_preserves_saved_content_without_duplicate_entries(api, tmp_path):
    author, editor = staff_session(api), staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "source_rule_id": "gift-nov-old",
             "starts_at": "2026-11-24", "body": "旧版措辞。", "request_id": str(uuid4())}
    initial = api.post(root, headers=author, json=model).json()
    draft_id = initial["draft"]["id"]
    path = f"{root}/{draft_id}"
    assert api.post(root, headers=author, json=model).json() == initial
    edit = {**model, "body": "修订后的措辞。", "draft_sha256": initial["draft_sha256"]}
    edited = api.patch(path, headers=editor, json=edit).json()
    assert api.patch(path, headers=author, json={**edit, "body": "过时修改"}).status_code == 409
    assert api.patch(path, headers=editor, json={**edit, "draft_sha256": edited["draft_sha256"]}).status_code == 200

    history = path + "/history"
    assert api.get(history).status_code == 401
    assert api.get(history, headers=author, params={"limit": 51}).status_code == 422
    first = api.get(history, headers=author, params={"limit": 1}).json()
    assert first["next_before"] == first["entries"][0]["id"]
    second = api.get(history, headers=author, params={"limit": 1, "before": first["next_before"]}).json()
    assert second["next_before"] is None
    rows = [*first["entries"], *second["entries"]]
    assert [row["action"] for row in rows] == ["edited", "created"]
    assert [row["operator"] for row in rows] == [
        SupportStore.session_id(headers["X-Demo-Staff"])[:12] for headers in (editor, author)
    ]
    assert all(row["recorded_at"].endswith("+00:00") for row in rows)
    snapshots = [row["snapshot"] for row in rows]
    assert [item["body"] for item in snapshots] == [edit["body"], model["body"]]
    assert all(item["source_rule_id"] == "gift-nov-old" for item in snapshots)

    legacy = uuid4().hex
    assert api.get(f"{root}/{legacy}/history", headers=author).status_code == 404
    with SupportStore(tmp_path / "support.sqlite").connect() as db:
        db.execute("INSERT INTO support_rule_drafts VALUES (?, ?, ?, NULL, ?, NULL)",
                   (legacy, model["base_rule_id"], model["starts_at"], "旧数据库已有草稿"))
    assert api.get(f"{root}/{legacy}/history", headers=author).json() == {"entries": [], "next_before": None}


def test_history_comparison_uses_the_selected_draft_and_reports_saved_changes(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24",
             "ends_at": "2026-11-26", "body": "单笔实付满 399 元。\n每单一份。"}
    draft = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{draft['draft']['id']}"
    original = api.get(path + "/history", headers=operator).json()["entries"][0]
    updated = api.patch(path, headers=operator, json={**model, "draft_sha256": draft["draft_sha256"],
                        "body": "单笔实付满 469 元。\n每单一份。", "ends_at": None}).json()
    compare = f"/history/{original['id']}/compare"
    assert api.get(path + compare).status_code == 401
    change = api.get(path + compare, headers=operator).json()
    assert change["entry"] == original
    assert change["draft_sha256"] == updated["draft_sha256"]
    assert change["field_changes"] == [{"field": "ends_at", "previous": "2026-11-26", "current": None}]
    assert change["body_changes"] == [
        {"kind": "deleted", "lines": ["单笔实付满 399 元。"]},
        {"kind": "added", "lines": ["单笔实付满 469 元。"]},
        {"kind": "unchanged", "lines": ["每单一份。"]},
    ]
    assert change["reuse_body_changes"] == [
        {"kind": "deleted", "lines": ["单笔实付满 469 元。"]},
        {"kind": "added", "lines": ["单笔实付满 399 元。"]},
        {"kind": "unchanged", "lines": ["每单一份。"]},
    ]
    latest_entry = api.get(path + "/history", headers=operator).json()["entries"][0]
    assert api.get(f"{path}/history/{latest_entry['id']}/compare", headers=operator).json()["reuse_body_changes"] is None
    api.patch(path + "/archive", headers=operator, json={"archived": True, "draft_sha256": updated["draft_sha256"]})
    assert api.get(path + compare, headers=operator).json()["reuse_body_changes"] is None
    other = api.post(root, headers=operator, json=model).json()["draft"]["id"]
    assert api.get(f"{root}/{other}" + compare, headers=operator).status_code == 404


def test_reusing_draft_history_body_preserves_dates_and_checks_concurrent_edits(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "source_rule_id": "gift-nov-old",
             "starts_at": "2026-11-24", "ends_at": "2026-11-26", "body": "旧满赠正文。"}
    initial = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{initial['draft']['id']}"
    origin = api.get(path + "/history", headers=operator).json()["entries"][0]
    reuse = f"/history/{origin['id']}/reuse-body"
    edited = api.patch(path, headers=operator, json={
        **model, "body": "新满赠正文。", "ends_at": "2026-11-29", "draft_sha256": initial["draft_sha256"],
    }).json()
    old_request = {"draft_sha256": initial["draft_sha256"]}
    current_request = {"draft_sha256": edited["draft_sha256"]}
    assert api.post(path + reuse, json=current_request).status_code == 401
    assert api.post(path + reuse, headers=operator, json=old_request).status_code == 409
    other = api.post(root, headers=operator, json=model).json()
    assert api.post(f"{root}/{other['draft']['id']}" + reuse, headers=operator,
                    json={"draft_sha256": other["draft_sha256"]}).status_code == 404
    result = api.post(path + reuse, headers=operator, json=current_request)
    assert result.status_code == 200
    saved = result.json()
    assert saved["draft"] == {**edited["draft"], "body": model["body"], "lifecycle_revision": 2}
    assert saved["state"] == "ready" and saved["published"] is None
    assert saved["draft_sha256"] not in (initial["draft_sha256"], edited["draft_sha256"])
    assert api.post(path + reuse, headers=operator, json=current_request).status_code == 409
    reused = api.get(path + "/history", headers=operator).json()["entries"][0]
    assert reused["action"] == "reused_body" and reused["snapshot"]["source_entry_id"] == origin["id"]
    source_path = f"/history/{reused['snapshot']['source_entry_id']}"
    assert api.get(path + source_path).status_code == 401
    assert api.get(f"{root}/{other['draft']['id']}" + source_path, headers=operator).status_code == 404
    assert api.get(path + source_path, headers=staff_session(api)).json() == origin
    assert api.get(path + "/history", headers=operator, params={"limit": 1}).json()["entries"] == [reused]
    assert api.post(path + "/publish", headers=operator, json={"draft_sha256": saved["draft_sha256"]}).status_code == 200
    assert api.post(path + reuse, headers=operator, json={"draft_sha256": saved["draft_sha256"]}).status_code == 409


def test_creating_rule_draft_reuses_request_after_database_commit(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    payload = {"base_rule_id": "gift-nov-current", "source_rule_id": "gift-nov-old", "starts_at": "2026-11-24",
               "body": "拟恢复旧满赠规则。", "request_id": str(uuid4())}
    first = api.post(root + "/drafts", headers=operator, json=payload)
    assert first.status_code == 201
    draft = first.json()
    path = f"{root}/drafts/{draft['draft']['id']}"
    assert api.post(root + "/drafts", headers=operator, json=payload).json() == draft
    assert api.post(root + "/drafts", headers=operator, json={
        **payload, "body": "用同一请求修改正文",
    }).status_code == 409
    assert [item["id"] for item in api.get(root, headers=operator).json()["drafts"]] == [draft["draft"]["id"]]
    second = api.post(root + "/drafts", headers=staff_session(api), json=payload).json()
    assert second["draft"]["id"] != draft["draft"]["id"]
    assert api.post(path + "/publish", headers=operator, json={"draft_sha256": draft["draft_sha256"]}).status_code == 200
    retried = api.post(root + "/drafts", headers=operator, json=payload).json()
    assert retried["draft"]["id"] == draft["draft"]["id"] and retried["state"] == "published"


def test_rule_catalog_can_be_viewed_at_an_effective_date(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-12-03", "ends_at": "2026-12-08",
        "body": "满赠规则更新。",
    }).json()
    result = api.post(f"{root}/drafts/{draft['draft']['id']}/publish", headers=operator,
                      json={"draft_sha256": draft["draft_sha256"]}).json()
    version = result["published"]["id"]
    assert api.get(root, params={"as_of": "2026-12-43"}, headers=operator).status_code == 422
    assert api.get(root, params={"as_of": "2026-12-03"}).status_code == 401
    expected = {
        "2026-11-23": ("active", "scheduled"),
        "2026-12-01": ("expired", "scheduled"),
        "2026-12-03": ("expired", "active"),
        "2026-12-08": ("expired", "expired"),
    }
    for day, states in expected.items():
        catalog = api.get(root, params={"as_of": day}, headers=operator).json()
        assert catalog["demo_date"] == "2026-11-23"
        assert catalog["evaluation_date"] == day
        versions = {rule["id"]: rule for rule in catalog["versions"]}
        assert (versions["gift-nov-current"]["state"], versions[version]["state"]) == states
        assert versions["returns-web"]["state"] == "active"
        assert versions["gift-nov-current"]["next_id"] == version


def test_rule_comparison_only_reports_gaps_between_adjacent_versions(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-12-03", "body": "单笔实付满 469 元赠旅行装。",
    }).json()
    published = api.post(f"{root}/drafts/{draft['draft']['id']}/publish", headers=operator,
                         json={"draft_sha256": draft["draft_sha256"]}).json()["published"]["id"]
    path = f"{root}/versions/{published}/compare"
    params = {"with_id": "gift-nov-current"}
    assert api.get(path, params=params).status_code == 401
    pair = api.get(path, params=params, headers=operator).json()
    assert pair["previous"]["id"] == "gift-nov-current" and pair["next"]["id"] == published
    assert pair["gap"] == {"starts_at": "2026-12-01", "ends_at": "2026-12-03"}
    assert pair["intermediate_versions"] == 0
    older = api.get(path, params={"with_id": "gift-nov-old"}, headers=operator).json()
    assert older["intermediate_versions"] == 1 and older["gap"] is None
    for invalid in ("gift-live", published):
        assert api.get(path, params={"with_id": invalid}, headers=operator).status_code == 409
    assert api.get(path, params={"with_id": "missing"}, headers=operator).status_code == 404


def test_rule_comparison_preserves_unchanged_lines_and_marks_text_changes(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    base = "returns-web"
    published = []
    for start, body in (
        ("2026-11-23", "提交退换申请。\n核对订单。\n以审核结果为准。"),
        ("2026-11-24", "提交退换申请。\n同时核对订单和商品状态。\n以审核结果为准。\n可查询处理进度。"),
        ("2026-11-25", "提交退换申请。\n同时核对订单和商品状态。\n以审核结果为准。\n可查询处理进度。"),
    ):
        draft = api.post(root + "/drafts", headers=operator, json={
            "base_rule_id": base, "starts_at": start, "body": body,
        }).json()
        response = api.post(f"{root}/drafts/{draft['draft']['id']}/publish", headers=operator,
                            json={"draft_sha256": draft["draft_sha256"]}).json()
        base = response["published"]["id"]
        published.append(base)
    previous, updated, same = published
    pair = api.get(f"{root}/versions/{previous}/compare", params={"with_id": updated}, headers=operator).json()
    assert pair["body_changes"] == [
        {"kind": "unchanged", "lines": ["提交退换申请。"]},
        {"kind": "deleted", "lines": ["核对订单。"]},
        {"kind": "added", "lines": ["同时核对订单和商品状态。"]},
        {"kind": "unchanged", "lines": ["以审核结果为准。"]},
        {"kind": "added", "lines": ["可查询处理进度。"]},
    ]
    pair = api.get(f"{root}/versions/{same}/compare", params={"with_id": updated}, headers=operator).json()
    assert [block["kind"] for block in pair["body_changes"]] == ["unchanged"]


def test_rule_template_reuses_body_on_latest_scope_without_rewriting_history(api):
    operator = staff_session(api)
    customer, _ = session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-11-23", "ends_at": "2026-12-01",
        "body": "单笔实付满 469 元赠旅行装。",
    }).json()
    published = api.post(f"{root}/drafts/{draft['draft']['id']}/publish", headers=operator,
                         json={"draft_sha256": draft["draft_sha256"]}).json()["published"]
    path = root + "/versions/gift-nov-old/draft-template"
    assert api.get(path, headers=customer).status_code == 401
    result = api.get(path, headers=operator).json()
    assert result["source_rule_id"] == "gift-nov-old"
    assert result["base_rule_id"] == published["id"]
    assert result["starts_at"] == "2026-11-24" and result["ends_at"] == "2026-12-01"
    assert "299" in result["body"]
    assert len(api.get(root, headers=operator).json()["drafts"]) == 1

    payload = {key: result[key] for key in ("base_rule_id", "source_rule_id", "starts_at", "ends_at", "body")}
    assert api.post(root + "/drafts", headers=operator, json={**payload, "source_rule_id": "gift-live"}).status_code == 409
    reused = api.post(root + "/drafts", headers=operator, json=payload).json()
    assert reused["draft"]["base_rule_id"] == published["id"] and reused["impact"]["publishable"]
    reused_path = f"{root}/drafts/{reused['draft']['id']}"
    assert api.get(reused_path, headers=operator).json()["draft"]["source_rule_id"] == "gift-nov-old"
    edit = {**payload, "body": payload["body"] + " 每单一份。", "draft_sha256": reused["draft_sha256"]}
    assert api.patch(reused_path, headers=operator, json={**edit, "source_rule_id": "gift-nov-current"}).status_code == 409
    edit.pop("source_rule_id")
    edited = api.patch(reused_path, headers=operator, json=edit).json()
    assert edited["draft"]["source_rule_id"] == "gift-nov-old"
    assert edited["draft_sha256"] != reused["draft_sha256"]
    release = api.post(reused_path + "/publish", headers=operator, json={"draft_sha256": edited["draft_sha256"]})
    assert release.status_code == 200
    receipt = release.json()["publication"]
    assert receipt["source_rule_id"] == "gift-nov-old" and receipt["note"] is None
    versions = {rule["id"]: rule for rule in api.get(root, headers=operator).json()["versions"]}
    assert versions[release.json()["published"]["id"]]["publication"] == receipt
    assert ask(api, customer, "现在满多少送赠品？")["citation"]["rule_id"] == published["id"]
    assert ask(api, customer, "DEMO-1001 下单时有什么赠品规则？")["citation"]["rule_id"] == "gift-nov-old"


def test_rule_publication_receipt_keeps_the_original_actor_and_note(api):
    operator = staff_session(api)
    other = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    draft = api.post(root, headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-11-23", "body": "满赠规则更新。",
    }).json()
    path = f"{root}/{draft['draft']['id']}"
    assert draft["publication"] is None
    data = {"draft_sha256": draft["draft_sha256"], "note": "  活动档期调整  "}
    assert api.post(path + "/publish", headers=operator, json={**data, "note": " "}).status_code == 422
    result = api.post(path + "/publish", headers=operator, json=data).json()
    publication = result["publication"]
    assert publication == {
        "published_at": publication["published_at"],
        "publisher": SupportStore.session_id(operator["X-Demo-Staff"])[:12],
        "note": "活动档期调整",
        "review_sha256": None,
        "source_rule_id": None,
    }
    assert publication["published_at"].endswith("+00:00")
    retried = api.post(path + "/publish", headers=other, json={**data, "note": "重试说明"}).json()
    assert retried["publication"] == publication
    assert api.get(path, headers=other).json()["publication"] == publication
    versions = {rule["id"]: rule for rule in api.get(PREFIX + "/staff/rules", headers=other).json()["versions"]}
    assert versions[result["published"]["id"]]["publication"] == publication
    assert versions["gift-nov-current"]["publication"] is None


def test_quality_retains_failure_evidence_and_reports_regression(api, monkeypatch):
    import backend.customer_quality as quality
    operator = staff_session(api)
    path = PREFIX + "/staff/quality"
    good = api.post(path, headers=operator).json()
    original = quality.conversation_turn
    def regress(buyer, message, *args, **kwargs):
        if message.startswith("DEMO-1001 下单时"):
            return {"kind": "clarify", "text": "演示规则缺失"}, {}
        return original(buyer, message, *args, **kwargs)
    monkeypatch.setattr(quality, "conversation_turn", regress)
    bad = api.post(path, headers=operator).json()
    assert bad["passed"] == good["passed"] - 1
    assert bad["regressed"] == ["historical"]
    assert bad["comparison_run_id"] == good["id"]
    assert "rule_id" in next(case["differences"] for case in bad["cases"] if case["id"] == "historical")
    assert len(api.get(path, headers=operator).json()) == 2


def test_draft_quality_previews_live_text_without_publishing_or_calling_model(api, monkeypatch):
    from backend import customer_quality

    monkeypatch.setenv("SUPPORT_INTENT_MODEL", "configured-but-not-called")
    original_classify = customer_quality.classify

    def offline_only(query, *, model_name=None):
        assert model_name == ""
        return original_classify(query, model_name=model_name)

    monkeypatch.setattr(customer_quality, "classify", offline_only)
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-11-23", "body": "实付满 459 元赠旅行装。",
    }).json()
    path = f"{root}/drafts/{draft['draft']['id']}"
    evaluated = api.get(path + "/quality", headers=operator).json()
    assert evaluated["draft_sha256"] == draft["draft_sha256"]
    by_id = {item["id"]: item for item in evaluated["changes"]}
    assert "399" in by_id["current-web"]["current_replies"][-1]["text"]
    assert "459" in by_id["current-web"]["proposed_replies"][-1]["text"]
    assert "historical" not in by_id
    assert api.get(root, headers=operator).json()["drafts"][0]["published_id"] is None
    assert api.get(PREFIX + "/staff/quality", headers=operator).json() == []
    published = api.post(path + "/publish", headers=operator, json={"draft_sha256": draft["draft_sha256"]}).json()
    assert published["published"]["id"] == by_id["current-web"]["proposed_replies"][-1]["citation"]["rule_id"]


def test_scheduled_draft_quality_checks_at_start_and_exclusive_end(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-12-03", "ends_at": "2026-12-08",
        "body": "实付满 469 元赠旅行装。",
    }).json()
    path = f"{root}/drafts/{draft['draft']['id']}/quality"
    assert api.get(path, headers=operator).json()["changes"] == []
    assert api.get(path, headers=operator, params={"as_of": "2026-12-32"}).status_code == 422
    active = api.get(path, headers=operator, params={"as_of": "2026-12-03"}).json()
    campaign = next(item for item in active["changes"] if item["id"] == "current-web")
    assert active["evaluation_date"] == "2026-12-03"
    assert campaign["current_replies"][-1]["kind"] == "handoff"
    assert "469" in campaign["proposed_replies"][-1]["text"]
    expired = api.get(path, headers=operator, params={"as_of": "2026-12-08"}).json()
    assert expired["changes"] == []


def test_staff_can_save_named_scenarios_scoped_to_one_draft(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-live", "starts_at": "2026-11-24", "body": "满赠规则草案。"}
    draft = api.post(root, headers=operator, json=model).json()
    draft_url = f"{root}/{draft['draft']['id']}"
    path = draft_url + "/quality/scenarios"
    payload = {"name": " 直播间活动 ", "draft_sha256": draft["draft_sha256"], "as_of": "2026-11-24",
               "buyer": "b", "channel": "live", "product": "cream", "questions": ["当前活动有什么赠品？"]}
    assert api.get(path).status_code == 401
    assert api.post(path, json=payload).status_code == 401
    assert api.post(path, headers=operator, json={**payload, "name": " "}).status_code == 422
    assert api.post(path, headers=operator, json={**payload, "draft_sha256": "0" * 64}).status_code == 409
    response = api.post(path, headers=operator, json=payload)
    assert response.status_code == 201
    saved = response.json()
    assert saved["name"] == "直播间活动" and saved["questions"] == payload["questions"]
    assert saved["as_of"] == payload["as_of"] and saved["saved_draft_sha256"] == draft["draft_sha256"]
    assert api.post(path, headers=operator, json=payload).status_code == 409
    assert api.get(path, headers=staff_session(api)).json() == [saved]
    assert api.get(draft_url, headers=operator).json() == draft
    other = api.post(root, headers=operator, json=model).json()["draft"]["id"]
    assert api.get(f"{root}/{other}/quality/scenarios", headers=operator).json() == []


def test_saved_scenario_replays_new_draft_content_with_original_context(api, tmp_path):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-live", "starts_at": "2026-11-24", "body": "满 599 元赠旅行装。"}
    draft = api.post(root, headers=operator, json=model).json()
    draft_url = f"{root}/{draft['draft']['id']}"
    path = draft_url + "/quality/scenarios"
    payload = {"name": "复测直播", "draft_sha256": draft["draft_sha256"], "as_of": "2026-11-25",
               "buyer": "b", "channel": "live", "product": "cream", "questions": ["当前活动有什么赠品？"]}
    saved = api.post(path, headers=operator, json=payload).json()
    updated = api.patch(draft_url, headers=operator, json={
        **model, "body": "满 699 元赠旅行装。", "draft_sha256": draft["draft_sha256"],
    }).json()
    replay_path = f"{path}/{saved['id']}/replay"
    assert api.post(replay_path, headers=operator, json={"draft_sha256": draft["draft_sha256"]}).status_code == 409
    request = {"draft_sha256": updated["draft_sha256"]}
    response = api.post(replay_path, headers=operator, json=request)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["scenario"] == {key: saved[key] for key in ("id", "name", "saved_draft_sha256")}
    assert result["evaluation_date"] == "2026-11-25" and result["draft_sha256"] == updated["draft_sha256"]
    assert result["buyer"] == "b" and result["channel"] == "live"
    turn = result["turns"][0]
    assert turn["query"] == payload["questions"][0]
    assert "499" in turn["current"]["text"] and "699" in turn["proposed"]["text"]
    other = api.post(root, headers=operator, json=model).json()["draft"]["id"]
    assert api.post(f"{root}/{other}/quality/scenarios/{saved['id']}/replay",
                    headers=operator, json=request).status_code == 404
    assert api.get(path, headers=operator).json() == [saved]
    archive = f"{path}/{saved['id']}/archive"
    assert api.patch(archive, json={"archived": True}).status_code == 401
    assert api.patch(f"{root}/{other}/quality/scenarios/{saved['id']}/archive",
                     headers=operator, json={"archived": True}).status_code == 404
    archived = api.patch(archive, headers=operator, json={"archived": True}).json()
    assert archived["archived_at"] and api.get(path, headers=operator).json() == [archived]
    assert api.patch(archive, headers=operator, json={"archived": True}).json() == archived
    assert api.post(replay_path, headers=operator, json=request).status_code == 409
    assert api.patch(archive, headers=operator, json={"archived": False}).json() == saved
    assert api.post(replay_path, headers=operator, json=request).json() == result
    alternate = api.post(path, headers=operator, json={
        **payload, **request, "name": "另一日期", "as_of": "2026-11-26",
    }).json()
    store = SupportStore(tmp_path / "support.sqlite")
    scenarios, snapshot = store.draft_scenarios_replay(draft["draft"]["id"], [saved["id"], alternate["id"]])
    assert scenarios == [saved, alternate]
    assert snapshot[2] == updated["draft_sha256"]


def test_restore_draft_scenarios_checks_the_entire_selection_before_writing(tmp_path):
    store = SupportStore(tmp_path / "support.sqlite")
    editor = store.staff_id(store.start_staff())
    draft = store.save_rule_draft("gift-live", "2026-11-24", None, "满赠规则草案。", staff_id=editor)
    digest = store.draft_quality_catalogs(draft)[2]
    first, second, active = [store.save_draft_scenario(draft, digest, name, {"questions": ["有什么赠品？"]})
                             for name in ("甲", "乙", "丙")]
    a, b, c = first["id"], second["id"], active["id"]
    stamps = {key: store.set_draft_scenario_archived(draft, key, True)["archived_at"] for key in (a, b)}
    original = store.draft_scenarios(draft)
    for selection, approvals in (([a], stamps), ([a, b], {a: stamps[a]}), ([a, b], {**stamps, b: "outdated"})):
        with pytest.raises(ValueError):
            store.restore_draft_scenarios(draft, digest, selection, approvals)
        assert store.draft_scenarios(draft) == original
    assert store.restore_draft_scenarios(draft, digest, [c, a], {a: stamps[a]}) == [active, first]
    assert store.draft_scenarios(draft) == [active, {**second, "archived_at": stamps[b]}, first]


def test_restore_draft_scenarios_requires_current_draft_and_archive_stamps(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-live", "starts_at": "2026-11-24", "body": "满赠规则草案。"}
    draft = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{draft['draft']['id']}/quality/scenarios"
    digest = draft["draft_sha256"]
    saved = api.post(path, headers=operator, json={
        "draft_sha256": digest, "name": "三件赠品", "questions": ["有什么赠品？"],
    }).json()
    key = saved["id"]
    archive = f"{path}/{key}/archive"
    stamp = api.patch(archive, headers=operator, json={"archived": True}).json()["archived_at"]
    route = path + "/batch/restore"
    data = {"draft_sha256": digest, "scenario_ids": [key], "restore_archives": {key: stamp}}
    assert api.post(route, json=data).status_code == 401
    for ids in ([], [key, key], [uuid4().hex for _ in range(13)]):
        assert api.post(route, headers=operator, json={**data, "scenario_ids": ids}).status_code == 422
    assert api.post(route, headers=operator, json={**data, "draft_sha256": "0" * 64}).status_code == 409
    other = api.post(root, headers=operator, json=model).json()
    other_route = f"{root}/{other['draft']['id']}/quality/scenarios/batch/restore"
    assert api.post(other_route, headers=operator, json={**data, "draft_sha256": other["draft_sha256"]}).status_code == 404
    api.patch(archive, headers=operator, json={"archived": False})
    archived = api.patch(archive, headers=operator, json={"archived": True}).json()
    assert api.post(route, headers=operator, json=data).status_code == 409
    assert api.get(path, headers=operator).json() == [archived]
    data["restore_archives"] = {key: archived["archived_at"]}
    restored = api.post(route, headers=operator, json=data)
    assert restored.headers["Cache-Control"] == "no-store" and restored.json() == [saved]
    assert api.post(route, headers=operator, json={**data, "restore_archives": {}}).json() == [saved]


def test_batch_replay_preserves_order_and_each_saved_date(api, tmp_path):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-26",
             "body": "满 699 元赠旅行装。"}
    draft = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{draft['draft']['id']}/quality/scenarios"
    options = {"draft_sha256": draft["draft_sha256"], "questions": ["当前活动有什么赠品？"]}
    active = api.post(path, headers=operator, json={**options, "name": "活动 | 生效", "as_of": "2026-11-24"}).json()
    expired = api.post(path, headers=operator, json={**options, "name": "失效", "as_of": "2026-11-26"}).json()
    payload = {"draft_sha256": draft["draft_sha256"], "scenario_ids": [expired["id"], active["id"]]}
    assert api.post(path + "/batch", json=payload).status_code == 401
    assert api.post(path + "/batch", headers=operator, json={**payload, "scenario_ids": []}).status_code == 422
    assert api.post(path + "/batch", headers=operator, json={
        **payload, "scenario_ids": [active["id"]] * 2,
    }).status_code == 422
    assert api.post(path + "/batch", headers=operator, json={**payload, "draft_sha256": "0" * 64}).status_code == 409
    response = api.post(path + "/batch", headers=operator, json=payload)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    report = response.json()
    assert report["changed_scenarios"] == 2 and report["changed_turns"] == 2 and report["new_handoffs"] == 1
    assert [item["scenario"]["id"] for item in report["results"]] == payload["scenario_ids"]
    first, second = report["results"]
    assert first["evaluation_date"] == "2026-11-26" and first["turns"][0]["proposed"]["kind"] == "handoff"
    assert second["evaluation_date"] == "2026-11-24" and "699" in second["turns"][0]["proposed"]["text"]
    export = {**payload, "batch_sha256": report["batch_sha256"]}
    download_path = path + "/batch/report"
    assert api.post(download_path, json=export).status_code == 401
    download = api.post(download_path, headers=operator, json=export)
    assert download.status_code == 200 and download.headers["Cache-Control"] == "no-store"
    assert "text/markdown" in download.headers["content-type"] and "customer-scenarios-" in download.headers["content-disposition"]
    assert "活动 &#124; 生效" in download.text and "新增转人工" in download.text and "699" in download.text
    assert report["batch_sha256"] in download.text
    save_path = path + "/batch/save"
    assert api.post(save_path, json=export).status_code == 401
    assert api.post(save_path, headers=operator, json={**export, "batch_sha256": "0" * 64}).status_code == 409
    saved_response = api.post(save_path, headers=operator, json=export)
    assert saved_response.status_code == 201
    saved = saved_response.json()
    assert saved["batch_sha256"] == report["batch_sha256"]
    assert api.post(save_path, headers=operator, json=export).json() == saved
    history = path + "/batch/runs"
    archived_path = f"{history}/{saved['id']}"
    assert api.get(history).status_code == 401 and api.get(archived_path).status_code == 401
    summary = api.get(history, headers=operator).json()["runs"][0]
    assert summary["id"] == saved["id"] and summary["new_handoffs"] == 1
    assert summary["publication_eligible"] is True
    assert "report" not in summary
    with SupportStore(tmp_path / "support.sqlite").connect() as db:
        rows = db.execute("SELECT report FROM support_rule_draft_batch_runs").fetchall()
    assert [json.loads(row["report"]) for row in rows] == [report]
    assert api.post(download_path, headers=operator, json={
        **export, "scenario_ids": list(reversed(payload["scenario_ids"])),
    }).status_code == 409
    assert api.get(PREFIX + "/staff/quality", headers=operator).json() == []
    other = api.post(root, headers=operator, json={**model, "base_rule_id": "gift-live"}).json()
    other_path = f"{root}/{other['draft']['id']}"
    assert api.post(other_path + "/quality/scenarios/batch", headers=operator, json=payload).status_code == 404
    assert api.post(other_path + "/publish", headers=operator,
                    json={"draft_sha256": other["draft_sha256"]}).status_code == 200
    refreshed = api.post(path + "/batch", headers=operator, json=payload).json()
    assert refreshed["results"] == report["results"] and refreshed["batch_sha256"] != report["batch_sha256"]
    assert api.get(history, headers=operator).json()["runs"][0]["publication_eligible"] is False
    assert api.post(download_path, headers=operator, json=export).status_code == 409
    assert api.post(save_path, headers=operator, json=export).status_code == 409
    assert api.patch(f"{path}/{active['id']}/archive", headers=operator, json={"archived": True}).status_code == 200
    assert api.post(path + "/batch", headers=operator, json=payload).status_code == 409
    assert api.get(other_path + f"/quality/scenarios/batch/runs/{saved['id']}", headers=operator).status_code == 404
    archived = api.get(archived_path, headers=operator).json()
    assert archived == {"id": saved["id"], "saved_at": saved["saved_at"], "report": report}
    assert api.get(archived_path + "/report", headers=operator).text == download.text


def test_saved_batch_comparison_requires_the_same_scenarios(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "body": "满 699 元赠旅行装。"}
    draft = api.post(root, headers=operator, json=model).json()
    draft_path = f"{root}/{draft['draft']['id']}"
    path = draft_path + "/quality/scenarios"
    options = {"draft_sha256": draft["draft_sha256"], "questions": ["当前活动有什么赠品？"], "as_of": "2026-11-26"}
    ids = [api.post(path, headers=operator, json={**options, "name": name}).json()["id"]
           for name in ("场景甲", "场景乙")]

    def save(draft_hash, scenario_ids):
        data = {"draft_sha256": draft_hash, "scenario_ids": scenario_ids}
        result = api.post(path + "/batch", headers=operator, json=data).json()
        return api.post(path + "/batch/save", headers=operator,
                        json={**data, "batch_sha256": result["batch_sha256"]}).json()["id"]

    first = save(draft["draft_sha256"], ids)
    updated = api.patch(draft_path, headers=operator, json={
        **model, "ends_at": "2026-11-25", "draft_sha256": draft["draft_sha256"],
    }).json()
    second = save(updated["draft_sha256"], list(reversed(ids)))
    subset = save(updated["draft_sha256"], ids[:1])
    history = path + "/batch/runs"
    latest_page = api.get(history, headers=operator, params={"limit": 2}).json()
    assert [item["id"] for item in latest_page["runs"]] == [subset, second]
    next_page = api.get(history, headers=operator, params={"before": latest_page["next_before"]}).json()
    assert [item["id"] for item in next_page["runs"]] == [first] and next_page["next_before"] is None
    compare_path = f"{history}/{second}/compare"
    assert api.get(compare_path, params={"with_run_id": first}).status_code == 401
    report = api.get(compare_path, headers=operator, params={"with_run_id": first}).json()
    assert (report["before_run_id"], report["after_run_id"], report["scenario_count"]) == (first, second, 2)
    assert report["changed_turns"] == report["new_handoffs"] == 2
    assert report["left_handoffs"] == report["citation_only"] == 0
    assert report["changes"][0]["turns"][0]["change"] == "reply"
    assert [item["scenario"]["id"] for item in report["changes"]] == ids
    for entry in report["changes"]:
        assert (entry["buyer"], entry["product"], entry["channel"]) == ("a", "cream", "web")
    assert report["changes"][0]["turns"][0]["current"]["kind"] == "handoff"
    assert "699" in report["changes"][0]["turns"][0]["previous"]["text"]
    for invalid in (subset, second):
        assert api.get(compare_path, headers=operator, params={"with_run_id": invalid}).status_code == 409
    reopened = api.patch(draft_path, headers=operator, json={
        **model, "body": "满 799 元赠旅行装。", "draft_sha256": updated["draft_sha256"],
    }).json()
    third = save(reopened["draft_sha256"], ids)
    matching = {"matching_run_id": first, "limit": 1}
    assert api.get(history, params=matching).status_code == 401
    for invalid in (0, 2**63):
        assert api.get(history, headers=operator, params={"matching_run_id": invalid}).status_code == 422
    page = api.get(history, headers=operator, params=matching).json()
    assert [run["id"] for run in page["runs"]] == [third] and page["next_before"] == third
    older = api.get(history, headers=operator, params={**matching, "before": page["next_before"]}).json()
    assert [run["id"] for run in older["runs"]] == [second] and older["next_before"] is None
    assert api.get(history, headers=operator, params={"matching_run_id": subset}).json() == {
        "runs": [], "next_before": None,
    }
    other = api.post(root, headers=operator, json=model).json()
    other_history = f"{root}/{other['draft']['id']}/quality/scenarios/batch/runs"
    assert api.get(other_history, headers=operator, params=matching).status_code == 404
    recovery = api.get(compare_path, headers=operator, params={"with_run_id": third}).json()
    assert recovery["left_handoffs"] == 2 and recovery["new_handoffs"] == 0
    export = compare_path + "/report"
    assert api.get(export, params={"with_run_id": first}).status_code == 401
    assert api.get(export, headers=operator, params={"with_run_id": subset}).status_code == 409
    result = api.get(export, headers=operator, params={"with_run_id": first})
    assert result.headers["Cache-Control"] == "no-store"
    assert f"customer-comparison-{first}-{second}.md" in result.headers["Content-Disposition"]
    assert all(text in result.text for text in ("场景甲", "场景乙", "新增转人工", "699"))
    assert all(text in result.text for text in ("模拟顾客", "舒缓面霜", "品牌商城"))
    assert "799" not in result.text

    selected_path = f"{export}?with_run_id={first}"
    item = {"scenario_id": ids[1], "turn": 1}
    payload = {"turns": [item]}
    assert api.post(selected_path, json=payload).status_code == 401
    for invalid in ([], [item] * 73, [{**item, "turn": True}], [{**item, "text": "伪造答复"}]):
        assert api.post(selected_path, headers=operator, json={"turns": invalid}).status_code == 422
    for stale in ([item, item], [item, {**item, "turn": 2}]):
        assert api.post(selected_path, headers=operator, json={"turns": stale}).status_code == 409
    assert api.post(f"{export}?with_run_id={subset}", headers=operator, json=payload).status_code == 409
    selected = api.post(selected_path, headers=operator, json=payload)
    assert selected.status_code == 200 and selected.headers["Cache-Control"] == "no-store"
    assert f"customer-comparison-{first}-{second}-filtered.md" in selected.headers["Content-Disposition"]
    assert "原对照共 2 轮变化，本报告仅含所选的 1 轮" in selected.text
    assert "场景甲" not in selected.text and "场景乙" in selected.text and "699" in selected.text
    assert "| 2 | 1 | 1 | 0 | 1 | 0 |" in selected.text
    assert api.get(selected_path, headers=operator).text == result.text


def test_staff_can_replay_custom_turns_without_writing_draft_or_transcripts(api):
    buyer, _ = session(api)
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-26",
        "body": "活动实付满 469 元赠旅行装。",
    }).json()
    draft_url = f"{root}/drafts/{draft['draft']['id']}"
    path = draft_url + "/quality/replay"
    payload = {
        "draft_sha256": draft["draft_sha256"], "as_of": "2026-11-24", "buyer": "a",
        "channel": "web", "product": "cream",
        "questions": ["当前活动有什么赠品？", "下单时的赠品规则是什么？", "DEMO-1001"],
    }
    assert api.post(path, headers=buyer, json=payload).status_code == 401
    assert api.post(path, headers=operator, json={**payload, "questions": ["问题"] * 7}).status_code == 422
    assert api.post(path, headers=operator, json={**payload, "questions": [" "]}).status_code == 422
    assert api.post(path, headers=operator, json={**payload, "draft_sha256": "0" * 64}).status_code == 409
    initial = api.get(PREFIX + "/session", headers=buyer).json()
    response = api.post(path, headers=operator, json=payload)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["draft_sha256"] == payload["draft_sha256"] and result["evaluation_date"] == "2026-11-24"
    first, second, third = result["turns"]
    assert "399" in first["current"]["text"] and "469" in first["proposed"]["text"]
    assert second["proposed"]["kind"] == "clarify"
    assert third["proposed"]["citation"]["rule_id"] == "gift-nov-old" and third["change"] == "unchanged"
    assert result["changed_turns"] == 1
    expired = api.post(path, headers=operator, json={**payload, "as_of": "2026-11-26"}).json()
    assert expired["turns"][0]["new_handoff"]
    assert api.get(draft_url, headers=operator).json() == draft
    assert api.get(PREFIX + "/session", headers=buyer).json() == initial
    assert api.get(PREFIX + "/staff/quality", headers=operator).json() == []


def test_draft_boundary_quality_uses_one_snapshot_and_is_read_only(api, monkeypatch):
    from backend import customer_quality

    def offline_only(query, *, model_name=None):
        assert model_name == ""
        return classify(query, model_name=model_name)

    classify = customer_quality.classify
    monkeypatch.setenv("SUPPORT_INTENT_MODEL", "configured-but-not-called")
    monkeypatch.setattr(customer_quality, "classify", offline_only)
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-12-03", "ends_at": "2026-12-04",
        "body": "实付满 469 元赠旅行装。",
    }).json()
    path = f"{root}/drafts/{draft['draft']['id']}/quality/boundaries"
    assert api.get(path).status_code == 401
    result = api.get(path, headers=operator).json()
    assert result["draft_sha256"] == draft["draft_sha256"]
    assert [item["evaluation_date"] for item in result["checks"]] == [
        "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
    ]
    before, _, active, expired = result["checks"]
    assert set(before["markers"]) == {"base_cutoff", "base_expires"}
    assert set(active["markers"]) == {"starts", "last_active"}
    assert any("469" in item["proposed_replies"][-1]["text"] for item in active["changes"])
    assert expired["changes"] == []
    assert len({item["current_catalog_sha256"] for item in result["checks"]}) == 1
    assert len({item["proposed_catalog_sha256"] for item in result["checks"]}) == 1
    assert api.get(root, headers=operator).json()["drafts"][0]["published_id"] is None
    assert api.get(PREFIX + "/staff/quality", headers=operator).json() == []


def test_publish_review_rejects_a_stale_catalog_without_publishing(api, tmp_path):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "body": "实付满 469 元赠旅行装。"}
    target = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{target['draft']['id']}"
    review = api.get(path + "/quality/boundaries", headers=operator).json()
    other = api.post(root, headers=operator, json={**model, "base_rule_id": "gift-live"}).json()
    assert api.post(f"{root}/{other['draft']['id']}/publish", headers=operator,
                    json={"draft_sha256": other["draft_sha256"]}).status_code == 200
    data = {"draft_sha256": target["draft_sha256"], "review_sha256": review["review_sha256"]}
    rejected = api.post(path + "/publish", headers=operator, json=data)
    assert rejected.status_code == 409 and "重新试跑" in rejected.json()["detail"]
    unchanged = api.get(path, headers=operator).json()
    assert unchanged["published"] is None and unchanged["publication"] is None
    assert unchanged["draft_sha256"] == target["draft_sha256"]
    refreshed = api.get(path + "/quality/boundaries", headers=operator).json()
    data["review_sha256"] = refreshed["review_sha256"]
    published = api.post(path + "/publish", headers=operator, json=data)
    assert published.status_code == 200
    receipt = published.json()["publication"]
    assert receipt["review_sha256"] == refreshed["review_sha256"]
    retried = api.post(path + "/publish", headers=staff_session(api), json={
        **data, "review_sha256": "0" * 64, "note": "重复请求的说明",
    })
    assert retried.json()["publication"] == receipt
    assert SupportStore(tmp_path / "support.sqlite").get_rule_review(published.json()["published"]["id"]) == refreshed


def test_published_rule_download_keeps_its_review_after_replacement(api, monkeypatch):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    model = {"base_rule_id": "cream-info", "starts_at": "2026-11-24", "body": "面霜规格为 60 克。"}
    draft = api.post(root + "/drafts", headers=operator, json=model).json()
    path = f"{root}/drafts/{draft['draft']['id']}"
    review = api.get(path + "/quality/boundaries", headers=operator).json()
    params = {"review_sha256": review["review_sha256"]}
    original = api.get(path + "/quality/boundaries/report", headers=operator, params=params)
    assert original.status_code == 200
    published = api.post(path + "/publish", headers=operator, json={
        **params, "draft_sha256": draft["draft_sha256"],
    }).json()
    version = published["published"]["id"]
    next_draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": version, "starts_at": "2026-11-25", "body": "面霜规格为 70 克。",
    }).json()
    next_publish = api.post(f"{root}/drafts/{next_draft['draft']['id']}/publish", headers=operator,
                            json={"draft_sha256": next_draft["draft_sha256"]}).json()

    def unexpected_replay(*args, **kwargs):
        pytest.fail("Published reports should read their archived results")

    monkeypatch.setattr("backend.api.customer_service.review_draft_boundaries", unexpected_replay)
    archive = f"{root}/versions/{version}/report"
    assert api.get(archive).status_code == 401
    downloaded = api.get(archive, headers=staff_session(api))
    assert downloaded.content == original.content
    assert downloaded.headers["Cache-Control"] == "no-store"
    assert f"customer-rule-{version}.md" in downloaded.headers["Content-Disposition"]
    assert "60 克" in downloaded.text and "70 克" not in downloaded.text
    assert api.get(f"{root}/versions/{next_publish['published']['id']}/report", headers=operator).status_code == 404


def test_publish_batch_requires_current_draft_and_catalog(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "body": "实付满 569 元赠旅行装。"}
    draft = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{draft['draft']['id']}"
    scenarios = path + "/quality/scenarios"
    draft_hash = draft["draft_sha256"]
    scenario = api.post(scenarios, headers=operator, json={
        "draft_sha256": draft_hash, "name": "商城满赠", "as_of": "2026-11-24", "questions": ["当前活动有什么赠品？"],
    }).json()

    def save_run(current_hash):
        payload = {"draft_sha256": current_hash, "scenario_ids": [scenario["id"]]}
        report = api.post(scenarios + "/batch", headers=operator, json=payload).json()
        saved = api.post(scenarios + "/batch/save", headers=operator, json={
            **payload, "batch_sha256": report["batch_sha256"],
        })
        assert saved.status_code == 201
        return saved.json()["id"]

    first = save_run(draft_hash)
    updated = api.patch(path, headers=operator, json={
        **model, "draft_sha256": draft_hash, "body": "实付满 589 元赠旅行装。",
    })
    assert updated.status_code == 200
    draft_hash = updated.json()["draft_sha256"]
    payload = {"draft_sha256": draft_hash, "batch_run_id": first}
    assert api.post(path + "/publish", headers=operator, json=payload).status_code == 409

    second = save_run(draft_hash)
    other = api.post(root, headers=operator, json={**model, "base_rule_id": "gift-live"}).json()
    other_path = f"{root}/{other['draft']['id']}"
    other_payload = {"draft_sha256": other["draft_sha256"]}
    assert api.post(other_path + "/publish", headers=operator, json={**other_payload, "batch_run_id": second}).status_code == 404
    assert api.post(other_path + "/publish", headers=operator, json=other_payload).status_code == 200
    assert api.post(path + "/publish", headers=operator, json={**payload, "batch_run_id": second}).status_code == 409
    assert api.get(path, headers=operator).json()["publication"] is None

    third = save_run(draft_hash)
    review = api.get(path + "/quality/boundaries", headers=operator).json()
    payload = {**payload, "review_sha256": review["review_sha256"], "batch_run_id": third}
    response = api.post(path + "/publish", headers=operator, json=payload)
    assert response.status_code == 200
    receipt = response.json()["publication"]
    assert receipt["batch_run_id"] == third and receipt["review_sha256"] == review["review_sha256"]
    retried = api.post(path + "/publish", headers=operator, json={**payload, "batch_run_id": first})
    assert retried.json()["publication"] == receipt
    version = response.json()["published"]["id"]
    summaries = api.get(scenarios + "/batch/runs", headers=operator).json()["runs"]
    assert len(summaries) == 3 and not any(run["publication_eligible"] for run in summaries)
    reports = PREFIX + "/staff/rules/versions"
    original = api.get(scenarios + f"/batch/runs/{third}/report", headers=operator)
    published_report = f"{reports}/{version}/batch-report"
    scenario_manifest = f"{reports}/{version}/batch-scenarios"
    assert api.get(scenario_manifest).status_code == 401
    assert api.get(f"{reports}/gift-nov-current/batch-scenarios", headers=operator).status_code == 404
    assert api.get(published_report).status_code == 401
    downloaded = api.get(published_report, headers=staff_session(api))
    assert downloaded.status_code == 200 and downloaded.content == original.content
    assert downloaded.headers["Cache-Control"] == "no-store"
    assert api.get(f"{reports}/gift-nov-current/batch-report", headers=operator).status_code == 404
    replacement = api.post(root, headers=operator, json={**model, "base_rule_id": version, "starts_at": "2026-11-25"}).json()
    assert api.post(f"{root}/{replacement['draft']['id']}/publish", headers=operator,
                    json={"draft_sha256": replacement["draft_sha256"]}).status_code == 200
    assert api.get(published_report, headers=operator).content == original.content
    assert api.get(scenario_manifest, headers=operator).json() == {
        "version_id": version, "run_id": third,
        "scenarios": [{"id": scenario["id"], "name": "商城满赠", "as_of": "2026-11-24",
                       "buyer": "a", "product": "cream", "channel": "web", "questions": ["当前活动有什么赠品？"]}],
    }
    successor = f"{root}/{replacement['draft']['id']}"
    restored = api.post(root, headers=operator, json={
        "base_rule_id": api.get(successor, headers=operator).json()["published"]["id"],
        "source_rule_id": version, "starts_at": "2026-11-26", "body": model["body"],
    }).json()
    destination = f"{root}/{restored['draft']['id']}/quality/scenarios"
    imported_path = f"{destination}/import/{version}"
    request = {"draft_sha256": restored["draft_sha256"], "scenario_ids": [scenario["id"]]}
    shifted_request = {**request, "date_mode": "shift"}
    date_preview = imported_path + "/preview"
    assert api.post(date_preview, json=shifted_request).status_code == 401
    assert api.post(date_preview, headers=operator, json=shifted_request).json() == {
        "run_id": third, "source_starts_at": "2026-11-24", "draft_starts_at": "2026-11-26",
        "source_ends_at": None, "draft_ends_at": None, "lost_boundaries": [],
        "scenarios": [{"id": scenario["id"], "name": "商城满赠", "as_of": "2026-11-24",
                       "target_as_of": "2026-11-26", "date_mode": "shift",
                       "source_boundaries": ["starts"], "draft_boundaries": ["starts"]}],
    }
    keep_preview = api.post(date_preview, headers=operator, json=request).json()
    assert keep_preview["scenarios"][0]["target_as_of"] == scenario["as_of"]
    assert keep_preview["lost_boundaries"] == ["starts"]
    for endpoint in (date_preview, imported_path):
        assert api.post(endpoint, headers=operator, json={**request, "date_mode": "shift_end"}).status_code == 409
    assert api.post(imported_path, json=request).status_code == 401
    assert api.post(imported_path, headers=operator, json={**request, "draft_sha256": "0" * 64}).status_code == 409
    mismatched = api.post(root, headers=operator, json={
        **model, "base_rule_id": "returns-web",
    }).json()
    assert api.post(f"{root}/{mismatched['draft']['id']}/quality/scenarios/import/{version}", headers=operator,
                    json={**request, "draft_sha256": mismatched["draft_sha256"]}).status_code == 409
    assert api.post(imported_path, headers=operator, json={
        **request, "scenario_ids": [scenario["id"], uuid4().hex],
    }).status_code == 404
    assert api.get(destination, headers=operator).json() == []
    assert api.post(destination, headers=operator, json={
        "draft_sha256": restored["draft_sha256"], "name": "商城满赠", "questions": ["另一道题"],
    }).status_code == 201
    added = api.post(imported_path, headers=operator, json=request).json()
    assert added["created"] == 1
    copied, = added["scenarios"]
    assert copied["name"] == "商城满赠 (2)" and copied["id"] != scenario["id"]
    assert copied["as_of"] == "2026-11-24" and copied["questions"] == scenario["questions"]
    assert copied["imported_from"] == {"version_id": version, "run_id": third, "scenario_id": scenario["id"],
                                       "date_mode": "keep"}
    repeated_preview = api.post(date_preview, headers=operator, json=request).json()
    assert repeated_preview["scenarios"][0]["existing_scenario"] == {
        "id": copied["id"], "name": copied["name"], "date_mode": "keep", "archived_at": None}
    archive_path = f"{destination}/{copied['id']}/archive"
    archived = api.patch(archive_path, headers=operator, json={"archived": True}).json()
    assert api.post(imported_path, headers=operator, json=request).json()["scenarios"] == [archived]
    existing = api.post(date_preview, headers=operator, json=request).json()["scenarios"][0]["existing_scenario"]
    restore = {existing["id"]: existing["archived_at"]}
    assert existing["archived_at"] == archived["archived_at"]
    for invalid in ({existing["id"]: "stale"}, {**restore, uuid4().hex: existing["archived_at"]}):
        assert api.post(imported_path, headers=operator, json={**request, "restore_archives": invalid}).status_code == 409
        assert api.post(imported_path, headers=operator, json=request).json()["scenarios"] == [archived]
    for _ in range(2):
        assert api.post(imported_path, headers=operator, json={**request, "restore_archives": restore}).json() == {
            "created": 0, "scenarios": [copied]}
    assert api.post(imported_path, headers=operator, json=request).json() == {"created": 0, "scenarios": [copied]}
    assert api.post(f"{destination}/{copied['id']}/replay", headers=operator,
                    json={"draft_sha256": restored["draft_sha256"]}).json()["evaluation_date"] == copied["as_of"]
    next_input = {**request, "scenario_ids": [copied["id"]]}
    replayed = api.post(destination + "/batch", headers=operator, json=next_input).json()
    exported = api.post(destination + "/batch/report", headers=operator, json={
        **next_input, "batch_sha256": replayed["batch_sha256"],
    })
    assert f"来源规则 {version} · 发布复测 #{third}" in exported.text
    shifted = api.post(imported_path, headers=operator, json=shifted_request).json()
    shifted_scenario, = shifted["scenarios"]
    assert shifted["created"] == 1 and shifted_scenario["id"] != copied["id"]
    assert shifted_scenario["as_of"] == "2026-11-26" and shifted_scenario["questions"] == copied["questions"]
    assert shifted_scenario["imported_from"] == {**copied["imported_from"], "original_as_of": "2026-11-24",
                                                 "date_mode": "shift", "source_anchor": "2026-11-24",
                                                 "draft_anchor": "2026-11-26"}
    assert api.post(imported_path, headers=operator, json=shifted_request).json() == {
        "created": 0, "scenarios": [shifted_scenario],
    }
    replayed = api.post(f"{destination}/{shifted_scenario['id']}/replay", headers=operator,
                        json={"draft_sha256": restored["draft_sha256"]}).json()
    assert replayed["evaluation_date"] == shifted_scenario["as_of"]
    assert "569" in replayed["turns"][0]["proposed"]["text"]
    shifted_payload = {**request, "scenario_ids": [shifted_scenario["id"]]}
    shifted_batch = api.post(destination + "/batch", headers=operator, json=shifted_payload).json()
    shifted_report = api.post(destination + "/batch/report", headers=operator, json={
        **shifted_payload, "batch_sha256": shifted_batch["batch_sha256"],
    }).text
    assert "原模拟日期 2026-11-24" in shifted_report and "2026-11-26" in shifted_report
    assert "首次导入日期策略：按生效日平移" in shifted_report
    assert "平移基准日（来源 → 导入时草稿）：2026-11-24 → 2026-11-26" in shifted_report


def test_one_day_rule_marks_first_and_last_active_day_without_date_overflow():
    markers = SupportStore._scenario_date_boundaries
    assert markers("0001-01-01", "0001-01-01", "0001-01-02") == ["starts", "last_active"]
    assert markers("9999-12-31", "9999-12-30", "9999-12-31") == ["ends"]


def test_shifted_scenario_import_keeps_offsets_and_rejects_overflow(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "body": "实付满 569 元赠旅行装。"}
    source = api.post(root, headers=operator, json={**model, "ends_at": "2026-11-26"}).json()
    path = f"{root}/{source['draft']['id']}"
    source_hash = source["draft_sha256"]
    scenarios = [
        api.post(path + "/quality/scenarios", headers=operator, json={
            "draft_sha256": source_hash, "as_of": day, "name": name, "questions": ["当前活动有什么赠品？"],
        }).json()
        for day, name in [("2026-11-23", "生效前"), ("2026-11-26", "生效后")]
    ]
    selection = {"scenario_ids": [item["id"] for item in scenarios]}
    batch_input = {**selection, "draft_sha256": source_hash}
    batch_path = path + "/quality/scenarios/batch"
    report = api.post(batch_path, headers=operator, json=batch_input).json()
    batch = api.post(batch_path + "/save", headers=operator, json={**batch_input, "batch_sha256": report["batch_sha256"]}).json()
    release = api.post(path + "/publish", headers=operator, json={"draft_sha256": source_hash, "batch_run_id": batch["id"]})
    version = release.json()["published"]["id"]
    successor = api.post(root, headers=operator, json={**model, "base_rule_id": version, "starts_at": "2026-11-25"}).json()
    latest = api.post(f"{root}/{successor['draft']['id']}/publish", headers=operator,
                      json={"draft_sha256": successor["draft_sha256"]}).json()["published"]["id"]
    target = api.post(root, headers=operator, json={
        **model, "base_rule_id": latest, "starts_at": "2026-12-01", "ends_at": "2026-12-06",
    }).json()
    target_path = f"{root}/{target['draft']['id']}"
    scenarios_path = target_path + "/quality/scenarios"
    import_path = f"{scenarios_path}/import/{version}"
    payload = {**selection, "draft_sha256": target["draft_sha256"], "date_mode": "shift"}
    review = api.post(import_path + "/preview", headers=operator, json=payload).json()
    assert [item["target_as_of"] for item in review["scenarios"]] == ["2026-11-30", "2026-12-03"]
    assert review["lost_boundaries"] == ["ends"]
    expiry = {**payload, "date_mode": "shift_end"}
    aligned = api.post(import_path + "/preview", headers=operator, json=expiry).json()
    assert aligned["source_ends_at"] == "2026-11-26"
    assert aligned["lost_boundaries"] == ["before_start"]
    dates = [item["target_as_of"] for item in aligned["scenarios"]]
    assert dates == ["2026-12-03", "2026-12-06"]
    copied = api.post(import_path, headers=operator, json=expiry).json()
    assert [item["as_of"] for item in copied["scenarios"]] == dates
    assert all((item["imported_from"]["source_anchor"], item["imported_from"]["draft_anchor"])
               == ("2026-11-26", "2026-12-06") for item in copied["scenarios"])
    assert api.post(import_path, headers=operator, json=expiry).json()["created"] == 0
    first, last = selection["scenario_ids"]
    mixed = {**payload, "date_overrides": {last: "shift_end"}}
    preview = api.post(import_path + "/preview", headers=operator, json=mixed).json()
    assert preview["lost_boundaries"] == []
    assert [row["date_mode"] for row in preview["scenarios"]] == ["shift", "shift_end"]
    assert [item["target_as_of"] for item in preview["scenarios"]] == ["2026-11-30", "2026-12-06"]
    result = api.post(import_path, headers=operator, json=mixed).json()
    assert result["created"] == 1
    assert result["scenarios"][1]["id"] == copied["scenarios"][1]["id"]
    assert api.post(import_path, headers=operator, json=mixed).json()["created"] == 0
    assert api.post(import_path, headers=operator, json={**mixed, "scenario_ids": [first]}).status_code == 409
    updated = api.patch(target_path, headers=operator, json={
        **model, "base_rule_id": latest, "starts_at": "9999-12-31", "draft_sha256": target["draft_sha256"],
    })
    assert updated.status_code == 200
    assert api.post(import_path, headers=operator, json=payload).status_code == 409
    payload["draft_sha256"] = updated.json()["draft_sha256"]
    assert api.post(import_path + "/preview", headers=operator, json=payload).status_code == 409
    assert api.post(import_path, headers=operator, json=payload).status_code == 409
    assert {row["id"] for row in api.get(scenarios_path, headers=operator).json()} == {
        row["id"] for row in copied["scenarios"] + result["scenarios"]
    }


def test_boundary_report_exports_reviewed_result_and_rejects_a_new_catalog(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules/drafts"
    model = {"base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-25",
             "body": "实付满 469 元赠旅行装。\n以 | 订单页为准。"}
    draft = api.post(root, headers=operator, json=model).json()
    path = f"{root}/{draft['draft']['id']}/quality/boundaries"
    review = api.get(path, headers=operator).json()
    report_path = path + "/report"
    params = {"review_sha256": review["review_sha256"]}
    assert api.get(report_path, params=params).status_code == 401
    report = api.get(report_path, params=params, headers=operator)
    assert report.status_code == 200
    assert "text/markdown" in report.headers["Content-Type"]
    assert report.headers["Cache-Control"] == "no-store"
    assert f"customer-draft-{draft['draft']['id']}.md" in report.headers["Content-Disposition"]
    assert review["review_sha256"] in report.text and review["draft_sha256"] in report.text
    assert "现行版原定失效日" in report.text
    assert "current-web · 规则空档" in report.text
    assert "实付满 469 元赠旅行装。<br>以 &#124; 订单页为准。" in report.text

    other = api.post(root, headers=operator, json={**model, "base_rule_id": "gift-live"}).json()
    response = api.post(f"{root}/{other['draft']['id']}/publish", headers=operator,
                        json={"draft_sha256": other["draft_sha256"]})
    assert response.status_code == 200
    assert api.get(report_path, params=params, headers=operator).status_code == 409
    updated = api.get(path, headers=operator).json()
    assert updated["draft_sha256"] == review["draft_sha256"]
    assert updated["review_sha256"] != review["review_sha256"]
    assert api.get(report_path, params={"review_sha256": updated["review_sha256"]},
                   headers=operator).status_code == 200


@pytest.mark.parametrize(("base", "case_id", "body"), [
    ("returns-web", "returns-web", "请在订单详情页登记退换，并注明拆封状态。"),
    ("cream-info", "product-cream", "舒缓面霜规格为 60 克。"),
    ("cleanser-info", "product-cleanser", "氨基酸洁面规格为 120 毫升。"),
])
def test_boundary_quality_covers_each_product_and_storefront_returns(api, base, case_id, body):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": base, "starts_at": "2026-11-24", "ends_at": "2026-11-25", "body": body,
    }).json()
    path = f"{root}/drafts/{draft['draft']['id']}/quality/boundaries"
    before, active, expired = api.get(path, headers=operator).json()["checks"]
    assert all(case["proposed_passed"] == case["total"] for case in (before, active, expired))
    assert before["coverage_lost"] == []
    case = next(item for item in active["changes"] if item["id"] == case_id)
    assert case["current_replies"][-1]["citation"]["rule_id"] == base
    assert case["proposed_replies"][-1]["text"] == body
    assert expired["coverage_lost"] == [case_id]


def test_draft_quality_reports_lost_rule_coverage_even_when_both_paths_pass(api):
    operator = staff_session(api)
    root = PREFIX + "/staff/rules"
    draft = api.post(root + "/drafts", headers=operator, json={
        "base_rule_id": "gift-nov-current", "starts_at": "2026-11-24", "ends_at": "2026-11-25",
        "body": "实付满 469 元赠旅行装。",
    }).json()
    path = f"{root}/drafts/{draft['draft']['id']}/quality"
    active = api.get(path, headers=operator, params={"as_of": "2026-11-24"}).json()
    assert active["coverage_lost"] == []

    expired = api.get(path, headers=operator, params={"as_of": "2026-11-25"}).json()
    assert set(expired["coverage_lost"]) == {"current-web", "current-web-spoken"}
    assert not expired["regressed"]
    case = next(item for item in expired["changes"] if item["id"] == "current-web")
    assert case["current_passed"] and case["proposed_passed"]
    assert case["current_replies"][-1]["kind"] == "policy"
    assert case["proposed_replies"][-1]["kind"] == "handoff"


def test_quality_report_download_preserves_the_selected_run(api, monkeypatch):
    import backend.customer_quality as quality
    operator = staff_session(api)
    path = PREFIX + "/staff/quality"
    first = api.post(path, headers=operator).json()
    original = quality.conversation_turn

    def bad_historical_amount(buyer, message, *args, **kwargs):
        answer, state = original(buyer, message, *args, **kwargs)
        if message.startswith("DEMO-1001 下单时"):
            answer["text"] = "实付满 1299 元 | 错误示例"
        return answer, state

    monkeypatch.setattr(quality, "conversation_turn", bad_historical_amount)
    second = api.post(path, headers=operator).json()
    assert first["id"] != second["id"]
    assert first == api.get(path, headers=operator).json()[1]
    first_path = f"{path}/{first['id']}/report"
    assert api.get(first_path).status_code == 401
    original_report = api.get(first_path, headers=operator)
    current = api.get(f"{path}/{second['id']}/report", headers=operator)
    assert original_report.status_code == current.status_code == 200
    assert "text/markdown" in current.headers["Content-Type"]
    assert current.headers["Cache-Control"] == "no-store"
    assert f"customer-quality-{second['id']}.md" in current.headers["Content-Disposition"]
    assert "historical · 政策版本 · 通过" in original_report.text
    assert "historical · 政策版本 · 失败" in current.text
    assert second["catalog_sha256"] in current.text
    assert "实付满 1299 元 &#124; 错误示例" in current.text
    assert api.get(f"{path}/98765/report", headers=operator).status_code == 404
