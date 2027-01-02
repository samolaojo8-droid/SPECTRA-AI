"""Evaluate one development-selected filter without changing production.

Preselected candidate: ADX14 >= 25 and absolute price-to-EMA20 distance >= 1 ATR.
The candidate was selected from development data. The prior autopsy's holdout
subgroup summaries were already inspected, so this report explicitly labels
the holdout result exploratory rather than a pristine final validation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

FILTER_NAME = "ADX14_GE_25_AND_ABS_EMA20_DISTANCE_GE_1_ATR"


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    n = wins + losses
    rate = wins / n if n else None
    interval = None
    if n:
        z = 1.959963984540054
        d = 1 + z*z/n
        center = (rate + z*z/(2*n))/d
        margin = z*((rate*(1-rate)/n + z*z/(4*n*n))**0.5)/d
        interval = [round(100*(center-margin), 4), round(100*(center+margin), 4)]
    return {
        "signals": len(trades), "wins": wins, "losses": losses, "pushes": pushes,
        "decisive": n, "win_rate_percent": round(100*rate, 4) if rate is not None else None,
        "wilson_95_percent_descriptive": interval,
        "break_even_payout_percent": round(100*losses/wins, 4) if wins else None,
        "expected_roi_percent_by_payout": {
            str(p): round((rate*(1+p/100)-1)*100, 4) if rate is not None else None
            for p in (70, 80, 90, 95)
        },
    }


def evaluate(report: dict[str, Any]) -> dict[str, Any]:
    baseline = {"development": [], "unseen_holdout": []}
    filtered = {"development": [], "unseen_holdout": []}
    for asset in report["asset_results"]:
        split = int(asset["split_index"])
        for trade in asset["signals"]:
            # Keep the same cross-boundary embargo as the autopsy.
            if trade["signal_index"] + 1 < split:
                segment = "development"
            elif trade["signal_index"] >= split:
                segment = "unseen_holdout"
            else:
                continue
            baseline[segment].append(trade)
            adx = trade.get("adx14")
            distance = trade.get("price_distance_ema20_atr")
            if adx is not None and distance is not None and adx >= 25 and abs(distance) >= 1:
                filtered[segment].append(trade)

    result = {}
    for segment in baseline:
        result[segment] = {
            "baseline": summarize(baseline[segment]),
            "filtered": summarize(filtered[segment]),
            "signal_retention_percent": round(
                100*len(filtered[segment])/len(baseline[segment]), 3
            ) if baseline[segment] else None,
        }
    return {
        "diagnostic": "single_development_selected_filter_evaluation",
        "filter": FILTER_NAME,
        "selection_basis": "Development data only; selected from a limited predeclared descriptive feature screen.",
        "holdout_status": "EXPLORATORY_NOT_PRISTINE",
        "holdout_caveat": "Related marginal holdout subgroup summaries were viewed during the autopsy. Do not treat this as the final untouched confirmation.",
        "results": result,
        "production_decision": "NOT_PROMOTED",
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="artifacts/filter-evaluation/report.json")
    args = parser.parse_args()
    report = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = evaluate(report)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["results"], indent=2))
    print("Production decision:", result["production_decision"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
