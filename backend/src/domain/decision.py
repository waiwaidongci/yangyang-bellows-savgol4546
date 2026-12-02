"""Handoff criterion for 手风琴维修风箱保压复测."""


RULE = {"metric": 'reference_rmse_ratio', "operator": '<=', "threshold": 0.85,
        "success_action": 'release_bellows_rechecks', "fallback_action": 'remeasure_bellows_reference_trace'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
