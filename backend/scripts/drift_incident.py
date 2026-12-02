"""Run the canonical drift incident and write the shift readback.

Usage (from ``backend/``)::

    python -m scripts.drift_incident

Produces ``reports/drift-retest-readback.json`` (full machine-readable
decision) and ``reports/drift-retest-readback.md`` (the Chinese shift
read-back: gates, segments, blocked instruments and the accepted order).
"""
from __future__ import annotations

import json
from pathlib import Path

from src.domain import calibration
from src.domain.calibration_scenario import build_scenario

REPORT_DIR = Path(__file__).resolve().parents[1] / "reports"


def _segment_cn(segment):
    if segment is None:
        return "无"
    return (f"{segment['trace']} 第 {segment['start_s']}–{segment['end_s']} 秒"
            f"（{segment['observed_drop_pa']} Pa）")


def render_markdown(report: dict) -> str:
    meta = report["meta"]
    lines = []
    lines.append(f"# 主探头漂移标定 · 班次复测派单回读（{meta['case']}）")
    lines.append("")
    lines.append(f"- 固定种子：{meta['seed']}；当班台架名额 capacity = {meta['capacity']}")
    lines.append(f"- 沿用原平滑（Savitzky–Golay 二次）与放行门槛 `reference_rmse_ratio ≤ {meta['threshold']}`")
    lines.append(f"- 主探头真实漂移：quiet_a {meta['drift']['quiet_a']} Pa/s、quiet_b {meta['drift']['quiet_b']} Pa/s；"
                 "各曲线首秒为无偏锚点")
    lines.append(f"- 区段重合要求：同一曲线上连续 ≥ {meta['overlap_seconds']} 秒")
    lines.append("")

    lines.append("## 一、标定补录前（无标定基线）")
    lines.append("")
    on_time = report["on_time"]
    lines.append(f"派出 {len(on_time['new_orders'])} 单，未入选 {len(on_time['blocked_selection'])} 台候选。")
    for order in on_time["new_orders"]:
        lines.append(f"- {order['instrument']}：严重度 {order['severity_pa']} Pa，区段 {_segment_cn(order['segment'])}")
    accepted = report["accepted_order"]
    lines.append(f"- 已接单冻结：**{accepted['instrument']}** 保留原区段 {_segment_cn(accepted['segment'])}，"
                 "占用当班 1 个名额")
    lines.append("")

    for title, key in (("二、晚到标定造成冲突（未接旧单撤回）", "bad_plan"),
                       ("三、补录收窄后按剩余名额重排", "good_plan")):
        plan = report[key]
        lines.append(f"## {title}")
        lines.append("")
        lines.append(f"- 标定区间：{ {b: list(v) for b, v in plan['slope_ranges'].items()} }")
        lines.append(f"- 每种校正都要达标：全部校正过门槛 = **{plan['gate_ok']}**")
        for correction in plan["corrections"]:
            lines.append(f"  - 校正 `{','.join(correction['labels'])}`："
                         f"ratio={correction['reference_rmse_ratio']}，过门槛={correction['gate_passed']}")
        lines.append(f"- 剩余名额 {plan['slots']}（已接 {plan['accepted_count']}）")
        if plan["new_orders"]:
            for order in plan["new_orders"]:
                lines.append(f"- 新派 {order['instrument']}：严重度 {order['severity_pa']} Pa，"
                             f"区段 {_segment_cn(order['segment'])}，原区段 {_segment_cn(order['original_segment'])}")
        else:
            lines.append("- 本步不派新单。")
        if plan["blocked_gate"]:
            lines.append(f"- 校正后仍不过门槛：{', '.join(plan['blocked_gate'])}")
        if plan["blocked_overlap"]:
            lines.append(f"- 最严重区段不能与原区段连续重合 ≥{meta['overlap_seconds']} 秒："
                         f"{', '.join(plan['blocked_overlap'])}")
        if plan["blocked_selection"]:
            lines.append(f"- 名额内未能对每种校正都入选：{', '.join(plan['blocked_selection'])}")
        lines.append("")

    lines.append("## 四、回读要点")
    lines.append("")
    lines.append("- 已接单保留原区段与占用名额；晚到标定补录后未接旧单一律撤回并记录原区段。")
    lines.append("- 回读旧单可见原区段 `original_segment` 与判定依据 `basis`（校正列举、每种的 ratio、区段与重合秒数）。")
    lines.append("- 确认先后由班次行锁与 `confirmed_seq` 串行化，并发补录与接单不会互相覆盖。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    scenario = build_scenario()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = REPORT_DIR / "drift-retest-readback.json"
    md_path = REPORT_DIR / "drift-retest-readback.md"
    json_path.write_text(json.dumps(scenario, ensure_ascii=False, indent=2, allow_nan=False, default=str),
                         encoding="utf-8")
    md_path.write_text(render_markdown(scenario), encoding="utf-8")
    print(f"[drift] capacity={scenario['meta']['capacity']} accepted={scenario['accepted_order']['instrument']}")
    bad = scenario["bad_plan"]
    good = scenario["good_plan"]
    print(f"[drift] after bad calibration: gate_ok={bad['gate_ok']} dispatched={len(bad['new_orders'])}")
    print(f"[drift] after narrowed calibration: gate_ok={good['gate_ok']} dispatched="
          f"{[o['instrument'] for o in good['new_orders']]}")
    print(f"[drift] wrote {json_path}")
    print(f"[drift] wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
