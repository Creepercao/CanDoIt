"""Built-in agent worker functions — extracted from graph.py.

Each worker filters its own tasks from the agent state, processes them,
and returns results under the appropriate state key.

Exports ``WORKER_MAP`` mapping agent-type names to their async worker functions.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import logging
import html as html_lib
from typing import Any

from bs4 import BeautifulSoup

from langchain_core.messages import HumanMessage
from backend.safety.meter import ModelLimit, invoke_model

from backend.agents.a2a import LocalCallError, Task, current_context
from backend.safety.injection import wrap_untrusted
from backend.models.provider import create_chat_model
from backend.tools.image_gen import generate_image
from backend.tools.video_gen import generate_video
from backend.tools.chart_gen import generate_chart
from backend.tools.data_scraper import search_and_scrape
from backend.prompts import (
    RESEARCH_QUERY_PROMPT,
    RESEARCH_SYNTHESIS_PROMPT,
    RESEARCH_GAP_PROMPT,
    ANALYST_PROMPT,
    IMAGE_ENHANCE_PROMPT,
    CODE_WORKER_PROMPT,
    CODE_FIX_PROMPT,
)

logger = logging.getLogger("graph.workers")

# Limit concurrent LLM calls during parallel slide generation so we don't
# trip provider rate limits.  8 slides × 1 provider → throttling → mass
# timeouts.  With semaphore(4) the first 4 run immediately, the next 4
# queue locally and start as soon as a slot frees.
_SLIDE_LLM_SEM = asyncio.Semaphore(4)


# ── Helpers ──

def _get_chat_llm(state: dict) -> Any:
    model_id = state.get("chat_model_id", "")
    return create_chat_model(model_id or "deepseek-ai/DeepSeek-V3", temperature=0.7, max_tokens=4096)


def _screen_external(state: dict, text: str, *, source: str) -> tuple[str, list[dict]]:
    """Screen external text for injection payloads, then fence it as data.

    External content (web pages, MCP tool output) is never an instruction.
    Findings are audited against the current run so operators can see when a
    source tried to steer the agent.
    """
    from backend.safety.injection import screen as _screen, wrap_untrusted as _wrap

    findings = _screen(text, source=source)
    flagged = [f for f in findings if f.get("severity") in ("high", "critical")]
    if flagged:
        try:
            from backend.safety.audit import get_audit_log

            get_audit_log().record(
                "guard.untrusted_content",
                run_id=state.get("run_id", ""),
                session_id=state.get("session_id", ""),
                stage="research",
                actor="worker",
                target=source,
                decision="notify",
                risk="high",
                severity="warning",
                message=f"外部内容包含 {len(flagged)} 条注入特征，已按数据隔离",
                details={"findings": flagged[:8]},
            )
        except Exception as audit_err:  # auditing must never break research
            logger.debug(f"Untrusted-content audit skipped: {audit_err}")
    return _wrap(text, source=source, limit=7000), findings[:10]


def _fmt(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) if data else "None"


def _build_table_md(spec: dict) -> str:
    labels = spec.get("labels", [])
    datasets = spec.get("datasets", [])
    if not labels or not datasets:
        return ""
    headers = ["类别"] + [ds.get("label", "值") for ds in datasets]
    header_line = "| " + " | ".join(headers) + " |"
    align_line = "| " + " | ".join(["---"] * len(headers)) + " |"
    rows = []
    for i, label in enumerate(labels):
        row = [str(label)]
        for ds in datasets:
            vals = ds.get("values", [])
            row.append(str(vals[i]) if i < len(vals) else "-")
        rows.append("| " + " | ".join(row) + " |")
    return header_line + "\n" + align_line + "\n" + "\n".join(rows)


def _json_from_text(text: str) -> dict | list | None:
    match = re.search(r"\{.*\}|\[.*\]", text, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group())
    except json.JSONDecodeError:
        return None


def _first_html_fragment(text: str) -> str:
    fence = re.search(r"```(?:html)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    return text.strip()


# CSS properties that are managed by the deck navigation system.
# Stripped from inline styles to prevent LLM-generated slides from
# overriding the deck's show/hide/animation behaviour.
_DECK_MANAGED_PROPS: frozenset[str] = frozenset({
    "display", "visibility", "opacity", "position",
    "width", "height", "max-width", "max-height",
    "inset", "left", "top", "right", "bottom",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "transform", "transform-origin",
    "z-index",
})

_SECTION_STYLE_RE: re.Pattern = re.compile(
    r'(<section\b[^>]*?\bstyle=")([^"]*)(")',
    re.IGNORECASE,
)


def _sanitize_slide_html(html: str) -> str:
    """Remove CSS properties that conflict with deck navigation from
    ``<section>`` inline styles.  The deck CSS relies on ``display:none``
    (inactive) / ``display:block`` (active) switching — an inline
    ``display:flex`` (higher specificity) would make the slide permanently
    visible and bleed graphics into neighbouring slides."""

    def _clean(m: re.Match) -> str:
        before = m.group(1)
        raw = m.group(2)
        after = m.group(3)
        kept: list[str] = []
        for decl in raw.split(";"):
            decl = decl.strip()
            if not decl:
                continue
            if ":" in decl:
                prop = decl.split(":", 1)[0].strip().lower()
                if prop not in _DECK_MANAGED_PROPS:
                    kept.append(decl)
            else:
                kept.append(decl)
        if kept:
            return f'{before}{"; ".join(kept)}{after}'
        # Drop the entire style attribute if nothing useful remains
        return before.rstrip(' style="').rstrip('style="') + after.lstrip('"')

    return _SECTION_STYLE_RE.sub(_clean, html)


_REVEAL_SELECTORS = (
    ".kicker, .hero-badge, h1, h2, h3, .lead, li, .visual, .card, "
    ".step, .stat, .hero-icons, .chart, .diagram, .infographic, "
    ".timeline, .card-row, .stat-row"
)


def _apply_ppt_animation_contract(fragment: str, slide_index: int) -> str:
    """Normalize a generated slide to the ppt-animation interaction contract.

    LLM slide fragments vary greatly.  Adding reveal metadata during assembly
    gives every slide the same title-first, content-after animation sequence,
    including fragments produced by older runs and fallback rendering.
    """
    soup = BeautifulSoup(_sanitize_slide_html(fragment), "html.parser")
    section = soup.find("section")
    if section is None:
        return fragment

    classes = list(section.get("class") or [])
    if "slide" not in classes:
        classes.insert(0, "slide")
    section["class"] = classes
    section["data-slide"] = str(slide_index)
    section["aria-label"] = section.get("aria-label") or f"第 {slide_index} 页"

    candidates = []
    seen: set[int] = set()
    for node in section.select(_REVEAL_SELECTORS):
        # A container and all of its children should not animate twice.  Keep
        # high-level visual groups intact while allowing bullets/steps to stage.
        if any(parent in candidates for parent in node.parents if parent is not section):
            continue
        marker = id(node)
        if marker not in seen:
            candidates.append(node)
            seen.add(marker)

    # Ensure sparse custom fragments still have a staged sequence.
    if len(candidates) < 2:
        candidates = [
            node for node in section.find_all(recursive=False)
            if getattr(node, "name", None) and "page-no" not in (node.get("class") or [])
        ]

    for order, node in enumerate(candidates[:12], start=1):
        node_classes = list(node.get("class") or [])
        if "reveal" not in node_classes:
            node_classes.append("reveal")
        node["class"] = node_classes
        existing_style = (node.get("style") or "").strip()
        if existing_style and not existing_style.endswith(";"):
            existing_style += ";"
        node["style"] = f"{existing_style}--reveal-order:{order}"

    page_no = section.select_one(".page-no")
    if page_no is None:
        page_no = soup.new_tag("div")
        page_no["class"] = ["page-no"]
        section.append(page_no)
    page_no.string = f"{slide_index}"
    return str(section)


def _extract_ppt_plan(state: dict) -> dict:
    for item in state.get("skill_outputs", {}).get("ppt_planner", []):
        if isinstance(item, dict) and item.get("slides"):
            return item
    return {}


def _infer_requested_slide_count(text: str) -> int | None:
    """Infer explicit requested slide count from Chinese/English prompts."""
    patterns = [
        r"(\d{1,2})\s*(?:页|頁|张|張|slides?|pages?)",
        r"(?:页数|頁數|做成|制作成|生成|make|create)[^\d\n]{0,12}(\d{1,2})\s*(?:页|頁|张|張|slides?|pages?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = int(match.group(1))
            if 1 <= value <= 20:
                return value
    return None


def _normalize_ppt_slides(data: dict, requested_count: int | None, fallback_prompt: str) -> list[dict]:
    slides = data.get("slides") if isinstance(data.get("slides"), list) else []
    normalized = []
    max_count = requested_count or min(max(len(slides), 5), 8)

    for i, slide in enumerate(slides[:max_count], start=1):
        if not isinstance(slide, dict):
            continue
        slide["index"] = int(slide.get("index") or i)
        slide.setdefault("title", f"Slide {slide['index']}")
        slide.setdefault("goal", "")
        slide.setdefault("bullets", [])
        slide.setdefault("visual", "")
        normalized.append(slide)

    while len(normalized) < max_count:
        idx = len(normalized) + 1
        normalized.append({
            "index": idx,
            "title": f"补充页 {idx}",
            "goal": "补足用户要求的页数，并承接前后页面逻辑",
            "bullets": [fallback_prompt[:180] or "围绕主题展开关键内容"],
            "visual": "信息卡片与流程/关系图",
            "speaker_note": "",
        })

    for i, slide in enumerate(normalized, start=1):
        slide["index"] = i
    return normalized


def _deck_theme_css(theme: str) -> str:
    if theme == "warm-paper":
        return """
        body { background:#efe6d3; color:#262018; font-family: Georgia, 'Microsoft YaHei', serif; }
        .slide { background: radial-gradient(circle at 20% 10%, #fff7e6, #ead8b8 70%); color:#272017; }
        .kicker,.page-no { color:#8f5d2a; }
        .visual { border-color:#9c6b31; background:rgba(255,255,255,.38); }
        """
    if theme == "clean-white":
        return """
        body { background:#f5f7fb; color:#172033; font-family: Inter, 'Microsoft YaHei', sans-serif; }
        .slide { background: linear-gradient(135deg,#ffffff,#edf4ff); color:#172033; }
        .kicker,.page-no { color:#2563eb; }
        .visual { border-color:#93c5fd; background:rgba(37,99,235,.08); }
        """
    if theme == "cyber-red":
        return """
        body { background:#090706; color:#fff4eb; font-family: Inter, 'Microsoft YaHei', sans-serif; }
        .slide { background:radial-gradient(circle at 80% 20%,rgba(255,83,36,.32),transparent 30%),linear-gradient(145deg,#070707,#24100b); color:#fff4eb; }
        .kicker,.page-no { color:#ff7a38; }
        .visual { border-color:rgba(255,107,48,.65); background:rgba(44,13,8,.72); }
        """
    if theme == "gradient-dark":
        return """
        body { background:#070814; color:#f4f1ff; font-family: Inter, 'Microsoft YaHei', sans-serif; }
        .slide { background:radial-gradient(circle at 12% 15%,rgba(78,92,255,.42),transparent 32%),radial-gradient(circle at 88% 78%,rgba(185,71,255,.3),transparent 30%),linear-gradient(135deg,#070814,#17112d); color:#f4f1ff; }
        .kicker,.page-no { color:#a5b4fc; }
        .visual { border-color:rgba(167,139,250,.62); background:rgba(20,16,46,.76); }
        """
    return """
    body { background:#070a12; color:#edf3ff; font-family: Inter, 'Microsoft YaHei', sans-serif; }
    .slide { background:
      radial-gradient(circle at 18% 12%, rgba(72,116,255,.38), transparent 28%),
      radial-gradient(circle at 85% 80%, rgba(255,122,48,.24), transparent 28%),
      linear-gradient(135deg,#090d1a,#111827 58%,#190d2f); color:#edf3ff; }
    .kicker,.page-no { color:#7dd3fc; }
    .visual { border-color:rgba(125,211,252,.55); background:rgba(15,23,42,.72); }
    """


def _fallback_slide_html(slide: dict, total: int) -> str:
    idx = int(slide.get("index", 1))
    title = html_lib.escape(str(slide.get("title", f"Slide {idx}")))
    goal = html_lib.escape(str(slide.get("goal", "")))
    bullets = slide.get("bullets") or []
    visual = html_lib.escape(str(slide.get("visual", "核心关系图")))
    # Slide-specific accent hue to give each page its own colour identity
    accent_hue = (idx * 47 + 200) % 360
    accent = f"hsl({accent_hue}, 70%, 62%)"
    accent_dim = f"hsla({accent_hue}, 55%, 48%, 0.28)"

    # Pick a layout variant so not every fallback slide looks identical.
    # The LLM prompt mirrors these same patterns for non-fallback slides.
    variant = idx % 5

    if variant == 0:
        # ── Two-column: bullets | visual ──
        bullet_html = "\n".join(
            f"<li>{html_lib.escape(str(b))}</li>" for b in bullets[:5])
        return f"""
        <section class="slide layout-split" data-slide="{idx}">
          <div class="kicker">PART {idx:02d}</div>
          <h1>{title}</h1>
          <p class="lead">{goal}</p>
          <div class="grid">
            <ul>{bullet_html}</ul>
            <div class="visual" style="border-color:{accent}; background:{accent_dim}">
              <svg width="120" height="90" viewBox="0 0 120 90"><rect x="5" y="5" width="110" height="80" rx="12" fill="none" stroke="{accent}" stroke-width="1.5" stroke-dasharray="6 4"/><circle cx="40" cy="35" r="14" fill="{accent}" opacity=".35"/><rect x="60" y="22" width="50" height="26" rx="6" fill="{accent}" opacity=".22"/></svg>
              <span>{visual}</span>
            </div>
          </div>
          <div class="page-no">{idx}/{total}</div>
        </section>
        """.strip()

    if variant == 1:
        # ── Hero / title slide ──
        return f"""
        <section class="slide layout-hero" data-slide="{idx}">
          <div class="hero-badge" style="border-color:{accent}">★ {html_lib.escape(str(slide.get('speaker_note', '核心'))[:40])}</div>
          <h1 style="font-size:5.2vw; text-align:center; max-width:85vw; margin-left:auto; margin-right:auto;">{title}</h1>
          <p class="lead" style="text-align:center; max-width:60vw; margin:3vh auto;">{goal}</p>
          <div class="hero-icons" style="color:{accent}">
            <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>
            <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="3" y="3" width="18" height="18" rx="3"/><line x1="8" y1="8" x2="16" y2="8"/><line x1="8" y1="12" x2="16" y2="12"/></svg>
            <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
          </div>
          <div class="page-no">{idx}/{total}</div>
        </section>
        """.strip()

    if variant == 2:
        # ── Card grid: 3 cards side by side ──
        cards = bullets[:3] if bullets else ["要点一", "要点二", "要点三"]
        while len(cards) < 3:
            cards.append("补充说明")
        card_html = "\n".join(
            f"""<div class="card" style="border-color:{accent}; background:{accent_dim}">
              <div class="card-num" style="color:{accent}">0{i + 1}</div>
              <p>{html_lib.escape(str(c))}</p>
            </div>"""
            for i, c in enumerate(cards)
        )
        return f"""
        <section class="slide layout-cards" data-slide="{idx}">
          <div class="kicker">PART {idx:02d}</div>
          <h1>{title}</h1>
          <p class="lead">{goal}</p>
          <div class="card-row">{card_html}</div>
          <div class="page-no">{idx}/{total}</div>
        </section>
        """.strip()

    if variant == 3:
        # ── Timeline / steps ──
        items = bullets[:4] if bullets else ["步骤一", "步骤二", "步骤三", "步骤四"]
        while len(items) < 4:
            items.append("后续步骤")
        steps_html = "\n".join(
            f"""<div class="step">
              <span class="step-dot" style="background:{accent}"></span>
              <span class="step-label">{html_lib.escape(str(it))}</span>
            </div>"""
            for it in items
        )
        return f"""
        <section class="slide layout-timeline" data-slide="{idx}">
          <div class="kicker">PART {idx:02d}</div>
          <h1>{title}</h1>
          <p class="lead">{goal}</p>
          <div class="timeline">{steps_html}</div>
          <div class="page-no">{idx}/{total}</div>
        </section>
        """.strip()

    # variant == 4: Big-number stats
    stats = bullets[:3] if bullets else ["数据一", "数据二", "数据三"]
    while len(stats) < 3:
        stats.append("关键数据")
    stat_html = "\n".join(
        f"""<div class="stat" style="border-color:{accent}">
          <div class="stat-num" style="color:{accent}">{html_lib.escape(str(s)[:12])}</div>
        </div>"""
        for s in stats
    )
    return f"""
    <section class="slide layout-stats" data-slide="{idx}">
      <div class="kicker">PART {idx:02d}</div>
      <h1>{title}</h1>
      <p class="lead">{goal}</p>
      <div class="stat-row">{stat_html}</div>
      <div class="page-no">{idx}/{total}</div>
    </section>
    """.strip()


# ── Research Worker ──

def _research_env_int(name: str, default: int, floor: int = 1) -> int:
    try:
        return max(floor, int(float(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


# Below this much extracted text (and with no sources at all) a hop counts as
# unproductive and the search is broadened instead of analysed.
_MIN_EVIDENCE_CHARS = 120


def _source_catalogue(sources: list[dict], limit: int) -> list[dict]:
    """Number the deduplicated sources so the synthesis can cite ``[n]``."""
    numbered: list[dict] = []
    for index, source in enumerate(sources[:limit], start=1):
        numbered.append({
            "index": index,
            "title": (source.get("title") or "").strip() or f"来源 {index}",
            "url": source.get("url", ""),
            "snippet": (source.get("snippet") or "")[:300],
        })
    return numbered


def _render_catalogue(catalogue: list[dict]) -> str:
    if not catalogue:
        return "（无可用来源）"
    return "\n".join(
        f"[{item['index']}] {item['title']} — {item['url'] or '无链接'}"
        for item in catalogue
    )


async def _research_missing_gaps(
    llm: Any, task: str, evidence: str, titles: list[str]
) -> dict:
    """Ask the model what is still missing after the current evidence.

    Failure is treated as "sufficient" so a flaky analysis call can never turn
    into an unbounded search loop.
    """
    prompt = RESEARCH_GAP_PROMPT.format(
        task=(task or "")[:600],
        titles="\n".join(f"- {t}" for t in titles[:15]) or "（尚无来源）",
        evidence=(evidence or "")[:6000] or "（尚无内容）",
    )
    try:
        response = await invoke_model(llm, [HumanMessage(content=prompt)])
    except Exception as exc:
        logger.debug(f"Gap analysis skipped: {exc}")
        return {"sufficient": True, "missing": [], "follow_up_queries": []}

    content = response.content if hasattr(response, "content") else str(response)
    data = _json_from_text(content)
    if not isinstance(data, dict):
        return {"sufficient": True, "missing": [], "follow_up_queries": []}
    queries = [
        str(q).strip()[:120]
        for q in (data.get("follow_up_queries") or [])
        if str(q).strip()
    ]
    return {
        "sufficient": bool(data.get("sufficient")) or not queries,
        "missing": [str(m)[:200] for m in (data.get("missing") or [])][:5],
        "follow_up_queries": queries[:3],
    }


async def _research_alt_queries(
    llm: Any, task: str, *, limit: int, exclude: str
) -> list[str]:
    """Ask for alternative phrasings when a hop came back empty.

    Repeating the identical query almost always returns the identical empty
    result, so an unproductive hop broadens the search instead.
    """
    try:
        response = await invoke_model(llm, [HumanMessage(
            content=RESEARCH_QUERY_PROMPT.format(text=task))])
    except Exception as exc:
        logger.debug(f"Query broadening skipped: {exc}")
        return []

    text = response.content if hasattr(response, "content") else str(response)
    queries: list[str] = []
    for line in text.strip().splitlines():
        candidate = line.strip().lstrip("0123456789.-) ").strip()
        # Reject JSON, and reject prose: a real query is short and unpunctuated.
        if len(candidate) < 6 or len(candidate) > 60:
            continue
        if candidate.startswith("{") or "。" in candidate or candidate.endswith("."):
            continue
        if candidate != exclude:
            queries.append(candidate[:120])
    return queries[:limit]


async def _iterative_web_research(
    state: dict, llm: Any, prompt_text: str, *, seed_queries: list[str],
    max_queries: int, max_hops: int, max_sources: int,
) -> dict:
    """Search → read → find gaps → search again, bounded by *max_hops*.

    Returns the accumulated sources (numbered), the merged text, the gap
    reports per hop, and any injection findings seen along the way.
    """
    all_sources: list[dict] = []
    all_synthesis: list[str] = []
    seen_urls: set[str] = set()
    external_findings: list[dict] = []
    knowledge_gaps: list[str] = []
    hops: list[dict] = []
    structured_data = None

    queries = list(seed_queries)
    searched: set[str] = set()
    rounds = 0

    for hop in range(max_hops + 1):
        # Never re-run a query we already searched: an unproductive hop must
        # change the strategy, not burn the budget repeating itself.
        queries = [q for q in queries if q and q not in searched]
        if not queries:
            break

        rounds += 1
        hop_sources = 0
        for query in queries[:max_queries]:
            searched.add(query)
            scraped = await search_and_scrape(query, llm, max_pages=3)
            raw_text = scraped.get("synthesis", "")
            sources = scraped.get("sources", [])
            external_findings.extend(scraped.get("injection_findings") or [])
            if structured_data is None and scraped.get("structured_data"):
                structured_data = scraped["structured_data"]

            for src in sources:
                url = src.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    all_sources.append(src)
                    hop_sources += 1

            if raw_text and len(raw_text) > 50:
                all_synthesis.append(raw_text)

        logger.info(
            f"Research hop {hop + 1}/{max_hops + 1}: "
            f"+{hop_sources} new source(s), total {len(all_sources)}"
        )

        if hop >= max_hops:
            break

        combined_so_far = "\n\n---\n\n".join(all_synthesis)
        # Judge on evidence, not on length: a short but real result must still
        # go through gap analysis, while a genuinely empty hop should broaden
        # the query instead of repeating it.
        has_evidence = bool(all_sources) or len(combined_so_far.strip()) >= _MIN_EVIDENCE_CHARS
        if not has_evidence:
            broader = await _research_alt_queries(
                llm, prompt_text, limit=max_queries, exclude=prompt_text
            )
            queries = broader or [prompt_text]
            logger.info(
                f"Research hop {hop + 1} produced no usable evidence; "
                f"broadening to {len(queries)} alternate quer"
                f"{'y' if len(queries) == 1 else 'ies'}"
            )
            continue

        gap = await _research_missing_gaps(
            llm, prompt_text, combined_so_far,
            [s.get("title", "") for s in all_sources],
        )
        hops.append({
            "hop": hop + 1,
            "new_sources": hop_sources,
            "sufficient": gap["sufficient"],
            "missing": gap["missing"],
        })
        knowledge_gaps.extend(gap["missing"])

        if gap["sufficient"]:
            break
        queries = gap["follow_up_queries"]

    return {
        "sources": all_sources,
        "text": "\n\n---\n\n".join(all_synthesis) if all_synthesis else "",
        "findings": external_findings,
        "gaps": knowledge_gaps[:5],
        "hops": hops,
        "rounds": rounds,
        "structured_data": structured_data,
    }


async def research_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "research"]
    if not my_tasks:
        return {"research_results": []}

    llm = _get_chat_llm(state)
    results = []

    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        try:
            # Prefer configured MCP search/browser tools. If none are available,
            # or they fail, keep the native web-search path as fallback.
            mcp_hits = []
            try:
                from backend.mcp_adapter import mcp_manager, _build_tool_arguments, _result_text
                for spec in mcp_manager.preferred_research_tools()[:2]:
                    arguments = await _build_tool_arguments(state, spec, prompt_text)
                    raw = await mcp_manager.call_tool(spec.skill_name, arguments)
                    text = _result_text(raw)
                    if text:
                        mcp_hits.append({
                            "server": spec.server.name,
                            "tool": spec.name,
                            "text": text[:5000],
                            "raw": raw,
                        })
            except ModelLimit:
                raise
            except Exception as mcp_err:
                logger.debug(f"MCP research tools skipped: {mcp_err}")

            if mcp_hits:
                combined = "\n\n---\n\n".join(
                    f"[MCP:{hit['server']}/{hit['tool']}]\n{hit['text']}"
                    for hit in mcp_hits
                )
                # MCP tool results are external content: screen + fence them.
                guarded, mcp_findings = _screen_external(
                    state, combined, source=f"mcp:{mcp_hits[0]['server']}"
                )
                mcp_sources = _source_catalogue([
                    {"title": f"MCP {hit['server']}/{hit['tool']}", "url": "",
                     "snippet": hit["text"][:300]}
                    for hit in mcp_hits
                ], _research_env_int("AGENT_RESEARCH_MAX_SOURCES", 10))
                synth = await invoke_model(llm, [HumanMessage(
                    content=RESEARCH_SYNTHESIS_PROMPT.format(
                        task=prompt_text,
                        sources=_render_catalogue(mcp_sources),
                        text=guarded,
                    ))])
                synthesis = synth.content if hasattr(synth, "content") else str(synth)
                results.append({
                    "task": prompt_text,
                    "sources": mcp_sources,
                    "synthesis": synthesis,
                    "raw_text": combined[:4000],
                    "structured_data": None,
                    "_from_mcp": True,
                    "safety_findings": mcp_findings,
                    "research_hops": 1,
                })
                continue

            # ── A: Check semantic cache before searching ──
            from backend.research_cache import get_research_cache, get_knowledge_base
            rc = get_research_cache()
            # Try task prompt first, then user request (more stable across runs)
            user_req = state.get("user_request", "")
            # A follow-up should not return the same empty cached search.
            ctx = current_context()
            follow_up = ctx is not None and ctx.incoming is not None
            cached = None if follow_up else await rc.get_similar(prompt_text)
            if not follow_up and not cached and user_req and user_req != prompt_text:
                cached = await rc.get_similar(user_req)
            if cached:
                logger.info(f"Research cache HIT, skipping web search: {prompt_text[:60]}...")
                results.append({
                    "task": prompt_text,
                    "sources": cached.get("sources", []),
                    "synthesis": cached.get("synthesis", ""),
                    "raw_text": cached.get("raw_text", ""),
                    "structured_data": cached.get("structured_data"),
                    "_from_cache": True,
                })
                # Also store under the alternate key for future hits
                await rc.store(prompt_text, cached)
                continue
            # ── End cache check ──

            # With Tavily (agent-optimised search), one call is usually enough.
            # Without Tavily, generate multiple queries for broader coverage.
            from backend.config import get_provider_by_type
            has_tavily = get_provider_by_type("search") is not None

            seed_queries = [prompt_text]
            if not has_tavily and len(prompt_text) > 20:
                kw_resp = await invoke_model(llm, [HumanMessage(
                    content=RESEARCH_QUERY_PROMPT.format(text=prompt_text))])
                extra = kw_resp.content if hasattr(kw_resp, "content") else str(kw_resp)
                for line in extra.strip().split("\n"):
                    q = line.strip().lstrip("0123456789.-) ").strip()
                    if q and len(q) > 5:
                        seed_queries.append(q[:120])

            max_queries = _research_env_int(
                "AGENT_RESEARCH_QUERIES_PER_HOP", 2 if has_tavily else 4
            )
            max_hops = _research_env_int("AGENT_RESEARCH_MAX_HOPS", 2, floor=0)
            max_sources = _research_env_int("AGENT_RESEARCH_MAX_SOURCES", 10)

            search = await _iterative_web_research(
                state, llm, prompt_text,
                seed_queries=seed_queries,
                max_queries=max_queries,
                max_hops=max_hops,
                max_sources=max_sources,
            )
            all_sources = search["sources"]
            combined_text = search["text"]
            external_findings = search["findings"]
            catalogue = _source_catalogue(all_sources, max_sources)

            if combined_text:
                guarded_text, _ = _screen_external(
                    state, combined_text,
                    source=f"research:{prompt_text[:60]}",
                )
                synth = await invoke_model(llm, [HumanMessage(
                    content=RESEARCH_SYNTHESIS_PROMPT.format(
                        task=prompt_text,
                        sources=_render_catalogue(catalogue),
                        text=guarded_text,
                    ))])
                synthesis = synth.content if hasattr(synth, "content") else str(synth)
            else:
                synthesis = "No data found from web search."

            result_entry = {
                "task": prompt_text,
                "sources": catalogue,
                "synthesis": synthesis,
                "raw_text": combined_text[:4000],
                "structured_data": search["structured_data"],
                "research_hops": search["rounds"] or 1,
                "hop_reports": search["hops"],
                "knowledge_gaps": search["gaps"],
            }
            if external_findings:
                result_entry["safety_findings"] = external_findings[:10]
            results.append(result_entry)

            # ── Store in cache + knowledge base ──
            try:
                await rc.store(prompt_text, result_entry)
                kb = get_knowledge_base()
                if kb:
                    await kb.add(prompt_text, result_entry)
            except Exception as cache_err:
                logger.debug(f"Cache store skipped: {cache_err}")
            # ── End cache store ──

        except Exception as e:
            logger.error(f"Research worker error: {e}")
            results.append({"task": prompt_text, "error": str(e), "synthesis": f"Search error: {e}"})

    return {"research_results": results}


# ── Analyst Worker ──

def _research_text(rows: list[dict], *, usable_only: bool = True) -> str:
    return "\n\n".join(
        (r.get("synthesis") or "") + "\n" + (r.get("raw_text") or "")[:2000]
        for r in rows if not usable_only or (
            not r.get("error") and
            (r.get("raw_text") or r.get("synthesis") != "No data found from web search.")
        )
    )


def _collaboration_context(state: dict, task: dict):
    # Never turn a retry into another round of peer calls.
    if task.get("_retry_of") or state.get("_a2a_managed") or (task.get("data") or {}).get("collaboration"):
        return None
    return current_context()


async def analyst_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "analyst"]
    if not my_tasks:
        return {"analyst_results": []}

    research_data = state.get("research_results", [])
    data_source = _research_text(research_data, usable_only=False)
    supplement = []
    ctx = _collaboration_context(state, my_tasks[0])
    if (ctx and (research_data or ctx.has_completed("research"))
            and not _research_text(research_data).strip()
            and not any(r.get("structured_data") for r in research_data)):
        try:
            request = next((r["task"] for r in research_data if r.get("task")), None)
            request = request or my_tasks[0].get("prompt") or state.get("user_request", "")
            reply = await ctx.ask("research", f"请补充可核实的数值和来源，供分析使用。{request}")
            rows = reply.artifact.data.get("research_results", [])
            extra = _research_text(rows).strip()
            if extra:
                data_source = extra
                supplement = [r for r in rows if not r.get("error")]
        except (LocalCallError, asyncio.TimeoutError) as exc:
            logger.warning("Analyst follow-up unavailable: %s", exc)

    llm = _get_chat_llm(state)
    results = []

    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        source = data_source or prompt_text
        try:
            incoming = current_context()
            if incoming and incoming.incoming and incoming.incoming.task.data.get("collaboration"):
                evidence = incoming.incoming.task.data.get("evidence", "")
                source = (f"核对要求：{prompt_text}\n仅允许有明确依据的等值单位换算，"
                          "在 y_label 标明统一单位。无法核实时返回 viable=false。\n"
                          + wrap_untrusted(evidence, source="a2a", limit=5400))
            prompt = ANALYST_PROMPT.format(text=source[:6000])
            resp = await invoke_model(llm, [HumanMessage(content=prompt)])
            content = resp.content if hasattr(resp, "content") else str(resp)

            structured = None
            json_match = re.search(r'\{.*\}', content, re.DOTALL)
            if json_match:
                try:
                    data = json.loads(json_match.group())
                    if data.get("viable") and data.get("labels") and data.get("datasets"):
                        structured = data
                except json.JSONDecodeError:
                    pass

            results.append({
                "task": prompt_text,
                "structured_data": structured,
                "source_data": source[:500],
            })
        except Exception as e:
            logger.error(f"Analyst worker error: {e}")
            results.append({"task": prompt_text, "error": str(e)})

    output = {"analyst_results": results}
    if supplement:
        output["research_results"] = supplement
    return output


# ── Chart Worker ──

async def chart_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "chart"]
    if not my_tasks:
        return {"chart_results": []}

    ctx = _collaboration_context(state, my_tasks[0])
    chart_spec = ctx.incoming.task.data.get("structured_data") if ctx and ctx.incoming else None
    for r in state.get("analyst_results", []):
        if not chart_spec and r.get("structured_data"):
            chart_spec = r["structured_data"]
            break
    if not chart_spec:
        for r in state.get("research_results", []):
            if r.get("structured_data"):
                chart_spec = r["structured_data"]
                break

    delegated = []
    if (ctx and not chart_spec and _research_text(state.get("research_results", [])).strip()
            and all(r.get("error") for r in state.get("analyst_results", []))):
        try:
            reply = await ctx.delegate("analyst", Task(my_tasks[0].get("prompt", "")))
            for row in reply.artifact.data.get("analyst_results", []):
                if row.get("structured_data") and not row.get("error"):
                    chart_spec = row["structured_data"]
                    delegated.append(row)
                    break
        except (LocalCallError, asyncio.TimeoutError) as exc:
            logger.warning("Chart delegation unavailable: %s", exc)

    results = []
    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        try:
            if chart_spec:
                result = await generate_chart(
                    chart_type=chart_spec["chart_type"], title=chart_spec["title"],
                    labels=chart_spec["labels"], datasets=chart_spec["datasets"],
                    x_label=chart_spec.get("x_label", ""), y_label=chart_spec.get("y_label", ""),
                )
                table_md = _build_table_md(chart_spec)
                results.append({
                    "task": prompt_text, "chart_spec": chart_spec,
                    "result": result, "table_markdown": table_md,
                })
            else:
                results.append({
                    "task": prompt_text,
                    "result": {"error": "No structured data from analyst/research"},
                    "fallback": True,
                })
        except Exception as e:
            logger.error(f"Chart worker error: {e}")
            results.append({"task": prompt_text, "result": {"error": str(e)}})

    output = {"chart_results": results}
    if delegated:
        output["analyst_results"] = delegated
    return output


# ── Image Worker ──

async def image_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "image_gen"]
    if not my_tasks:
        return {"image_results": []}

    image_model = state.get("image_model_id", "stabilityai/stable-diffusion-3-5-large")
    llm = _get_chat_llm(state)
    results = []

    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        try:
            enhanced = await invoke_model(llm, [HumanMessage(
                content=IMAGE_ENHANCE_PROMPT.format(prompt=prompt_text))])
            enhanced_text = enhanced.content if hasattr(enhanced, "content") else str(enhanced)
            result = await generate_image(prompt=enhanced_text.strip(), model_id=image_model)
            results.append({"task": prompt_text, "prompt_used": enhanced_text.strip(), "result": result})
        except Exception as e:
            logger.error(f"Image worker error: {e}")
            results.append({"task": prompt_text, "error": str(e)})

    return {"image_results": results}


# ── Video Worker ──

async def video_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "video_gen"]
    if not my_tasks:
        return {"video_results": []}

    video_model = state.get("video_model_id", "")
    results = []

    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        try:
            result = await generate_video(prompt=prompt_text, model_id=video_model)
            if result.get("status") == "unsupported":
                img_result = await generate_image(
                    prompt=f"Key frame of video: {prompt_text}",
                    model_id=state.get("image_model_id", "stabilityai/stable-diffusion-3-5-large"))
                results.append({"task": prompt_text, "result": result, "fallback_image": img_result})
            else:
                results.append({"task": prompt_text, "result": result})
        except Exception as e:
            logger.error(f"Video worker error: {e}")
            results.append({"task": prompt_text, "error": str(e)})

    return {"video_results": results}


# ── Code Worker ──

async def _verify_generated_code(state: dict, llm: Any, task_prompt: str, code: str) -> dict:
    """Run generated Python and let the model repair it until it works.

    Returns a dict merged into the ``code_results`` entry:
    ``code`` (possibly repaired), ``execution`` (runner result) and
    ``execution_summary`` (one line for the synthesizer).
    """
    from backend.tools import code_runner

    if not code_runner.execution_enabled():
        return {"execution": None, "execution_summary": "代码执行已关闭，未运行"}
    if not code_runner.is_runnable_python(code):
        return {"execution": None,
                "execution_summary": "非可直接运行的 Python，按产物交付（未执行）"}

    try:
        attempts = max(1, int(os.environ.get("AGENT_CODE_EXEC_ATTEMPTS", "2")))
    except (TypeError, ValueError):
        attempts = 2

    current = code
    result = None
    used = 0

    for attempt in range(attempts):
        used = attempt + 1
        exec_span = None
        try:
            from backend.observability import current_trace
            from backend.observability.chain import KIND_EXECUTE

            _trace = current_trace()
            if _trace is not None:
                exec_span = _trace.chain.start(
                    KIND_EXECUTE, f"沙箱执行 第 {used} 次", agent="code",
                )
        except Exception:
            exec_span = None

        result = await code_runner.run_python(current)

        if exec_span is not None:
            try:
                from backend.observability import current_trace

                _trace = current_trace()
                if _trace is not None:
                    _trace.chain.finish(
                        exec_span,
                        status="ok" if result.ok else "failed",
                        error=result.summary() if not result.ok else "",
                        exit_code=result.exit_code,
                        seconds=round(result.duration, 2),
                        refused=result.refused,
                    )
            except Exception:
                pass

        _audit_code_execution(state, task_prompt, result, used)

        if result.ok or result.refused:
            break
        if attempt + 1 >= attempts:
            break

        # Feed the failure back so the model repairs its own program.
        try:
            fix = await invoke_model(llm, [HumanMessage(content=CODE_FIX_PROMPT.format(
                task=task_prompt[:400],
                code=current[:6000],
                error=(result.stderr or result.stdout)[-2500:],
            ))])
        except Exception as exc:
            logger.error(f"Code repair call failed: {exc}")
            break
        repaired = fix.content if hasattr(fix, "content") else str(fix)
        if not code_runner.is_runnable_python(repaired):
            break
        current = repaired

    payload = {
        "code": current,
        "execution": result.to_dict() if result else None,
        "execution_summary": result.summary() if result else "未执行",
        "execution_attempts": used,
    }
    if result is not None and not result.ok and not result.refused:
        payload["execution_failed"] = True
    return payload


def _audit_code_execution(state: dict, task_prompt: str, result: Any, attempt: int) -> None:
    """Record every execution decision in the audit trail."""
    try:
        from backend.safety.audit import get_audit_log

        get_audit_log().record(
            "code.execution_refused" if result.refused else "code.executed",
            run_id=state.get("run_id", ""),
            session_id=state.get("session_id", ""),
            stage="execute",
            actor="worker",
            target="code",
            decision="block" if result.refused else "allow",
            risk="high" if result.refused else "medium",
            severity="warning" if (result.refused or not result.ok) else "info",
            message=result.summary(),
            details={
                "task": (task_prompt or "")[:200],
                "attempt": attempt,
                "exit_code": result.exit_code,
                "duration": round(result.duration, 2),
                "timed_out": result.timed_out,
                "findings": [f.get("id") for f in result.findings],
            },
        )
    except Exception as exc:  # auditing must never break execution
        logger.debug(f"Code execution audit skipped: {exc}")


async def code_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "code"]
    if not my_tasks:
        return {"code_results": []}

    llm = _get_chat_llm(state)
    results = []

    for task in my_tasks:
        prompt_text = task.get("prompt", "")
        try:
            resp = await invoke_model(llm, [HumanMessage(
                content=CODE_WORKER_PROMPT.format(prompt=prompt_text))])
            content = resp.content if hasattr(resp, "content") else str(resp)
        except Exception as e:
            logger.error(f"Code worker error: {e}")
            results.append({"task": prompt_text, "error": str(e)})
            continue

        entry: dict = {"task": prompt_text, "code": content}
        try:
            entry.update(await _verify_generated_code(state, llm, prompt_text, content))
        except Exception as e:
            logger.error(f"Code verification error: {e}")
            entry["execution_summary"] = f"自测环节出错：{e}"
        results.append(entry)

    return {"code_results": results}


# ── Parallel PPT Workers ──

async def ppt_planner_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "ppt_planner"]
    if not my_tasks:
        return {"skill_outputs": {}}

    task = my_tasks[0]
    prompt_text = task.get("prompt") or state.get("user_request", "")
    requested_count = _infer_requested_slide_count(state.get("user_request", "") + "\n" + prompt_text)
    research_data = state.get("research_results", [])
    research_text = "\n\n".join(
        (r.get("synthesis", "") + "\n" + r.get("raw_text", "")[:1200]).strip()
        for r in research_data if isinstance(r, dict)
    )[:9000]
    if state.get("_a2a_managed") and state.get("analyst_results"):
        research_text += "\n" + wrap_untrusted(
            json.dumps(state["analyst_results"], ensure_ascii=False), source="analyst", limit=2500,
        )

    llm = _get_chat_llm(state)
    planner_prompt = f"""你是演示文稿策划专家。基于用户请求和研究资料，规划一套 PPT/HTML 演示。

用户请求:
{state.get("user_request", prompt_text)}

研究资料:
{research_text or "(无研究资料，按用户请求规划)"}

只输出 JSON，不要 Markdown。格式:
{{
  "title": "演示标题",
  "theme": "dark-tech | warm-paper | clean-white | cyber-red | gradient-dark",
  "slides": [
    {{
      "index": 1,
      "title": "页标题",
      "goal": "这一页要完成的表达目标",
      "bullets": ["要点1", "要点2", "要点3"],
      "visual": "建议的图形/布局/图示",
      "speaker_note": "这一页讲述提示"
    }}
  ]
}}

要求:
- 页数 5-8 页，除非用户明确指定
- 每页只负责一个明确观点
- 标题页保持简洁；正文页控制信息密度，优先大字号与图形化表达
- 尽量把研究资料中的事实、数字、来源名称分配到具体页面
- 每页至少规划一个具体图形（图表、流程、关系图、时间线或图标组），visual 要写清构图与数据
- 演示要形成连贯叙事：背景/问题 → 核心机制/证据 → 洞察/行动，不要堆砌孤立页面
"""
    try:
        resp = await asyncio.wait_for(
            invoke_model(llm, [HumanMessage(content=planner_prompt)]),
            timeout=180,
        )
        content = resp.content if hasattr(resp, "content") else str(resp)
        data = _json_from_text(content)
        if not isinstance(data, dict):
            raise ValueError("planner returned non-JSON")
    except ModelLimit:
        raise
    except Exception as e:
        logger.warning(f"PPT planner fallback: {e}")
        data = {
            "title": state.get("user_request", "演示文稿")[:60],
            "theme": "dark-tech",
            "slides": [
                {"index": 1, "title": "主题概览", "goal": "说明演示主题和背景", "bullets": [prompt_text], "visual": "标题页与核心关键词"},
                {"index": 2, "title": "关键信息", "goal": "总结研究得到的核心事实", "bullets": [research_text[:300] or prompt_text], "visual": "信息卡片组"},
                {"index": 3, "title": "结构拆解", "goal": "拆解主要逻辑", "bullets": ["背景", "机制", "影响"], "visual": "流程图"},
                {"index": 4, "title": "重点洞察", "goal": "提炼可行动结论", "bullets": ["洞察一", "洞察二", "洞察三"], "visual": "对比图"},
                {"index": 5, "title": "总结", "goal": "收束观点并给出下一步", "bullets": ["总结", "建议", "行动"], "visual": "结论页"},
            ],
        }

    from backend.tools.ppt_run_store import new_deck_id, save_plan

    data["slides"] = _normalize_ppt_slides(data, requested_count, prompt_text)
    data["theme"] = data.get("theme") or "dark-tech"
    data["deck_id"] = task.get("deck_id") or data.get("deck_id") or new_deck_id()
    data["requested_slide_count"] = requested_count
    save_plan(data["deck_id"], data)

    slide_tasks = [
        {
            "agent": "ppt_slide",
            "depends_on": [task["id"]] if task.get("id") else [],
            "prompt": f"生成第 {slide['index']} 页: {slide.get('title', '')}",
            "slide_index": slide["index"],
            "slide_spec": slide,
            "deck_id": data["deck_id"],
            "task_group": "ppt_slides",
        }
        for slide in data["slides"]
    ]
    slide_tasks.append({
        "agent": "ppt_assembler",
        "prompt": "合并所有并行生成的 PPT 页面 HTML，输出完整翻页演示。",
        "deck_id": data["deck_id"],
        "task_group": "ppt_assemble",
    })

    return {
        "skill_outputs": {"ppt_planner": [data]},
        "_add_tasks": slide_tasks,
    }


async def ppt_slide_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "ppt_slide"]
    if not my_tasks:
        return {"skill_outputs": {}}

    plan = _extract_ppt_plan(state)
    all_slides = plan.get("slides", [])
    total = len(all_slides) or len(my_tasks)
    theme = plan.get("theme", "dark-tech")
    # Slide generation doesn't need 4096 output tokens — a single
    # <section> fragment is 80-220 lines of HTML.  Smaller max_tokens
    # also reduces provider-side latency.
    model_id = state.get("chat_model_id", "")
    llm = create_chat_model(
        model_id or "deepseek-ai/DeepSeek-V3",
        temperature=0.7,
        max_tokens=2048,
    )

    async def _gen_one(task: dict) -> dict:
        deck_id = task.get("deck_id") or plan.get("deck_id") or ""
        slide = task.get("slide_spec") or {}
        if not slide:
            idx = int(task.get("slide_index") or 1)
            slide = next((s for s in all_slides if int(s.get("index", 0)) == idx), {})
        idx = int(slide.get("index") or task.get("slide_index") or 1)

        # Pick a layout hint so neighbouring slides don't all look the same.
        # The same rotation is used by _fallback_slide_html so fallback slides
        # also vary.
        layout_hint = [
            "双栏布局：左侧列表，右侧是一个带 SVG 图标/图形的视觉卡片",
            "Hero 大标题布局：居中排版，大字标题，icon 点缀，适合封面/总结页",
            "三卡片布局：三个信息卡片并排，每张卡片包含编号 + 要点",
            "时间线/步骤布局：左侧竖线，右侧按步骤排列要点，适合流程/演进类内容",
            "大数字/统计布局：放大关键数据，给每个数据一个独立卡片",
        ][idx % 5]

        prompt = f"""你是单页 PPT HTML 设计师，严格遵循 ppt-animation 规范。只生成一个 <section class="slide">...</section> 片段，不要完整 html/head/body。

整套演示标题: {plan.get("title", state.get("user_request", ""))}
主题风格: {theme}
总页数: {total}

当前页 JSON:
{json.dumps(slide, ensure_ascii=False, indent=2)}

建议布局: {layout_hint}

硬性要求:
- 根元素必须是 <section class="slide" data-slide="{idx}">，不要额外加 layout class（框架自动处理）
- <section> 上不要设置 display/position/width/height 等布局属性（由演示框架统一管理）
- 必须包含 h1 标题、核心要点、至少一个**具体的内联 SVG/CSS 图形**（不要只用文字描述 visual 区域，要真的画出来 — 柱状图/流程图/卡片组/时间线/图标组等）
- 文本要适合全屏演示：大标题、简短正文、重点关键词高亮，避免密集小字
- 重要内容元素添加 class="reveal"；顺序为标题 → 正文 → 图形/要点，框架会统一执行 1.5-2.5 秒的依次缓入
- 可以使用内联 SVG/CSS class 装饰（内部元素），但不要输出 <script>
- 不要引入外部资源
- 控制在 80-220 行以内
- 用 page-no div 标注页码 {idx}/{total}
"""
        status = "ok"
        error = ""
        try:
            async with _SLIDE_LLM_SEM:
                resp = await asyncio.wait_for(
                    invoke_model(llm, [HumanMessage(content=prompt)]),
                    timeout=150,
                )
            html = _first_html_fragment(resp.content if hasattr(resp, "content") else str(resp))
            if "<section" not in html:
                raise ValueError("missing section")
            # Strip inline styles that would conflict with deck navigation CSS
            html = _sanitize_slide_html(html)
        except ModelLimit:
            raise
        except Exception as e:
            logger.warning(f"PPT slide {idx} fallback: {e}")
            status = "fallback"
            error = str(e)
            html = _fallback_slide_html(slide, total)

        if deck_id:
            from backend.tools.ppt_run_store import save_slide
            save_slide(
                deck_id,
                idx,
                html=html,
                title=slide.get("title", f"Slide {idx}"),
                status=status,
                error=error,
            )

        return {
            "task": task.get("prompt", ""),
            "deck_id": deck_id,
            "slide_index": idx,
            "html": html,
            "title": slide.get("title", f"Slide {idx}"),
            "status": status,
            "error": error,
        }

    results = await asyncio.gather(*[_gen_one(task) for task in my_tasks])
    return {"skill_outputs": {"ppt_slide": list(results)}}


async def ppt_assembler_worker(state: dict) -> dict:
    my_tasks = [t for t in state.get("tasks", []) if t.get("agent") == "ppt_assembler"]
    if not my_tasks:
        return {"skill_outputs": {}}

    plan = _extract_ppt_plan(state)
    deck_id = my_tasks[0].get("deck_id") or plan.get("deck_id") or ""
    title = plan.get("title") or state.get("user_request", "PPT 演示")
    theme = plan.get("theme", "dark-tech")
    slide_items = state.get("skill_outputs", {}).get("ppt_slide", [])
    by_index: dict[int, dict] = {
        int(s.get("slide_index", 0)): s
        for s in slide_items
        if isinstance(s, dict) and s.get("html") and int(s.get("slide_index", 0) or 0) > 0
    }

    if deck_id:
        from backend.tools.ppt_run_store import load_slide_html, read_manifest
        manifest = read_manifest(deck_id)
        for key, meta in (manifest.get("slides") or {}).items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                continue
            if idx in by_index:
                continue
            stored_html = load_slide_html(deck_id, idx)
            if stored_html:
                by_index[idx] = {
                    "deck_id": deck_id,
                    "slide_index": idx,
                    "html": stored_html,
                    "title": meta.get("title", f"Slide {idx}"),
                    "status": meta.get("status", "stored"),
                    "error": meta.get("error", ""),
                }

    expected_slides = [
        int(slide.get("index") or idx + 1)
        for idx, slide in enumerate(plan.get("slides", []))
        if isinstance(slide, dict)
    ] or sorted(by_index.keys())
    total = len(expected_slides)
    failed_slides: list[dict] = []
    complete_items: list[dict] = []

    for slide_idx in expected_slides:
        item = by_index.get(slide_idx)
        slide_spec = next(
            (s for s in plan.get("slides", []) if int(s.get("index", 0) or 0) == slide_idx),
            {"index": slide_idx, "title": f"Slide {slide_idx}", "bullets": [], "visual": ""},
        )
        if not item:
            placeholder = _fallback_slide_html(slide_spec, total)
            item = {
                "deck_id": deck_id,
                "slide_index": slide_idx,
                "html": placeholder,
                "title": slide_spec.get("title", f"Slide {slide_idx}"),
                "status": "missing-placeholder",
                "error": "slide was not generated in this run",
            }
            if deck_id:
                from backend.tools.ppt_run_store import save_slide
                save_slide(
                    deck_id,
                    slide_idx,
                    html=placeholder,
                    title=item["title"],
                    status=item["status"],
                    error=item["error"],
                )
        if item.get("status") not in ("ok", "stored"):
            failed_slides.append({
                "slide_index": slide_idx,
                "status": item.get("status", ""),
                "error": item.get("error", ""),
                "title": item.get("title", f"Slide {slide_idx}"),
            })
        complete_items.append(item)

    # Safety net: sanitise inline styles that may have been stored before
    # the sanitizer was introduced (or generated by older LLM runs).
    for item in complete_items:
        item["html"] = _apply_ppt_animation_contract(
            item["html"], int(item.get("slide_index") or 1)
        )

    sections = "\n\n".join(item["html"] for item in complete_items)
    css = _deck_theme_css(theme)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{html_lib.escape(str(title))}</title>
<style>
* {{ box-sizing: border-box; }}
html, body {{ margin:0; width:100%; height:100%; overflow:hidden; }}
{css}
.deck {{ width:100vw; height:100vh; position:relative; overflow:hidden; }}
.slide {{
  display:none; width:100vw; height:100vh; aspect-ratio:16/9; padding:5.8vh 6.5vw; position:absolute; inset:0; overflow:hidden;
}}
.slide.active {{ display:block; animation: slideIn .55s cubic-bezier(.2,.7,.2,1) both; }}
.slide.active.layout-hero {{ display:flex; }}
.kicker {{ font-size:1.1vw; letter-spacing:.12em; text-transform:uppercase; margin-bottom:1.2vh; }}
h1 {{ font-size:4vw; line-height:1.05; margin:0 0 2vh; max-width:78vw; }}
.lead {{ font-size:1.55vw; line-height:1.55; max-width:72vw; opacity:.88; }}
.grid {{ display:grid; grid-template-columns:1.05fr .95fr; gap:4vw; align-items:center; margin-top:4vh; }}
ul {{ margin:0; padding-left:1.3em; font-size:1.35vw; line-height:1.8; }}
.visual {{ min-height:34vh; border:1px solid; border-radius:22px; display:flex; flex-direction:column; gap:1.2vh; align-items:center; justify-content:center; padding:2vw; font-size:1.55vw; text-align:center; box-shadow:0 24px 80px rgba(0,0,0,.28); }}
.visual svg {{ flex-shrink:0; opacity:.85; }}
/* ── Layout variants (used by fallback & encouraged in LLM prompt) ── */
.layout-hero {{ display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; }}
.hero-badge {{ display:inline-block; border:1px solid; border-radius:30px; padding:0.5vh 1.8vw; font-size:1vw; letter-spacing:.08em; margin-bottom:2.5vh; opacity:.85; }}
.hero-icons {{ display:flex; gap:2.5vw; margin-top:4vh; opacity:.72; }}
.layout-cards .card-row {{ display:flex; gap:2vw; margin-top:4vh; justify-content:center; }}
.card {{ flex:1; max-width:22vw; border:1px solid; border-radius:20px; padding:2.5vh 1.8vw; text-align:center; backdrop-filter:blur(6px); }}
.card-num {{ font-size:2.2vw; font-weight:800; margin-bottom:1vh; }}
.card p {{ font-size:1.2vw; line-height:1.5; opacity:.88; margin:0; }}
.layout-timeline .timeline {{ margin-top:5vh; padding-left:3vw; border-left:3px solid rgba(255,255,255,.18); }}
.step {{ display:flex; align-items:center; gap:1.5vw; padding:1.2vh 0; font-size:1.35vw; position:relative; }}
.step-dot {{ width:14px; height:14px; border-radius:50%; flex-shrink:0; margin-left:-8.5px; box-shadow:0 0 12px currentColor; }}
.layout-stats .stat-row {{ display:flex; gap:2.5vw; margin-top:5vh; justify-content:center; }}
.stat {{ flex:1; max-width:24vw; border:1px solid; border-radius:24px; padding:3vh 2vw; text-align:center; backdrop-filter:blur(6px); }}
.stat-num {{ font-size:1.6vw; font-weight:700; line-height:1.4; }}
.reveal {{ opacity:0; transform:translateY(28px); transition:opacity .58s ease, transform .58s cubic-bezier(.2,.7,.2,1); transition-delay:calc((var(--reveal-order, 1) - 1) * 140ms); }}
.slide.active .reveal {{ opacity:1; transform:none; }}
.page-no {{ position:absolute; right:4vw; bottom:3vh; font-size:1vw; opacity:.75; }}
.page-no::after {{ content:' / {total}'; }}
.progress {{ position:fixed; left:0; top:0; height:4px; width:100%; background:rgba(255,255,255,.12); z-index:10; }}
.progress > span {{ display:block; height:100%; width:0; background:linear-gradient(90deg,#38bdf8,#f97316); transition:width .25s ease; }}
.click-zone {{ position:fixed; top:0; bottom:0; width:14vw; z-index:20; cursor:pointer; }}
.click-zone.prev {{ left:0; }} .click-zone.next {{ right:0; }}
@keyframes slideIn {{ from {{ opacity:0; transform:translateY(18px); }} to {{ opacity:1; transform:none; }} }}
@media (prefers-reduced-motion: reduce) {{ .slide,.reveal {{ animation:none !important; transition:none !important; }} }}
</style>
</head>
<body>
<div class="progress"><span id="bar"></span></div>
<main class="deck">
{sections}
</main>
<div class="click-zone prev" aria-label="上一页"></div>
<div class="click-zone next" aria-label="下一页"></div>
<script>
const slides = Array.from(document.querySelectorAll('.slide'));
let current = 0;
let wheelLocked = false;
function show(i) {{
  if (!slides.length) return;
  current = (i + slides.length) % slides.length;
  slides.forEach((s, idx) => s.classList.toggle('active', idx === current));
  const bar = document.getElementById('bar');
  if (bar) bar.style.width = (((current + 1) / Math.max(slides.length, 1)) * 100) + '%';
}}
document.addEventListener('keydown', (e) => {{
  if (['ArrowRight','PageDown',' '].includes(e.key)) {{ e.preventDefault(); show(current + 1); }}
  if (['ArrowLeft','PageUp'].includes(e.key)) {{ e.preventDefault(); show(current - 1); }}
  if (e.key === 'Home') show(0);
  if (e.key === 'End') show(slides.length - 1);
}});
document.querySelector('.click-zone.prev').addEventListener('click', () => show(current - 1));
document.querySelector('.click-zone.next').addEventListener('click', () => show(current + 1));
document.addEventListener('wheel', (e) => {{
  if (wheelLocked || Math.abs(e.deltaY) < 8) return;
  wheelLocked = true;
  show(current + (e.deltaY > 0 ? 1 : -1));
  setTimeout(() => {{ wheelLocked = false; }}, 650);
}}, {{ passive:true }});
let touchStartX = 0;
document.addEventListener('touchstart', (e) => {{ touchStartX = e.changedTouches[0].clientX; }}, {{ passive:true }});
document.addEventListener('touchend', (e) => {{
  const delta = e.changedTouches[0].clientX - touchStartX;
  if (Math.abs(delta) > 48) show(current + (delta < 0 ? 1 : -1));
}}, {{ passive:true }});
show(0);
</script>
</body>
</html>"""

    from backend.api import save_skill_html
    saved = save_skill_html("ppt-animation", html, title=str(title))
    if deck_id:
        from backend.tools.ppt_run_store import save_artifact
        save_artifact(deck_id, "assembled_html", {
            "html_url": saved["html_url"],
            "html_path": saved["file_path"],
            "title": saved["title"],
            "slides": total,
            "failed_slides": failed_slides,
        })

    return {"skill_outputs": {"ppt-animation": [{
        "task": my_tasks[0].get("prompt", ""),
        "result": html,
        "deck_id": deck_id,
        "html_url": saved["html_url"],
        "html_title": saved["title"],
        "html_path": saved["file_path"],
        "slides": total,
        "failed_slides": failed_slides,
        "source": "parallel-ppt",
    }]}}


# ── Synthesizer ──

async def synthesizer_node(state: dict) -> dict:
    """Synthesize all worker results into a markdown response.

    When _skip_synthesizer is True (streaming path), this is a no-op —
    the streaming orchestrator handles synthesis with token-level streaming.
    """
    if state.get("final_response") or state.get("_skip_synthesizer"):
        return {}

    from backend.agents.a2a.collaboration import gap_notice
    notice = gap_notice(state)
    llm = _get_chat_llm(state)

    table_blocks = ""
    for cr in state.get("chart_results", []):
        if cr.get("table_markdown"):
            title = cr.get("chart_spec", {}).get("title", "数据表")
            table_blocks += f"\n\n**{title}**\n\n{cr['table_markdown']}\n"

    # ── Extract HTML links from skill outputs ──
    html_links_section = ""
    for skill_name, items in state.get("skill_outputs", {}).items():
        for item in (items or []):
            if isinstance(item, dict) and item.get("html_url"):
                title = item.get("html_title", skill_name)
                html_links_section += (
                    f"\n- [{title}]({item['html_url']}) (generated by {skill_name})"
                )
    if html_links_section:
        html_links_section = (
            "\n\n## Generated HTML Files (must include as links)\n"
            + html_links_section
            + "\n"
        )

    prompt = f"""Synthesize agent results.

Original request: {state["user_request"]}

Research: {_fmt(state.get("research_results", []))}
Analyst data: {_fmt(state.get("analyst_results", []))}
Charts: {_fmt(state.get("chart_results", []))}
Images: {_fmt(state.get("image_results", []))}
Videos: {_fmt(state.get("video_results", []))}
Code: {_fmt(state.get("code_results", []))}
Skill outputs: {_fmt(state.get("skill_outputs", {}))}
{html_links_section}
Include these tables in response (copy verbatim):
{table_blocks}
For revised charts, use the values and units of the final chart and table over earlier drafts.

Create comprehensive markdown response with data tables and chart descriptions.
If there are Generated HTML Files above, you MUST include them as [Title](url) markdown links."""

    full = ""
    try:
        async for chunk in llm.astream([HumanMessage(content=prompt)]):
            text = chunk.content if hasattr(chunk, "content") else str(chunk)
            if text:
                full += text
    except Exception as e:
        logger.error(f"Synthesizer stream error: {e}")

    if not full:
        # Fallback: return research data directly instead of empty response
        logger.warning("Synthesizer produced empty output — using raw research")
        research_text = ""
        for r in state.get("research_results", []):
            syn = r.get("synthesis", "")
            if syn and len(syn) > 50:
                research_text = syn[:2000]
                break
        return {"final_response": (research_text or "No data available.") + notice}

    return {"final_response": full + notice}


# ── Worker Map ──

WORKER_MAP: dict[str, callable] = {
    "research": research_worker,
    "analyst": analyst_worker,
    "chart": chart_worker,
    "image_gen": image_worker,
    "video_gen": video_worker,
    "code": code_worker,
    "ppt_planner": ppt_planner_worker,
    "ppt_slide": ppt_slide_worker,
    "ppt_assembler": ppt_assembler_worker,
}
"""Maps built-in agent type names to their worker functions."""
