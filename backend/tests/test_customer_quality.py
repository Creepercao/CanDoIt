from datetime import date

import pytest

from backend import customer_quality
from backend.customer_service import RULES


def test_select_comparison_turns_recounts_only_matching_scenario_turn_pairs():
    def turn(index, change="reply", new=False, left=False):
        return {"turn": index, "change": change, "new_handoff": new, "left_handoff": left}

    report = {"scenario_count": 3, "changed_turns": 4, "new_handoffs": 2, "changes": [
        {"scenario": {"id": "a"}, "turns": [turn(1, new=True), turn(3, "citation")]},
        {"scenario": {"id": "b"}, "turns": [turn(1, left=True), turn(2, new=True)]},
    ]}
    selected = customer_quality.select_comparison_turns(report, [("b", 1), ("a", 3)])
    assert [(item["scenario"]["id"], [t["turn"] for t in item["turns"]])
            for item in selected["changes"]] == [("a", [3]), ("b", [1])]
    assert selected["changed_turns"] == 2 and selected["total_changed_turns"] == 4
    assert selected["new_handoffs"] == 0 and selected["left_handoffs"] == selected["citation_only"] == 1
    assert report["new_handoffs"] == 2 and len(report["changes"][0]["turns"]) == 2
    for invalid in ([], [("a", 1), ("a", 1)], [("b", 1), ("a", 2)], [("unknown", 3)]):
        with pytest.raises(ValueError):
            customer_quality.select_comparison_turns(report, invalid)


def test_draft_conversation_distinguishes_citation_changes_and_handoffs():
    base = next(rule for rule in RULES if rule[0] == "gift-nov-current")
    questions = ["当前活动有什么赠品？", "DEMO-1001 下单时有什么赠品？"]
    renamed = tuple(("candidate-gift", *rule[1:]) if rule == base else rule for rule in RULES)
    options = {"buyer": "a", "product": "cream", "channel": "web"}
    report = customer_quality.replay_draft_conversation(RULES, renamed, questions, **options)
    first, historical = report["turns"]
    assert report["changed_turns"] == 1 and report["new_handoffs"] == 0
    assert first["change"] == "citation" and first["proposed"]["citation"]["rule_id"] == "candidate-gift"
    assert first["proposed"]["text"] == first["current"]["text"]
    assert historical["change"] == "unchanged"
    assert historical["proposed"]["citation"]["effective_date"] == "2026-11-02"

    no_current_gift = tuple(rule for rule in RULES if rule != base)
    report = customer_quality.replay_draft_conversation(RULES, no_current_gift, questions, **options)
    assert report["new_handoffs"] == 1
    assert report["turns"][0]["new_handoff"] and report["turns"][0]["change"] == "reply"
    assert report["turns"][1]["change"] == "unchanged"


def test_draft_conversation_replay_carries_context_and_uses_only_local_rules(monkeypatch):
    def local_only(query, *, model_name):
        assert model_name == ""
        return "unknown", "rules"

    monkeypatch.setattr(customer_quality, "classify", local_only)
    result = customer_quality.replay_draft_conversation(
        RULES, RULES, ["什么时候发货？", "DEMO-2001", "DEMO-1002"],
        buyer="a", product="cleanser", channel="web",
    )
    for side in ("current", "proposed"):
        first, foreign, own = [turn[side] for turn in result["turns"]]
        assert first["kind"] == "clarify"
        assert foreign["kind"] == "unavailable" and "order" not in foreign
        assert own["kind"] == "order" and own["order"]["id"] == "DEMO-1002"
    alone = customer_quality.replay_draft_conversation(
        RULES, RULES, ["那能退吗？"], buyer="a", product="cream", channel="live",
    )
    assert alone["turns"][0]["proposed"]["citation"]["rule_id"] == "returns-live"


def test_draft_boundary_dates_group_adjacent_checkpoints_and_handle_open_end():
    assert customer_quality.draft_boundary_dates("2026-12-01", "2026-11-24", "2026-11-24", "2026-11-25") == [
        (date(2026, 11, 23), ["before_start"]),
        (date(2026, 11, 24), ["starts", "base_cutoff", "last_active"]),
        (date(2026, 11, 25), ["expires"]),
        (date(2026, 12, 1), ["base_expires"]),
    ]
    assert customer_quality.draft_boundary_dates(None, "2026-12-01", "2026-12-01", None) == [
        (date(2026, 11, 30), ["before_start"]),
        (date(2026, 12, 1), ["starts", "base_cutoff"]),
    ]


@pytest.mark.parametrize(("case_id", "query_prefix", "change", "difference"), [
    ("historical", "DEMO-1001 下单时", "amount", "text"),
    ("current-web", "当前活动", "promise", "text"),
    ("current-live", "直播间赠品", "excerpt", "excerpt"),
])
def test_policy_case_detects_wrong_body_or_evidence_with_correct_rule_id(
    monkeypatch, case_id, query_prefix, change, difference,
):
    original = customer_quality.conversation_turn

    def corrupt_reply(buyer, message, *args, **kwargs):
        reply, state = original(buyer, message, *args, **kwargs)
        if message.startswith(query_prefix):
            if change == "amount":
                reply["text"] = reply["text"].replace("299 元", "1299 元")
            elif change == "promise":
                reply["text"] += "所有顾客都可以额外获赠一份。"
            else:
                reply["citation"]["excerpt"] = "其他活动的规则。"
        return reply, state

    monkeypatch.setattr(customer_quality, "conversation_turn", corrupt_reply)
    report = customer_quality.run_quality(RULES)
    case = next(item for item in report["cases"] if item["id"] == case_id)
    assert not case["passed"]
    assert case["differences"] == [difference]
    assert report["passed"] == report["total"] - 1
    assert report["policy_recall_at_1"] == 1


def test_citation_denominator_excludes_intentional_campaign_gap():
    active = customer_quality.run_quality(RULES)
    paused = tuple((*rule[:6], "2026-11-22", rule[7]) if rule[0] == "gift-nov-current" else rule for rule in RULES)
    report = customer_quality.run_quality(paused)
    case = next(item for item in report["cases"] if item["id"] == "current-web")
    assert case["passed"] and case["expected"]["kind"] == "handoff"
    assert report["policy_citation_queries"] == active["policy_citation_queries"] - 2
    assert report["catalog_sha256"] != active["catalog_sha256"]


def test_quality_uses_simulated_date_for_expectations_and_both_paths():
    report = customer_quality.run_quality(RULES, offline=True, as_of=date(2026, 12, 1))
    cases = {case["id"]: case for case in report["cases"]}
    assert report["evaluation_date"] == "2026-12-01"
    current = cases["current-web"]
    assert current["expected"]["kind"] == current["replies"][-1]["kind"] == current["baseline_replies"][-1]["kind"] == "handoff"
    assert cases["historical"]["replies"][-1]["citation"]["effective_date"] == "2026-11-02"
