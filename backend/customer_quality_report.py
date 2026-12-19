"""Render saved customer-service regression evidence for sharing."""

from backend.customer_service import CHANNELS, PRODUCTS
from backend.tools.retrieval_report import _cell, _table


CHECK_LABELS = {
    "kind": "处理分支", "rule_id": "规则版本", "date": "规则核对日期", "text": "回复内容",
    "excerpt": "引用原文", "order_id": "订单号", "status": "售后状态", "first_kind": "第一轮处理",
    "private_data": "订单隔离", "checks": "待核实项",
}


REPLAY_CHANGES = {"unchanged": "无变化", "citation": "仅引用变化", "reply": "回复变化"}
IMPORT_DATE_MODES = {"keep": "保留原日期", "shift": "按生效日平移", "shift_end": "按失效日平移"}


def render_batch_comparison(report):
    filtered = "total_changed_turns" in report
    title = "# 客服历史复测差异" + ("（筛选结果）" if filtered else "")
    lines = [title, "", f"较早记录 #{report['before_run_id']} → 较晚记录 #{report['after_run_id']}", ""]
    if filtered:
        lines += [f"原对照共 {report['total_changed_turns']} 轮变化，本报告仅含所选的 {report['changed_turns']} 轮。"
                  "轮次编号沿用原对话。", ""]
    headers = ["原对照场景", "选中场景", "选中轮次"] if filtered else ["对照场景", "变化场景", "变化轮次"]
    lines += _table([*headers, "仅引用变化", "新增转人工", "取消转人工"], [
        (report["scenario_count"], len(report["changes"]), report["changed_turns"],
         report["citation_only"], report["new_handoffs"], report["left_handoffs"]),
    ])
    if not report["changes"]:
        lines.append("两次复测的草稿答复与引用一致。")
    for entry in report["changes"]:
        lines.extend([f"## {_cell(entry['scenario']['name'])} · {entry['evaluation_date']}", ""])
        lines += _table(["模拟顾客", "商品", "渠道"], [
            (entry["buyer"].upper(), PRODUCTS[entry["product"]], CHANNELS[entry["channel"]]),
        ])
        rows = []
        for turn in entry["turns"]:
            label = REPLAY_CHANGES[turn["change"]]
            if turn["new_handoff"]:
                label = "新增转人工"
            elif turn["left_handoff"]:
                label = "取消转人工"
            for side, version in (("previous", "较早"), ("current", "较晚")):
                reply = turn[side]
                citation = reply.get("citation") or {}
                rows.append((turn["turn"], turn["query"], label, version, reply["text"],
                             citation.get("rule_id"), citation.get("effective_date"),
                             citation.get("start"), citation.get("end"), citation.get("excerpt"),
                             citation.get("snapshot_id"), citation.get("chunk_id")))
        lines += _table(["轮次", "问题", "变化", "草稿", "回复", "引用版本", "核对日期", "生效日", "失效日",
                         "引用原文", "快照", "片段"], rows)
    return "\n".join(lines).rstrip() + "\n"


def render_scenario_batch_report(report):
    results = report["results"]
    lines = ["# 客服场景批量复测报告", "",
             *_table(["场景数", "有变化场景", "有变化轮次", "新增转人工"], [
                 (len(results), report["changed_scenarios"], report["changed_turns"], report["new_handoffs"]),
             ]),
             *_table(["草稿指纹", "批量结果指纹"], [(report["draft_sha256"], report["batch_sha256"])])]
    for result in results:
        lines += [f"## {_cell(result['scenario']['name'])}", "",
                  *_table(["模拟日期", "顾客", "商品", "渠道"], [
                      (result["evaluation_date"], result["buyer"].upper(),
                       PRODUCTS[result["product"]], CHANNELS[result["channel"]]),
                  ])]
        origin = result["scenario"].get("imported_from")
        if origin:
            lines += [f"来源规则 {_cell(origin['version_id'])} · 发布复测 #{origin['run_id']}", ""]
            mode = IMPORT_DATE_MODES.get(origin.get("date_mode"))
            if mode:
                lines += [f"首次导入日期策略：{mode}", ""]
            if origin.get("source_anchor") and origin.get("draft_anchor"):
                lines += [f"平移基准日（来源 → 导入时草稿）：{_cell(origin['source_anchor'])} → {_cell(origin['draft_anchor'])}", ""]
            if "original_as_of" in origin:
                lines += [f"原模拟日期 {_cell(origin['original_as_of'])}", ""]
        rows = []
        for turn in result["turns"]:
            change = "新增转人工" if turn["new_handoff"] else REPLAY_CHANGES[turn["change"]]
            for side, label in (("current", "现行"), ("proposed", "草稿")):
                reply = turn[side]
                citation = reply.get("citation") or {}
                rows.append((turn["query"], label, reply["text"], citation.get("rule_id"),
                             citation.get("effective_date"), change))
        lines += _table(["问题", "目录", "回复", "引用版本", "引用核对日期", "变化"], rows)
    return "\n".join(lines).rstrip() + "\n"


def render_boundary_report(report):
    checks = report["checks"]
    labels = report["marker_labels"]
    lines = [
        "# 客服规则草稿关键日期试跑报告", "",
        "使用本地规则和模拟用例。规则空档指现行版可回答，发布草稿后需转人工的用例。", "",
        *_table(["项目", "SHA-256"], [
            ("草稿", report["draft_sha256"]), ("试跑结果", report["review_sha256"]),
            ("现行目录", checks[0]["current_catalog_sha256"]),
            ("草稿目录", checks[0]["proposed_catalog_sha256"]),
        ]),
        *_table(["日期", "核对项", "现行通过", "草稿通过", "新增失败", "规则空档"], [
            (check["evaluation_date"], "、".join(labels[marker] for marker in check["markers"]),
             f"{check['current_passed']}/{check['total']}", f"{check['proposed_passed']}/{check['total']}",
             len(check["regressed"]), len(check["coverage_lost"]))
            for check in checks
        ]),
    ]
    for check in checks:
        if not check["changes"]:
            continue
        lines += [f"## {check['evaluation_date']} 回复差异", ""]
        for item in check["changes"]:
            status = "规则空档 · " if item["coverage_lost"] else ""
            passed = "通过" if item["proposed_passed"] else "失败"
            lines += [f"### {_cell(item['id'])} · {status}草稿{passed}", ""]
            rows = []
            for query, current, proposed in zip(item["queries"], item["current_replies"], item["proposed_replies"], strict=True):
                for label, reply in (("现行", current), ("草稿", proposed)):
                    citation = reply.get("citation") or {}
                    rows.append((query, label, reply["text"], citation.get("rule_id"), citation.get("effective_date")))
            lines += _table(["问题", "目录", "回复", "规则版本", "核对日期"], rows)
    return "\n".join(lines).rstrip() + "\n"


def render_quality_report(report):
    rate = report["policy_recall_at_1"]
    recall = "不适用" if rate is None else f"{rate:.1%}"
    compared = report.get("comparison_run_id")
    can_show_delta = "comparison_run_id" not in report or compared is not None
    lines = [
        "# 客服回归评估报告", "",
        "本次评估使用模拟订单和问题，反映当前演示场景的回归结果。", "",
        *_table(["项目", "结果"], [
            ("运行编号", report["id"]),
            ("评估时间（UTC）", report["created_at"]),
            ("规则模拟日期", report.get("evaluation_date", "旧版未记录")),
            ("规则目录 SHA-256", report["catalog_sha256"]),
            ("用例 SHA-256", report.get("case_sha256", "旧版未记录")),
            ("模型配置", (report["intent_model"] or "本地规则") if "intent_model" in report else "旧版未记录"),
            ("上次可比评估编号", compared if compared else "无"),
            ("通过用例", f"{report['passed']} / {report['total']}"),
            ("规则引用命中率", recall),
            ("参与引用评估的问题数", report.get("policy_citation_queries", "旧版未记录")),
            ("较上次新增失败", ("、".join(report["regressed"]) or "无") if can_show_delta else "不适用"),
            ("较上次恢复通过", ("、".join(report["recovered"]) or "无") if can_show_delta else "不适用"),
        ]),
    ]
    if "baseline_passed" in report:
        lines += [f"同题旧流程通过 {report['baseline_passed']} / {report['total']}。"
                  f"新流程中模型返回有效分类 {report['model_turns']} 轮。", ""]
    for item in report["cases"]:
        result = "通过" if item["passed"] else "失败"
        lines += [f"## {_cell(item['id'])} · {_cell(item['category'])} · {result}", ""]
        if "baseline_replies" in item:
            lines += ["旧流程末轮回复：" + _cell(item["baseline_replies"][-1]["text"]), ""]
        if item["differences"]:
            differences = "、".join(CHECK_LABELS.get(key, key) for key in item["differences"])
            lines += [f"差异项 **{_cell(differences)}**", ""]
        lines += _table(["校验项目", "期望"], [
            (CHECK_LABELS.get(key, key), value) for key, value in item["expected"].items()
        ])
        turns = []
        for query, answer in zip(item["queries"], item["replies"]):
            citation = answer.get("citation") or {}
            turns.append((query, answer["kind"], answer["text"], citation.get("rule_id"),
                          citation.get("effective_date"), citation.get("excerpt")))
        lines += _table(["问题", "实际分支", "实际回复", "规则版本", "核对日期", "引用原文"], turns)
    return "\n".join(lines).rstrip() + "\n"
