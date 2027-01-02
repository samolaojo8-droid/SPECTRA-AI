"""Read-only Pocket Option DEMO payout and closed-deal snapshot.

This utility never calls order-placement, pending-order, cancellation, buy, or
sell methods. It refuses to collect unless both the environment and SDK report
a DEMO account. Closed deals are the SDK's currently available closed-deal
cache; absence of a record is not evidence that no trade occurred.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


def _validate_demo_ssid(ssid: str) -> str:
    """Validate the SDK's full Socket.IO auth SSID without exposing its secret."""
    value = ssid.strip()
    if not value:
        raise RuntimeError("PO_SESSION is empty. Set it to the full Pocket Option SSID.")
    if not value.startswith("42["):
        raise RuntimeError(
            "PO_SESSION has the wrong format. BinaryOptionsToolsV2 requires the full "
            "Socket.IO SSID beginning with 42[\"auth\",...], not a bare session cookie "
            "or browser sessionToken value. Do not paste the secret into logs or chat."
        )
    try:
        payload = json.loads(value[2:])
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "PO_SESSION starts like an SSID but its auth payload is not valid JSON. "
            "Replace the GitHub secret with the complete, unmodified DEMO SSID."
        ) from exc
    if not isinstance(payload, list) or len(payload) < 2 or payload[0] != "auth":
        raise RuntimeError("PO_SESSION is not a valid Pocket Option Socket.IO auth array.")
    auth = payload[1]
    if not isinstance(auth, dict):
        raise RuntimeError("PO_SESSION auth data must be a JSON object.")
    if not auth.get("session"):
        if auth.get("sessionToken"):
            raise RuntimeError(
                "PO_SESSION contains sessionToken, but BinaryOptionsToolsV2 requires "
                "the Pocket Option SSID auth field named session. Obtain the SDK-compatible "
                "SSID; do not rename or transform the token manually."
            )
        raise RuntimeError("PO_SESSION auth data is missing the required session field.")
    try:
        uid = int(auth.get("uid"))
    except (TypeError, ValueError):
        raise RuntimeError("PO_SESSION auth data is missing a valid numeric uid.") from None
    if uid <= 0:
        raise RuntimeError("PO_SESSION uid must be a positive integer.")
    if auth.get("isDemo") != 1:
        raise RuntimeError(
            "Refusing collection: the SSID itself does not identify a DEMO session "
            "(isDemo must equal 1). Use a DEMO SSID, not a live-account SSID."
        )
    return value


def _safe_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _sanitize_closed_deal(deal: dict[str, Any]) -> dict[str, Any]:
    """Keep only fields useful for matching and outcome verification."""
    profit = _safe_number(deal.get("profit"))
    return {
        "trade_id": str(deal.get("id")) if deal.get("id") is not None else None,
        "asset": str(deal.get("asset", deal.get("symbol", ""))).strip(),
        "direction": str(deal.get("direction", deal.get("action", ""))).lower(),
        "timestamp": deal.get("timestamp", deal.get("created_at")),
        "expiry": deal.get("expiry", deal.get("close_time")),
        "entry_price": _safe_number(deal.get("entry_price", deal.get("open_price"))),
        "close_price": _safe_number(deal.get("close_price", deal.get("closePrice"))),
        "profit": profit,
        "platform_result": str(deal.get("result")).lower() if deal.get("result") is not None else None,
        "source": "BINARYOPTIONSTOOLSV2_CLOSED_DEALS_CACHE",
        "verified_as_closed_deal": True,
    }


async def collect_demo_account_snapshot(
    ssid: str,
    *,
    client_factory: Callable | None = None,
    expected_demo_env: str | None = None,
) -> dict[str, Any]:
    """Collect payout and SDK closed-deal cache without placing orders."""
    env_demo = expected_demo_env if expected_demo_env is not None else os.getenv("PO_IS_DEMO", "")
    if env_demo != "1":
        raise RuntimeError("Refusing collection: PO_IS_DEMO must equal 1.")
    validated_ssid = _validate_demo_ssid(ssid)

    if client_factory is None:
        try:
            from BinaryOptionsToolsV2 import PocketOptionAsync
        except ImportError as exc:
            raise RuntimeError("BinaryOptionsToolsV2 is not installed.") from exc
        client_factory = PocketOptionAsync

    async with client_factory(validated_ssid) as client:
        # In BinaryOptionsToolsV2 this is a synchronous local-state check.
        if client.is_demo() is not True:
            raise RuntimeError("Refusing collection: SDK does not confirm a DEMO account.")
        await client.wait_for_assets(timeout=60.0)
        retrieved_at = datetime.now(timezone.utc).isoformat()
        payouts = await client.payouts()
        closed_deals = await client.closed_deals()

        payout_rows = []
        for symbol, raw_value in sorted((payouts or {}).items()):
            value = _safe_number(raw_value)
            payout_rows.append({
                "symbol": str(symbol),
                "value_percent": value,
                "verified": value is not None and 0 <= value <= 100,
                "retrieved_at": retrieved_at,
            })

        sanitized_deals = [
            _sanitize_closed_deal(deal)
            for deal in (closed_deals or [])
            if isinstance(deal, dict)
        ]

        return {
            "schema_version": 1,
            "record_type": "POCKET_OPTION_DEMO_READ_ONLY_ACCOUNT_SNAPSHOT",
            "provider": "BinaryOptionsToolsV2",
            "sdk_demo_confirmed": True,
            "environment_demo_confirmed": True,
            "ssid_demo_flag_confirmed": True,
            "retrieved_at": retrieved_at,
            "research_only": True,
            "trading_enabled": False,
            "orders_placed": False,
            "payouts": {
                "source": "BINARYOPTIONSTOOLSV2_PAYOUTS",
                "status": "SNAPSHOT_RETRIEVED",
                "assets": payout_rows,
            },
            "closed_deals": {
                "source": "BINARYOPTIONSTOOLSV2_CLOSED_DEALS_CACHE",
                "status": "CACHE_READ",
                "count": len(sanitized_deals),
                "records": sanitized_deals,
                "limitation": (
                    "This is the SDK's currently available closed-deal cache. "
                    "Missing entries cannot be interpreted as proof that no deal occurred."
                ),
            },
            "execution_safety": {
                "order_methods_called": False,
                "buy_called": False,
                "sell_called": False,
                "pending_order_methods_called": False,
                "cancel_methods_called": False,
            },
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only Pocket Option DEMO payout and closed-deal snapshot.")
    parser.add_argument("--output", type=Path, default=Path("artifacts/demo-account-snapshot/snapshot.json"))
    args = parser.parse_args()
    result = asyncio.run(collect_demo_account_snapshot(os.getenv("PO_SESSION", "")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print("DEMO account confirmed:", result["sdk_demo_confirmed"])
    print("Payout assets:", len(result["payouts"]["assets"]))
    print("Closed-deal cache records:", result["closed_deals"]["count"])
    print("Snapshot:", args.output)
    print("Read-only: true | Orders placed: false")


if __name__ == "__main__":
    main()
