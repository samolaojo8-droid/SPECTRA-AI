"""Conservatively match read-only DEMO closed deals to SPECTRA signal observations.

Only exact asset/direction matches with close entry and expiry timestamps are
accepted. Ambiguous matches are withheld for manual review. No execution APIs.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _epoch(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        # Broker APIs sometimes serialize Unix milliseconds instead of seconds.
        if abs(number) >= 100_000_000_000:
            number /= 1000
        return int(number)
    if isinstance(value, str):
        raw = value.strip()
        try:
            return _epoch(float(raw))
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
        except ValueError:
            return None
    return None


def _asset(value: Any) -> str:
    return str(value or "").strip().upper().replace("-", "_")


def _direction(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in {"call", "buy", "up", "higher", "long"}:
        return "BUY"
    if raw in {"put", "sell", "down", "lower", "short"}:
        return "SELL"
    return "UNKNOWN"


def _outcome(deal: dict[str, Any]) -> str:
    raw = str(deal.get("platform_result") or deal.get("result") or "").strip().lower()
    if raw in {"win", "won", "success", "successful"}:
        return "WIN"
    if raw in {"loss", "lost", "fail", "failed"}:
        return "LOSS"
    if raw in {"draw", "tie", "push", "refund", "equal"}:
        return "PUSH"
    profit = deal.get("profit")
    try:
        amount = float(profit)
    except (TypeError, ValueError):
        return "UNKNOWN"
    if amount > 0:
        return "WIN"
    if amount < 0:
        return "LOSS"
    if amount == 0:
        return "PUSH"
    return "UNKNOWN"


def _deal_times(deal: dict[str, Any]) -> tuple[int | None, int | None]:
    return (
        _epoch(deal.get("timestamp", deal.get("created_at"))),
        _epoch(deal.get("expiry", deal.get("close_time"))),
    )


def match_demo_settlements(
    ledger_entries: list[dict[str, Any]],
    snapshot: dict[str, Any],
    *,
    entry_tolerance_seconds: int = 30,
    expiry_tolerance_seconds: int = 30,
) -> dict[str, Any]:
    """Match every signal against unique closed-deal candidates; ambiguity stays unmatched."""
    if snapshot.get("sdk_demo_confirmed") is not True or snapshot.get("environment_demo_confirmed") is not True:
        raise ValueError("Snapshot is not explicitly confirmed as a DEMO account.")
    deals_container = snapshot.get("closed_deals") or {}
    deals = deals_container.get("records") or []
    if not isinstance(deals, list):
        raise ValueError("Snapshot closed_deals.records must be a list.")

    used_deal_indexes: set[int] = set()
    matched: list[dict[str, Any]] = []
    unmatched_signals: list[dict[str, Any]] = []
    ambiguous_signals: list[dict[str, Any]] = []

    for signal in ledger_entries:
        strategy = signal.get("strategy") or {}
        signal_asset = _asset(signal.get("symbol"))
        signal_direction = _direction(signal.get("direction"))
        signal_entry = _epoch(signal.get("entry_time_utc_epoch"))
        signal_expiry = _epoch(signal.get("expiry_time_utc_epoch"))
        candidates: list[tuple[int, int, int]] = []
        for index, deal in enumerate(deals):
            if index in used_deal_indexes or not isinstance(deal, dict):
                continue
            if _asset(deal.get("asset", deal.get("symbol"))) != signal_asset:
                continue
            if _direction(deal.get("direction", deal.get("action"))) != signal_direction:
                continue
            deal_entry, deal_expiry = _deal_times(deal)
            if signal_entry is None or deal_entry is None:
                continue
            entry_delta = abs(signal_entry - deal_entry)
            if entry_delta > entry_tolerance_seconds:
                continue
            expiry_delta = 0
            if signal_expiry is not None and deal_expiry is not None:
                expiry_delta = abs(signal_expiry - deal_expiry)
                if expiry_delta > expiry_tolerance_seconds:
                    continue
            elif signal_expiry is not None or deal_expiry is not None:
                continue
            candidates.append((index, entry_delta, expiry_delta))

        if len(candidates) == 1:
            index, entry_delta, expiry_delta = candidates[0]
            deal = deals[index]
            used_deal_indexes.add(index)
            matched.append({
                "signal": signal,
                "closed_deal": deal,
                "outcome": _outcome(deal),
                "platform_settlement_verified": deal.get("verified_as_closed_deal") is True,
                "verified_as_closed_deal": deal.get("verified_as_closed_deal") is True,
                "outcome_source": "BINARYOPTIONSTOOLSV2_CLOSED_DEALS_CACHE",
                "match_method": "UNIQUE_ASSET_DIRECTION_ENTRY_AND_EXPIRY_TIME",
                "entry_time_delta_seconds": entry_delta,
                "expiry_time_delta_seconds": expiry_delta,
                "strategy_family": str(strategy.get("name", "unknown")),
                "diagnostics": strategy.get("indicator_snapshot") or {},
                "symbol": signal.get("symbol"),
                "market": signal.get("market"),
                "direction": signal.get("direction"),
                "signal_time": signal.get("entry_time_utc_epoch"),
                "trade_id": deal.get("trade_id"),
            })
        elif len(candidates) > 1:
            ambiguous_signals.append({
                "signal": signal,
                "candidate_closed_deal_indexes": [c[0] for c in candidates],
                "reason": "MULTIPLE_CLOSED_DEALS_MATCH_THE_SAME_SIGNAL_WINDOW",
            })
        else:
            unmatched_signals.append({
                "signal": signal,
                "reason": "NO_UNIQUE_CLOSED_DEAL_MATCH",
            })

    unmatched_deals = [
        {"closed_deal": deal, "reason": "NO_UNIQUE_SIGNAL_MATCH"}
        for index, deal in enumerate(deals)
        if index not in used_deal_indexes
    ]
    return {
        "application": "SPECTRA-AI",
        "report_type": "DEMO_CLOSED_DEAL_TO_SIGNAL_RECONCILIATION",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "strategy_changed": False,
        "source_snapshot_retrieved_at": snapshot.get("retrieved_at"),
        "summary": {
            "signal_observations": len(ledger_entries),
            "closed_deals_in_snapshot": len(deals),
            "uniquely_matched": len(matched),
            "ambiguous_signals": len(ambiguous_signals),
            "unmatched_signals": len(unmatched_signals),
            "unmatched_closed_deals": len(unmatched_deals),
            "verified_platform_outcomes": sum(x["platform_settlement_verified"] for x in matched),
            "unknown_matched_outcomes": sum(x["outcome"] == "UNKNOWN" for x in matched),
        },
        "matched_trades": matched,
        # Flat records are directly consumable by trade_outcome_autopsy.py.
        "autopsy_input_records": [
            {
                "signal_id": item["signal"].get("signal_id"),
                "outcome": item["outcome"],
                "platform_settlement_verified": item["platform_settlement_verified"],
                "verified_as_closed_deal": item["verified_as_closed_deal"],
                "outcome_source": item["outcome_source"],
                "strategy_family": item["strategy_family"],
                "diagnostics": item["diagnostics"],
                "symbol": item["symbol"],
                "market": item["market"],
                "direction": item["direction"],
                "signal_time": item["signal_time"],
                "trade_id": item["trade_id"],
                "source": "BINARYOPTIONSTOOLSV2_CLOSED_DEALS_CACHE",
            }
            for item in matched
        ],
        "ambiguous_signals": ambiguous_signals,
        "unmatched_signals": unmatched_signals,
        "unmatched_closed_deals": unmatched_deals,
        "limitations": [
            "The SDK closed-deal cache may be incomplete; an absent deal is not proof of no execution.",
            "Matching uses asset, direction, entry time and expiry time; ambiguous matches are never guessed.",
            "Only SDK records marked verified_as_closed_deal are counted as verified closed deals.",
            "This utility does not place, modify, cancel or request trades.",
            "Strategy diagnostics are only as reliable as the signal ledger snapshot captured at decision time.",
        ],
    }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at line {line_number}.") from exc
        if not isinstance(value, dict):
            raise ValueError(f"JSONL line {line_number} must be an object.")
        rows.append(value)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path, help="SPECTRA observation ledger JSONL.")
    parser.add_argument("--snapshot", required=True, type=Path, help="Read-only DEMO account snapshot JSON.")
    parser.add_argument("--output", type=Path, default=Path("artifacts/trade-autopsy/reconciliation.json"))
    args = parser.parse_args()
    report = match_demo_settlements(_read_jsonl(args.ledger), _read_json(args.snapshot))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
