"""Trade-by-trade outcome autopsy and winner/loser comparison.

Input is normalized trade records with point-in-time indicator diagnostics and
an outcome. Platform outcomes must be explicitly marked verified; OHLC proxies
are counted separately and never presented as executed platform results.
This module is descriptive research only and cannot change strategy rules.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

OUTCOMES = {"WIN", "LOSS", "PUSH", "UNKNOWN"}
STRATEGIES = {"four_indicator", "ema", "three_ema", "unknown"}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _first_number(source: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _number(source.get(key))
        if value is not None:
            return value
    return None


def _band(value: float | None, edges: tuple[float, ...], labels: tuple[str, ...]) -> str:
    if value is None:
        return "UNKNOWN"
    for edge, label in zip(edges, labels):
        if value < edge:
            return label
    return labels[-1]


def _review(record: dict[str, Any]) -> list[str]:
    """Describe observable conditions; never assert that one caused outcome."""
    d = record.get("diagnostics") or {}
    outcome = record.get("outcome", "UNKNOWN")
    notes: list[str] = []
    if not d or d.get("available") is False:
        notes.append("No complete point-in-time indicator snapshot; this trade cannot receive a condition-level diagnosis.")
    else:
        regime = d.get("regime", d.get("market_regime", "UNKNOWN"))
        if regime not in ("UNKNOWN", None):
            notes.append(f"Market regime at signal: {regime}.")
        rsi = _first_number(d, "rsi14", "rsi")
        if rsi is not None:
            notes.append(f"RSI14 at signal: {rsi:.2f}.")
        adx = _first_number(d, "adx14", "adx")
        if adx is not None:
            notes.append(f"ADX14 at signal: {adx:.2f}.")
        spread = _first_number(d, "ema_separation_atr", "ema20_ema50_gap_atr")
        if spread is not None:
            notes.append(f"EMA separation: {abs(spread):.3f} ATR.")
        extension = _first_number(d, "price_distance_ema20_atr", "price_distance_from_ema20_atr")
        if extension is not None:
            notes.append(f"Price extension from EMA20: {extension:.3f} ATR.")
        body = _first_number(d, "signal_candle_body_fraction", "last_candle_body_to_range")
        if body is not None:
            notes.append(f"Signal-candle body/range: {body:.3f}.")
        age = _first_number(d, "confirmed_fractal_age_bars", "fractal_age_bars")
        if age is not None:
            notes.append(f"Most-recent confirmed fractal age: {age:.0f} bars.")
        checks = d.get("strategy_checks") or d.get("checks")
        if isinstance(checks, dict):
            for name in ("ema20", "ema50", "rsi14", "williams_fractals"):
                check = checks.get(name)
                if isinstance(check, dict):
                    state = check.get("passed", check.get("status", check.get("result", "RECORDED")))
                    notes.append(f"{name} check: {state}.")
    if outcome == "WIN":
        notes.append("Winning trade: preserve these conditions as a positive comparison example; this does not prove they caused the win.")
    elif outcome == "LOSS":
        notes.append("Losing trade: compare these conditions against matched winning trades before proposing a correction.")
    elif outcome == "PUSH":
        notes.append("Push: retain for execution/expiry diagnostics; exclude from decisive win-rate calculations.")
    else:
        notes.append("Outcome is unverified or unavailable; do not count it as a win or loss.")
    return notes


def _group_rows(records: list[dict[str, Any]], label_fn, minimum: int) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in records:
        groups[str(label_fn(row))].append(row)
    result: dict[str, Any] = {}
    for label, rows in sorted(groups.items()):
        decisive = [r for r in rows if r["outcome"] in ("WIN", "LOSS")]
        if len(decisive) < minimum:
            continue
        wins = sum(r["outcome"] == "WIN" for r in decisive)
        result[label] = {
            "decisive": len(decisive),
            "wins": wins,
            "losses": len(decisive) - wins,
            "win_rate_percent": round(100 * wins / len(decisive), 2),
        }
    return result


def _diagnostics(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("diagnostics")
    return value if isinstance(value, dict) else {}


def analyze_trade_records(
    records: Iterable[dict[str, Any]], *, minimum_group_sample: int = 10
) -> dict[str, Any]:
    """Review all records and compare winners/losses by recorded conditions."""
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            raise ValueError(f"Trade record {index} is not an object.")
        outcome = str(raw.get("outcome", raw.get("result", "UNKNOWN"))).upper()
        if outcome not in OUTCOMES:
            outcome = "UNKNOWN"
        strategy = str(raw.get("strategy_family", raw.get("strategy", "unknown"))).lower()
        if isinstance(raw.get("strategy"), dict):
            strategy = str(raw["strategy"].get("name", "unknown")).lower()
        if "four" in strategy or "original" in strategy:
            strategy = "four_indicator"
        elif "three" in strategy:
            strategy = "three_ema"
        elif strategy not in STRATEGIES:
            strategy = "unknown"
        item = dict(raw)
        item["outcome"] = outcome
        item["strategy_family"] = strategy
        item["diagnostics"] = _diagnostics(item)
        item["review"] = _review(item)
        normalized.append(item)

    wins = [r for r in normalized if r["outcome"] == "WIN"]
    losses = [r for r in normalized if r["outcome"] == "LOSS"]
    pushes = [r for r in normalized if r["outcome"] == "PUSH"]
    unknown = [r for r in normalized if r["outcome"] == "UNKNOWN"]
    decisive = wins + losses

    def dval(row: dict[str, Any], *keys: str) -> float | None:
        return _first_number(_diagnostics(row), *keys)

    breakdowns = {
        "strategy_family": _group_rows(decisive, lambda r: r["strategy_family"], minimum_group_sample),
        "market": _group_rows(decisive, lambda r: str(r.get("market", "UNKNOWN")).upper(), minimum_group_sample),
        "symbol": _group_rows(decisive, lambda r: str(r.get("symbol", r.get("asset", "UNKNOWN"))).upper(), minimum_group_sample),
        "direction": _group_rows(decisive, lambda r: str(r.get("direction", r.get("signal", "UNKNOWN"))).upper(), minimum_group_sample),
        "regime": _group_rows(decisive, lambda r: _diagnostics(r).get("regime", "UNKNOWN"), minimum_group_sample),
        "rsi14": _group_rows(decisive, lambda r: _band(dval(r, "rsi14", "rsi"), (40, 48, 52, 60, 65), ("<40", "40-47.99", "48-51.99", "52-59.99", "60-64.99", ">=65")), minimum_group_sample),
        "adx14": _group_rows(decisive, lambda r: _band(dval(r, "adx14", "adx"), (15, 20, 25, 35), ("<15", "15-19.99", "20-24.99", "25-34.99", ">=35")), minimum_group_sample),
        "ema_separation_atr": _group_rows(decisive, lambda r: _band(abs(dval(r, "ema_separation_atr", "ema20_ema50_gap_atr")) if dval(r, "ema_separation_atr", "ema20_ema50_gap_atr") is not None else None, (0.1, 0.25, 0.5), ("<0.1", "0.1-0.249", "0.25-0.499", ">=0.5")), minimum_group_sample),
        "ema20_extension_atr": _group_rows(decisive, lambda r: _band(abs(dval(r, "price_distance_ema20_atr", "price_distance_from_ema20_atr")) if dval(r, "price_distance_ema20_atr", "price_distance_from_ema20_atr") is not None else None, (0.25, 0.5, 1.0, 1.5), ("<0.25", "0.25-0.499", "0.5-0.999", "1.0-1.499", ">=1.5")), minimum_group_sample),
        "candle_body_fraction": _group_rows(decisive, lambda r: _band(dval(r, "signal_candle_body_fraction", "last_candle_body_to_range"), (0.2, 0.4, 0.6, 0.8), ("<0.2", "0.2-0.399", "0.4-0.599", "0.6-0.799", ">=0.8")), minimum_group_sample),
    }

    verified = [r for r in normalized if r.get("platform_settlement_verified") is True or r.get("verified_as_closed_deal") is True]
    proxy = [r for r in normalized if str(r.get("outcome_source", "")).upper().find("PROXY") >= 0 or str(r.get("source", "")).upper().find("PROXY") >= 0]
    n = len(decisive)
    return {
        "application": "SPECTRA-AI",
        "report_type": "TRADE_BY_TRADE_OUTCOME_AUTOPSY",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "strategy_changed": False,
        "summary": {
            "total_records": len(normalized), "wins": len(wins), "losses": len(losses),
            "pushes": len(pushes), "unknown_outcomes": len(unknown),
            "decisive_trades": n,
            "win_rate_percent": round(100 * len(wins) / n, 2) if n else None,
            "platform_verified_records": len(verified), "proxy_records": len(proxy),
            "minimum_group_sample": max(1, int(minimum_group_sample)),
        },
        "breakdowns": breakdowns,
        "individual_reviews": normalized,
        "research_findings_policy": {
            "winners_and_losers_reviewed": True,
            "group_results_are_descriptive_not_causal": True,
            "small_groups_suppressed": True,
            "no_filter_or_strategy_auto_adoption": True,
            "required_before_change": [
                "Identify the same weakness in multiple independent trades.",
                "Compare affected losses with winning trades from the same asset, market, direction and regime.",
                "Pre-register one narrowly defined correction.",
                "Test chronologically on development data, then untouched holdout data.",
                "Confirm the improvement in forward DEMO observations at verified payout and settlement.",
            ],
        },
        "limitations": [
            "A trade can only be attributed to a strategy when its strategy_family and signal match are recorded.",
            "Platform outcomes are authoritative only when platform_settlement_verified or verified_as_closed_deal is true.",
            "OHLC proxy outcomes must never be mixed with verified platform settlements when claiming live strategy performance.",
            "Diagnostic associations are not proof of causation.",
            "Unknown outcomes are retained but excluded from win-rate calculations.",
        ],
    }


def read_trade_records(path: Path) -> list[dict[str, Any]]:
    """Read JSONL records or a matcher reconciliation JSON report."""
    raw = path.read_text(encoding="utf-8")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        document = None

    if isinstance(document, dict):
        rows = document.get("autopsy_input_records")
        if rows is None:
            rows = document.get("matched_trades")
        if not isinstance(rows, list):
            raise ValueError(
                "JSON report must contain an autopsy_input_records or matched_trades list."
            )
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError("Every matched trade record must be an object.")
        return rows

    rows = []
    for line_number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON on line {line_number}.") from exc
        if not isinstance(row, dict):
            raise ValueError(f"Line {line_number} must contain a JSON object.")
        rows.append(row)
    return rows


# Backward-compatible name retained for existing JSONL callers and tests.
read_jsonl = read_trade_records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Normalized trade JSONL or DEMO settlement reconciliation JSON.")
    parser.add_argument("--output", default=Path("artifacts/trade-autopsy/report.json"), type=Path)
    parser.add_argument("--minimum-group-sample", type=int, default=10)
    args = parser.parse_args()
    report = analyze_trade_records(read_trade_records(args.input), minimum_group_sample=args.minimum_group_sample)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Trade-by-trade autopsy complete.")
    print(json.dumps(report["summary"], indent=2))
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
