"""Bounded model decisions over an individual DAG branch's reviewed evidence."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.agents.a2a import LocalCallError, Task
from backend.agents.a2a.guard import PEERS
from backend.models.provider import create_chat_model
from backend.prompts import COLLABORATION_PROMPT
from backend.safety.injection import wrap_untrusted
from backend.safety.redact import redact
from backend.safety.meter import ModelLimit, invoke_model


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    tool: Literal["discover_agents", "ask_agent", "delegate_task", "request_revision",
                  "submit_artifact", "report_issue"]
    target: str = Field(default="", max_length=50)
    request: str = Field(default="", max_length=600)
    issue: str = Field(default="", max_length=400)


def _round_limit():
    try:
        return max(1, min(10, int(os.getenv("AGENT_A2A_MAX_ROUNDS", "5"))))
    except ValueError:
        return 5


def _decision(text):
    body = text.strip()
    if body.startswith("```") and body.endswith("```"):
        body = body[3:-3].strip().removeprefix("json").strip()
    return Action.model_validate_json(body)


def _render(value, limit):
    return redact(json.dumps(value, ensure_ascii=False, default=str))[:limit]


def gap_notice(state):
    """Keep outstanding handoffs visible even when the final model omits them."""
    unresolved = {c.get("task_id") for c in (state.get("_verification") or {}).get("unmet", [])}
    notes = []
    for tid, record in state.get("_collaboration", {}).items():
        issue = record.get("issue")
        if tid in unresolved and issue:
            text = " ".join(redact(issue).split())
            notes.append("- " + re.sub(r"([\\`*_{}\[\]()<>!|])", r"\\\1", text))
    return "\n\n**仍需核实**\n" + "\n".join(dict.fromkeys(notes)) if notes else ""


def _research(rows):
    # Limit each branch to summaries, open questions and extracted figures.
    return [{"text": (r.get("synthesis") or r.get("raw_text") or "")[:1500],
             "gaps": (r.get("knowledge_gaps") or [])[:3],
             "sources": [{"title": str(s.get("title", ""))[:100], "url": str(s.get("url", ""))[:250]}
                         for s in (r.get("sources") or [])[:3] if isinstance(s, dict)],
             "structured_data": r.get("structured_data")}
            for r in rows[:5] if isinstance(r, dict) and not r.get("error")]


def _has_data(row):
    text = (row.get("raw_text") or row.get("synthesis") or "").strip()
    return bool(row.get("structured_data") or (text and text != "No data found from web search."))


def valid_spec(spec):
    """Reject a malformed revision before it can replace the chart input."""
    if not isinstance(spec, dict) or not spec.get("title") or not spec.get("chart_type"):
        return False
    if spec.get("viable") is False or re.search(r"混合单位|单位不一致|mixed units", str(spec.get("y_label")), re.I):
        return False
    labels, sets = spec.get("labels"), spec.get("datasets")
    if not isinstance(labels, list) or not labels or not isinstance(sets, list) or not sets:
        return False
    units = set()
    for series in sets:
        if not isinstance(series, dict) or not isinstance(series.get("values"), list):
            return False
        values = series["values"]
        if series.get("unit"):
            units.add(str(series["unit"]).strip())
        if len(values) != len(labels) or any(
            type(v) not in (float, int) or not abs(v) <= sys.float_info.max for v in values
        ):
            return False
    return len(units) <= 1


def new_session(ctx, worker, reviewer):
    if not ctx or ctx.incoming or ctx.agent not in PEERS:
        return None
    if os.getenv("AGENT_A2A_AUTONOMY", "1").lower() in ("0", "off", "false"):
        return None
    from backend.agents.builtin_workers import WORKER_MAP
    if worker is WORKER_MAP.get(ctx.agent):
        return Collaboration(ctx, reviewer)
    return None


class Collaboration:
    """One coordinator per top-level worker. Peer calls execute their domain worker once."""

    def __init__(self, ctx, reviewer):
        self.ctx = ctx
        self.reviewer = reviewer
        self.rounds = []
        self.stop = ""
        self.issue = ""
        self.research = []
        self.analysis = []
        self.targets = {c.name: redact(c.description or "")[:180] for c in ctx.discover()
                        if c.name in PEERS[ctx.agent] and c.name not in ctx.path}
        self.seen = set()

    def record(self):
        return {"agent": self.ctx.agent, "rounds": self.rounds,
                "stop": self.stop, "issue": self.issue}

    def _stop(self, code, issue=""):
        self.stop = code
        self.issue = redact(issue)[:600]

    async def _choose(self, state, evidence):
        name = state.get("router_model_id") or state.get("chat_model_id") or "deepseek-ai/DeepSeek-V3"
        model = create_chat_model(
            model_id=name,
            temperature=0, max_tokens=400, max_retries=0,
        )
        payload = {
            "agent": self.ctx.agent, "targets": list(self.targets),
            "goal": state.get("user_request", "")[:1000],
            "task": state["_current_task"].get("prompt", "")[:1000],
        }
        prompt = _render(payload, 3000) + "\n" + wrap_untrusted(
            _render(self.rounds, 7000), source="history",
        ) + "\n" + wrap_untrusted(
            _render(evidence, 10000), source="branch_evidence",
        )
        result = await asyncio.wait_for(invoke_model(model, [
            SystemMessage(content=COLLABORATION_PROMPT), HumanMessage(content=prompt),
        ], model_id=name, max_tokens=400), timeout=30)
        return result

    async def _peer(self, action, row, evidence):
        target = action.target
        if target not in self.targets or not action.request:
            self._stop("invalid_target", "协作对象不可用或请求为空，需主管核对任务范围。")
            return
        request = redact(action.request)
        key = (target, "".join(request.casefold().split()))
        if key in self.seen:
            self._stop("repeated_request", f"重复请求仍未解决：{request}")
            return
        self.seen.add(key)
        row.update(target=target, request=request)
        # Only Analyst needs the current branch's evidence and prior version.
        data = {"collaboration": True}
        if target == "analyst":
            data["evidence"] = _render(evidence, 5500)
        task = Task(request, data)
        try:
            if action.tool == "delegate_task":
                reply = await self.ctx.delegate(target, task)
            elif action.tool == "request_revision":
                reply = await self.ctx.request_revision(target, task)
            else:
                reply = await self.ctx.ask(target, request, data=data)
        except (LocalCallError, asyncio.TimeoutError) as exc:
            code = exc.code if isinstance(exc, LocalCallError) else "timeout"
            note = {"approval": "需要人工审批", "blocked": "安全审查未通过",
                    "cycle": "检测到循环等待", "depth": "委派层数达到上限",
                    "budget": "运行预算不足", "timeout": "协作请求超时"}.get(code, "同伴调用失败")
            row["message_id"] = self.ctx.last_request_id
            self._stop(code, f"{note}，未解决：{request}")
            return
        row.update(message_id=reply.reply_to, reply_id=reply.message_id,
                   task_id=reply.task.id, artifact=reply.artifact.name)
        results = reply.artifact.data.get(f"{target}_results")
        rows = [r for r in results if isinstance(r, dict) and not r.get("error")] if isinstance(results, list) else []
        if target == "research":
            rows = [r for r in rows if _has_data(r)]
            self.research = rows + self.research
            self.analysis = []  # a previous extraction cannot cover newly supplied evidence
        else:
            rows = [r for r in rows if valid_spec(r.get("structured_data"))]
            if rows:
                self.analysis = rows
        if not rows:
            self._stop("no_evidence", f"{target} 未返回可用证据，未解决：{request}")
            return
        row["result_count"] = len(rows)
        row["reply_summary"] = _render(_research(rows) if target == "research"
                                       else rows[0]["structured_data"], 350)

    async def _loop(self, state, sources):
        for number in range(len(self.rounds) + 1, _round_limit() + 1):
            if self.reviewer.budget.expired:
                self._stop("budget", "运行时间预算已耗尽，协作未完成。")
                return
            evidence = {
                "analysis": [r.get("structured_data") for r in
                             (self.analysis or state.get("analyst_results", []))[:3]],
                "research": _research(self.research + sources),
            }
            row = {"round": number}
            start = time.monotonic()
            try:
                response = await self._choose(state, evidence)
                usage = getattr(response, "usage_metadata", None) or {}
                row["tokens"] = usage.get("total_tokens")
                action = _decision(response.content)
            except ModelLimit as exc:
                self._stop("budget", str(exc))
            except (ValidationError, TypeError, AttributeError):
                self._stop("invalid_action", "无法识别协作决策，需主管检查任务。")
            except Exception as exc:
                row["failure"] = type(exc).__name__
                if not self.rounds:
                    self._stop("fallback_v1")
                else:
                    self._stop("decision_error", "协作中断，已收到的资料尚未核实。")
            else:
                row["tool"] = action.tool
                if action.tool == "submit_artifact":
                    self._stop("submitted")
                elif action.tool == "report_issue":
                    self._stop("reported", action.issue or "资料存在未解决的分歧。")
                elif action.tool == "discover_agents":
                    if any(r.get("tool") == "discover_agents" for r in self.rounds):
                        self._stop("repeated_discovery", "重复查询同伴，未能完成任务。")
                    row["agents"] = self.targets
                else:
                    await self._peer(action, row, evidence)
            row["duration_ms"] = round((time.monotonic() - start) * 1000)
            self.rounds.append(row)
            self.ctx.record_decision(row)
            if self.stop:
                return
        self._stop("round_limit", "协作轮次耗尽，尚未确认：" + self.rounds[-1].get("request", "任务结果"))

    async def run(self, state, worker):
        # Research checks its own search. Other workers validate their inputs
        # before creating a chart, slide deck or numerical analysis.
        initial = None
        if self.ctx.agent == "research":
            initial = await worker(state)
            if not initial.get("research_results") or any(r.get("error") for r in initial["research_results"]):
                return initial
        if not self.stop:
            await self._loop(state, (initial or state).get("research_results", []))
        if self.issue:
            return {f"{self.ctx.agent}_results": [{"error": self.issue}]}
        if self.stop == "fallback_v1":
            return initial if initial is not None else await worker(state)
        if self.ctx.agent == "chart":
            specs = self.analysis or state.get("analyst_results", [])
            candidate = next((r["structured_data"] for r in specs + state.get("research_results", [])
                              if r.get("structured_data")), None)
            if (self.research and not self.analysis) or not valid_spec(candidate):
                self._stop("unverified_chart", "图表数据尚未完成核对，请检查补充资料、单位和数值。")
                return {"chart_results": [{"error": self.issue}]}
        prepared = {**state, "_a2a_managed": True}
        if self.research:
            prepared["research_results"] = self.research + state.get("research_results", [])
        if self.analysis:
            prepared["analyst_results"] = self.analysis
        result = initial if initial is not None else await worker(prepared)
        if self.research:
            result["research_results"] = self.research
        if self.analysis:
            result["analyst_results"] = self.analysis
        return result
