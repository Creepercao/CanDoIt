"""API for CanDoIt's local e-commerce demo."""

from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path as ApiPath, Query, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator

from backend.customer_quality import (
    compare_draft_quality, compare_saved_scenario_batches, replay_draft_conversation, review_draft_boundaries, run_quality,
    select_comparison_turns,
)
from backend.customer_quality_report import (
    render_batch_comparison, render_boundary_report, render_quality_report, render_scenario_batch_report,
)
from backend.customer_service import (
    CHANNELS, DEMO_DATE, ORDERS, PRODUCTS, SupportStore, published_batch_scenario_inputs, scenario_batch_hash, visible_order,
)

router = APIRouter(prefix="/customer-service", tags=["customer-service"])
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
OrderId = Annotated[str, StringConstraints(pattern=r"^DEMO-\d{4}$")]
DraftHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
DraftHistoryEntryId = Annotated[int, ApiPath(ge=1, le=2**63 - 1)]
BatchRunId = Annotated[int, ApiPath(ge=1, le=2**63 - 1)]


class StartSession(BaseModel):
    buyer: Literal["a", "b"] = "a"


class Ask(BaseModel):
    message: Text
    product: Literal["cream", "cleanser"] = "cream"
    channel: Literal["web", "live"] = "web"


class SubmitTicket(BaseModel):
    request_id: UUID
    order_id: OrderId | None = None
    summary: Text
    message_id: Annotated[int, Field(ge=1)] | None = None


class AfterSale(BaseModel):
    order_id: OrderId
    summary: Text


class StaffAction(BaseModel):
    action: Literal["claim", "reply", "resolve", "release"]
    text: Text | None = None
    handoff_note: Text | None = None


class RuleDraft(BaseModel):
    base_rule_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    source_rule_id: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    starts_at: date
    ends_at: date | None = None
    body: Text


class CreateRuleDraft(RuleDraft):
    request_id: UUID | None = None


class PublishRule(BaseModel):
    draft_sha256: DraftHash
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None = None
    review_sha256: DraftHash | None = None
    batch_run_id: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None


class EditRuleDraft(RuleDraft):
    draft_sha256: DraftHash


class RebaseRuleDraft(BaseModel):
    draft_sha256: DraftHash
    target_rule_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class ArchiveRuleDraft(BaseModel):
    draft_sha256: DraftHash
    archived: bool


class ReuseDraftBody(BaseModel):
    draft_sha256: DraftHash


class DraftConversation(BaseModel):
    draft_sha256: DraftHash
    as_of: date = DEMO_DATE
    buyer: Literal["a", "b"] = "a"
    product: Literal["cream", "cleanser"] = "cream"
    channel: Literal["web", "live"] = "web"
    questions: Annotated[list[Text], Field(min_length=1, max_length=6)]


class SaveDraftScenario(DraftConversation):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ReplayDraftScenario(BaseModel):
    draft_sha256: DraftHash


class ReplayDraftScenarios(ReplayDraftScenario):
    scenario_ids: Annotated[list[UUID], Field(min_length=1, max_length=12)]

    @field_validator("scenario_ids")
    @classmethod
    def unique_scenarios(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("请选择不同的试跑场景。")
        return value


class RestoreDraftScenarios(ReplayDraftScenarios, extra="forbid"):
    restore_archives: dict[UUID, Annotated[str, Field(min_length=1, max_length=64)]] = Field(max_length=12)


class ComparisonTurn(BaseModel, extra="forbid"):
    scenario_id: UUID
    turn: Annotated[int, Field(strict=True, ge=1, le=6)]


class ComparisonSelection(BaseModel, extra="forbid"):
    turns: Annotated[list[ComparisonTurn], Field(min_length=1, max_length=12 * 6)]


class ReviewedDraftScenarioBatch(ReplayDraftScenarios):
    batch_sha256: DraftHash


ScenarioDateMode = Literal["keep", "shift", "shift_end"]


class ImportPublishedScenarios(ReplayDraftScenarios):
    date_mode: ScenarioDateMode = "keep"
    date_overrides: dict[UUID, ScenarioDateMode] = Field(default_factory=dict, max_length=12)

    def scenario_overrides(self):
        return {key.hex: value for key, value in self.date_overrides.items()}


class ConfirmScenarioImport(ImportPublishedScenarios):
    restore_archives: dict[UUID, Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=dict, max_length=12)


class ArchiveDraftScenario(BaseModel):
    archived: bool


def get_store():
    return SupportStore(Path(__file__).resolve().parents[2] / "temp" / "customer-service.sqlite")


@dataclass(frozen=True)
class DemoSession:
    buyer: str
    token: str
    store: SupportStore


def get_session(
    response: Response,
    store: Annotated[SupportStore, Depends(get_store)],
    token: Annotated[str | None, Header(alias="X-Demo-Session", max_length=64)] = None,
):
    buyer = store.buyer_for(token) if token else None
    if buyer is None:
        raise HTTPException(401, "请重新开启体验会话。")
    response.headers["Cache-Control"] = "no-store"
    return DemoSession(buyer, token, store)


def describe_session(session):
    return {"buyer": session.buyer, "demo_date": DEMO_DATE.isoformat(), "products": PRODUCTS, "channels": CHANNELS,
            "orders": [visible_order(session.buyer, key) for key, order in ORDERS.items() if order["buyer"] == session.buyer],
            **session.store.conversation(session.token)}


@router.post("/sessions", status_code=201)
def start_session(request: StartSession, response: Response, store: Annotated[SupportStore, Depends(get_store)]):
    response.headers["Cache-Control"] = "no-store"
    token = store.create_session(request.buyer)
    session = DemoSession(request.buyer, token, store)
    return {"token": token, **describe_session(session)}


@router.get("/session")
def read_session(session: Annotated[DemoSession, Depends(get_session)]):
    return describe_session(session)


@router.post("/messages")
def send_message(request: Ask, session: Annotated[DemoSession, Depends(get_session)]):
    return session.store.ask(session.token, session.buyer, request.message, request.product, request.channel)


@router.post("/tickets", status_code=201)
def submit_ticket(request: SubmitTicket, session: Annotated[DemoSession, Depends(get_session)]):
    if request.order_id and visible_order(session.buyer, request.order_id) is None:
        raise HTTPException(404, "当前体验身份下查不到该订单。")
    try:
        return session.store.submit_ticket(session.token, str(request.request_id), request.order_id, request.summary,
                                          request.message_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/after-sales", status_code=201)
def apply_after_sale(request: AfterSale, session: Annotated[DemoSession, Depends(get_session)]):
    if visible_order(session.buyer, request.order_id) is None:
        raise HTTPException(404, "当前体验身份下查不到该订单。")
    return session.store.apply_after_sale(session.token, request.order_id, request.summary)


@dataclass(frozen=True)
class StaffSession:
    id: str
    store: SupportStore


@router.post("/staff/sessions", status_code=201)
def start_staff(response: Response, store: Annotated[SupportStore, Depends(get_store)]):
    response.headers["Cache-Control"] = "no-store"
    return {"token": store.start_staff()}


def get_staff(
    response: Response,
    store: Annotated[SupportStore, Depends(get_store)],
    token: Annotated[str | None, Header(alias="X-Demo-Staff", max_length=64)] = None,
):
    staff_id = store.staff_id(token) if token else None
    if staff_id is None:
        raise HTTPException(401, "请重新进入模拟客服工作台。")
    response.headers["Cache-Control"] = "no-store"
    return StaffSession(staff_id, store)


Staff = Annotated[StaffSession, Depends(get_staff)]


@router.get("/staff/tickets")
def staff_queue(staff: Staff, status: Literal["pending", "in_progress", "resolved"] | None = None,
                search: Annotated[str, Query(max_length=100)] = "",
                with_notes: bool = False, after_sales_only: bool = False):
    return staff.store.queue(staff.id, status=status, search=search, with_notes=with_notes,
                             after_sales_only=after_sales_only)


@router.get("/staff/tickets/{ticket_id}")
def staff_ticket(ticket_id: UUID, staff: Staff):
    try:
        return staff.store.ticket_detail(ticket_id.hex, staff.id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/staff/tickets/{ticket_id}/actions")
def handle_ticket(ticket_id: UUID, request: StaffAction, staff: Staff):
    needs_text = request.action in ("reply", "resolve")
    if needs_text and not request.text:
        raise HTTPException(422, "回复和结单需要填写内容。")
    if not needs_text and request.text is not None:
        raise HTTPException(422, "受理或退回工单无需填写处理说明。")
    if request.handoff_note is not None and request.action != "release":
        raise HTTPException(422, "仅退回工单时可以提交内部交接备注。")
    try:
        staff.store.act_on_ticket(ticket_id.hex, staff.id, request.action, request.text,
                                  handoff_note=request.handoff_note)
        if request.action == "release":
            return {"id": ticket_id.hex, "released": True}
        return staff.store.ticket_detail(ticket_id.hex, staff.id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules")
def rule_catalog(staff: Staff, as_of: date = DEMO_DATE):
    return staff.store.rule_catalog(as_of=as_of)


@router.get("/staff/rules/versions/{version_id}/report")
def export_published_rule_report(version_id: Annotated[str, ApiPath(min_length=1, max_length=64)], staff: Staff):
    result = staff.store.get_rule_review(version_id)
    if result is None:
        raise HTTPException(404, "该规则版本没有归档的试跑报告。")
    return markdown_download(render_boundary_report(result), f"customer-rule-{version_id}.md")


@router.get("/staff/rules/versions/{version_id}/batch-report")
def export_published_batch_report(version_id: Annotated[str, ApiPath(min_length=1, max_length=64)], staff: Staff):
    batch = staff.store.get_published_rule_batch(version_id)
    if batch is None:
        raise HTTPException(404, "该规则版本没有绑定批量复测报告。")
    run_id, report = batch
    return markdown_download(render_scenario_batch_report(report), f"customer-scenarios-run-{run_id}.md")


@router.get("/staff/rules/versions/{version_id}/batch-scenarios")
def published_batch_scenarios(version_id: Annotated[str, ApiPath(min_length=1, max_length=64)], staff: Staff):
    batch = staff.store.get_published_rule_batch(version_id)
    if batch is None:
        raise HTTPException(404, "该规则版本没有绑定批量复测。")
    run_id, report = batch
    return {"version_id": version_id, "run_id": run_id, "scenarios": published_batch_scenario_inputs(report)}


@router.get("/staff/rules/versions/{version_id}/compare")
def compare_rule_versions(version_id: Annotated[str, ApiPath(min_length=1, max_length=64)],
                          with_id: Annotated[str, Query(min_length=1, max_length=64)], staff: Staff):
    try:
        return staff.store.compare_rule_versions(version_id, with_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules/versions/{version_id}/draft-template")
def get_version_draft_template(version_id: Annotated[str, ApiPath(min_length=1, max_length=64)], staff: Staff):
    try:
        return staff.store.rule_draft_template(version_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts", status_code=201)
def save_draft(request: CreateRuleDraft, staff: Staff):
    creation_key = (staff.id, request.request_id.hex) if request.request_id else None
    return write_draft(request, staff, creation_key=creation_key)


@router.patch("/staff/rules/drafts/{draft_id}")
def edit_draft(draft_id: UUID, request: EditRuleDraft, staff: Staff):
    return write_draft(request, staff, draft_id.hex, request.draft_sha256)


def write_draft(request, staff, draft_id=None, reviewed_hash=None, *, creation_key=None):
    store = staff.store
    try:
        draft_id = store.save_rule_draft(request.base_rule_id, request.starts_at.isoformat(),
                                         request.ends_at.isoformat() if request.ends_at else None, request.body,
                                         draft_id, staff_id=staff.id, reviewed_hash=reviewed_hash, source_rule_id=request.source_rule_id,
                                         creation_key=creation_key)
        return store.preview_rule(draft_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}")
def preview_draft(draft_id: UUID, staff: Staff):
    try:
        return staff.store.preview_rule(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/history")
def draft_history(draft_id: UUID, staff: Staff, limit: Annotated[int, Query(ge=1, le=50)] = 20,
                  before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None):
    try:
        return staff.store.draft_history(draft_id.hex, limit=limit, before=before)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/history/{entry_id}/compare")
def compare_draft_history(draft_id: UUID, entry_id: DraftHistoryEntryId, staff: Staff):
    try:
        return staff.store.compare_draft_history(draft_id.hex, entry_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/history/{entry_id}")
def draft_history_entry(draft_id: UUID, entry_id: DraftHistoryEntryId, staff: Staff):
    try:
        return staff.store.draft_history_entry(draft_id.hex, entry_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/history/{entry_id}/reuse-body")
def reuse_draft_body(draft_id: UUID, entry_id: DraftHistoryEntryId, request: ReuseDraftBody, staff: Staff):
    try:
        staff.store.reuse_draft_history_body(draft_id.hex, entry_id, request.draft_sha256, staff_id=staff.id)
        return staff.store.preview_rule(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/rebase")
def rebase_draft(draft_id: UUID, request: RebaseRuleDraft, staff: Staff):
    try:
        staff.store.rebase_rule_draft(draft_id.hex, request.draft_sha256, request.target_rule_id, staff_id=staff.id)
        return staff.store.preview_rule(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.patch("/staff/rules/drafts/{draft_id}/archive")
def archive_draft(draft_id: UUID, request: ArchiveRuleDraft, staff: Staff):
    try:
        staff.store.set_rule_draft_archived(draft_id.hex, request.draft_sha256, request.archived, staff_id=staff.id)
        return staff.store.preview_rule(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/publish")
def publish_draft(draft_id: UUID, request: PublishRule, staff: Staff):
    try:
        build_review = (partial(review_draft_boundaries, expected_sha256=request.review_sha256)
                        if request.review_sha256 else None)
        staff.store.publish_rule(draft_id.hex, request.draft_sha256, staff_id=staff.id,
                                 note=request.note, build_review=build_review, batch_run_id=request.batch_run_id)
        return staff.store.preview_rule(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def draft_quality_snapshot(draft_id, staff):
    try:
        return staff.store.draft_quality_catalogs(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/quality")
def preview_draft_quality(draft_id: UUID, staff: Staff, as_of: date = DEMO_DATE):
    current, proposed, draft_hash, _ = draft_quality_snapshot(draft_id, staff)
    return {**compare_draft_quality(current, proposed, as_of=as_of), "draft_sha256": draft_hash}


@router.get("/staff/rules/drafts/{draft_id}/quality/boundaries")
def preview_draft_boundaries(draft_id: UUID, staff: Staff):
    return review_draft_boundaries(*draft_quality_snapshot(draft_id, staff))


@router.post("/staff/rules/drafts/{draft_id}/quality/replay")
def replay_draft(draft_id: UUID, request: DraftConversation, staff: Staff):
    return run_draft_replay(request, draft_quality_snapshot(draft_id, staff))


def run_draft_replay(request, snapshot):
    current, proposed, draft_hash, _ = snapshot
    if draft_hash != request.draft_sha256:
        raise HTTPException(409, "草稿已更新，请重新打开后试跑。")
    result = replay_draft_conversation(
        current, proposed, request.questions, buyer=request.buyer, product=request.product,
        channel=request.channel, as_of=request.as_of,
    )
    return {**result, "draft_sha256": draft_hash}


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios")
def draft_scenarios(draft_id: UUID, staff: Staff):
    try:
        return staff.store.draft_scenarios(draft_id.hex)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios", status_code=201)
def save_draft_scenario(draft_id: UUID, request: SaveDraftScenario, staff: Staff):
    settings = request.model_dump(mode="json", exclude={"draft_sha256", "name"})
    try:
        return staff.store.save_draft_scenario(draft_id.hex, request.draft_sha256, request.name, settings)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/import/{version_id}/preview")
def preview_published_scenario_import(draft_id: UUID, version_id: Annotated[str, ApiPath(min_length=1, max_length=64)],
                                      request: ImportPublishedScenarios, staff: Staff):
    try:
        return staff.store.preview_published_scenario_import(
            draft_id.hex, request.draft_sha256, version_id, [item.hex for item in request.scenario_ids], request.date_mode,
            request.scenario_overrides(),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/import/{version_id}")
def import_published_scenarios(draft_id: UUID, version_id: Annotated[str, ApiPath(min_length=1, max_length=64)],
                               request: ConfirmScenarioImport, staff: Staff):
    try:
        return staff.store.import_published_scenarios(
            draft_id.hex, request.draft_sha256, version_id, [item.hex for item in request.scenario_ids], request.date_mode,
            request.scenario_overrides(), {key.hex: stamp for key, stamp in request.restore_archives.items()},
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/restore")
def restore_draft_scenario_selection(draft_id: UUID, request: RestoreDraftScenarios, staff: Staff):
    try:
        return staff.store.restore_draft_scenarios(
            draft_id.hex, request.draft_sha256, [key.hex for key in request.scenario_ids],
            {key.hex: stamp for key, stamp in request.restore_archives.items()},
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def scenario_replay_snapshot(draft_id, scenario_ids, staff):
    try:
        return staff.store.draft_scenarios_replay(draft_id.hex, [scenario_id.hex for scenario_id in scenario_ids])
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def run_saved_replay(scenario, snapshot, draft_sha256):
    replay = DraftConversation.model_validate({**scenario, "draft_sha256": draft_sha256})
    metadata = {key: scenario[key] for key in ("id", "name", "saved_draft_sha256", "imported_from") if key in scenario}
    return {**run_draft_replay(replay, snapshot), "scenario": metadata}


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/{scenario_id}/replay")
def replay_draft_scenario(draft_id: UUID, scenario_id: UUID, request: ReplayDraftScenario, staff: Staff):
    (scenario,), snapshot = scenario_replay_snapshot(draft_id, [scenario_id], staff)
    return run_saved_replay(scenario, snapshot, request.draft_sha256)


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/batch")
def replay_draft_scenarios(draft_id: UUID, request: ReplayDraftScenarios, staff: Staff):
    scenarios, snapshot = scenario_replay_snapshot(draft_id, request.scenario_ids, staff)
    results = [run_saved_replay(scenario, snapshot, request.draft_sha256) for scenario in scenarios]
    report = {"draft_sha256": snapshot[2], "results": results,
              "changed_scenarios": sum(result["changed_turns"] > 0 for result in results),
              "changed_turns": sum(result["changed_turns"] for result in results),
              "new_handoffs": sum(result["new_handoffs"] for result in results)}
    return {**report, "batch_sha256": scenario_batch_hash(snapshot[0], snapshot[1], report)}


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/report")
def export_draft_scenario_batch(draft_id: UUID, request: ReviewedDraftScenarioBatch, staff: Staff):
    report = replay_draft_scenarios(draft_id, request, staff)
    if report["batch_sha256"] != request.batch_sha256:
        raise HTTPException(409, "规则或批量结果已更新，请重新复测后下载。")
    return markdown_download(render_scenario_batch_report(report), f"customer-scenarios-{draft_id.hex}.md")


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/save", status_code=201)
def save_draft_scenario_batch(draft_id: UUID, request: ReviewedDraftScenarioBatch, staff: Staff):
    report = replay_draft_scenarios(draft_id, request, staff)
    if report["batch_sha256"] != request.batch_sha256:
        raise HTTPException(409, "规则或批量结果已更新，请重新复测后保存。")
    return staff.store.save_draft_batch_run(draft_id.hex, report)


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs")
def draft_scenario_batch_runs(
    draft_id: UUID, staff: Staff, limit: Annotated[int, Query(ge=1, le=50)] = 20,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    matching_run_id: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
):
    try:
        return staff.store.draft_batch_runs(
            draft_id.hex, limit=limit, before=before, matching_run_id=matching_run_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs/{run_id}")
def draft_scenario_batch_run(draft_id: UUID, run_id: BatchRunId, staff: Staff):
    try:
        return staff.store.draft_batch_run(draft_id.hex, run_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs/{run_id}/report")
def export_saved_scenario_batch(draft_id: UUID, run_id: BatchRunId, staff: Staff):
    run = draft_scenario_batch_run(draft_id, run_id, staff)
    return markdown_download(render_scenario_batch_report(run["report"]), f"customer-scenarios-run-{run_id}.md")


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs/{run_id}/compare")
def compare_draft_scenario_batches(draft_id: UUID, run_id: BatchRunId, staff: Staff,
                                   with_run_id: Annotated[int, Query(ge=1, le=2**63 - 1)]):
    first = draft_scenario_batch_run(draft_id, run_id, staff)
    second = draft_scenario_batch_run(draft_id, with_run_id, staff)
    try:
        return compare_saved_scenario_batches(first, second)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs/{run_id}/compare/report")
def export_batch_comparison(draft_id: UUID, run_id: BatchRunId, staff: Staff,
                            with_run_id: Annotated[int, Query(ge=1, le=2**63 - 1)]):
    report = compare_draft_scenario_batches(draft_id, run_id, staff, with_run_id)
    filename = f"customer-comparison-{report['before_run_id']}-{report['after_run_id']}.md"
    return markdown_download(render_batch_comparison(report), filename)


@router.post("/staff/rules/drafts/{draft_id}/quality/scenarios/batch/runs/{run_id}/compare/report")
def export_selected_comparison(draft_id: UUID, run_id: BatchRunId, staff: Staff, request: ComparisonSelection,
                               with_run_id: Annotated[int, Query(ge=1, le=2**63 - 1)]):
    report = compare_draft_scenario_batches(draft_id, run_id, staff, with_run_id)
    try:
        selected = select_comparison_turns(report, [(item.scenario_id.hex, item.turn) for item in request.turns])
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    filename = f"customer-comparison-{report['before_run_id']}-{report['after_run_id']}-filtered.md"
    return markdown_download(render_batch_comparison(selected), filename)


@router.patch("/staff/rules/drafts/{draft_id}/quality/scenarios/{scenario_id}/archive")
def archive_draft_scenario(draft_id: UUID, scenario_id: UUID, request: ArchiveDraftScenario, staff: Staff):
    try:
        return staff.store.set_draft_scenario_archived(draft_id.hex, scenario_id.hex, request.archived)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/staff/rules/drafts/{draft_id}/quality/boundaries/report")
def export_draft_boundary_report(draft_id: UUID, staff: Staff, review_sha256: DraftHash):
    result = review_draft_boundaries(*draft_quality_snapshot(draft_id, staff))
    if result["review_sha256"] != review_sha256:
        raise HTTPException(409, "规则或试跑结果已更新，请重新试跑全部关键日期。")
    return markdown_download(render_boundary_report(result), f"customer-draft-{draft_id.hex}.md")


@router.get("/staff/quality")
def quality_history(staff: Staff):
    return staff.store.quality_history()


@router.post("/staff/quality", status_code=201)
def run_regression(staff: Staff):
    return staff.store.record_quality(run_quality(staff.store.rules()))


@router.get("/staff/quality/{run_id}/report")
def export_regression_report(run_id: Annotated[int, ApiPath(ge=1, le=2**63 - 1)], staff: Staff):
    report = staff.store.get_quality_run(run_id)
    if report is None:
        raise HTTPException(404, "找不到该次评估。")
    return markdown_download(render_quality_report(report), f"customer-quality-{run_id}.md")


def markdown_download(content, filename):
    return Response(content, media_type="text/markdown", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{filename}"',
    })
