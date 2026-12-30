"""Verify Pocket Option historical-candle retrieval on DEMO only.

This diagnostic requests a read-only 1-minute history window. It never places
or modifies trades and never prints credentials.
"""
import asyncio
import math
import os
import time

from pocket_option import PocketOptionClient
from pocket_option.constants import Regions
from pocket_option.models import (
    Asset,
    AuthorizationData,
    LoadHistoryPeriodFastResponse,
    LoadHistoryPeriodRequest,
)

ASSET = Asset.EURUSD_otc
PERIOD_SECONDS = 60
HISTORY_OFFSET = 1000
RESPONSE_TIMEOUT = 30


async def main():
    session = os.environ.get("PO_SESSION", "").strip()
    uid = os.environ.get("PO_UID", "").strip()
    is_demo = os.environ.get("PO_IS_DEMO", "").strip()

    if not session or not uid.isdigit():
        raise RuntimeError("PO_SESSION or PO_UID is missing/invalid.")
    if is_demo != "1":
        raise RuntimeError("Safety check failed: PO_IS_DEMO must equal 1.")

    client = PocketOptionClient(logger=True)
    authenticated = asyncio.Event()
    history_received = asyncio.Event()
    result = {"count": 0, "first_time": None, "last_time": None, "asset": None}

    @client.on.connect
    async def on_connect():
        authorization = AuthorizationData.model_validate({
            "session": session,
            "isDemo": 1,
            "uid": int(uid),
            "platform": 2,
            "isFastHistory": True,
            "isOptimized": True,
        })
        await client.emit.auth(authorization)

    @client.on.success_auth
    async def on_success_auth(_data):
        authenticated.set()

    @client.on.load_history_period_fast
    async def on_history(data: LoadHistoryPeriodFastResponse):
        if data.asset != ASSET or data.period != PERIOD_SECONDS:
            return

        rows = data.data
        if not rows:
            raise RuntimeError("Pocket Option returned an empty history response.")

        normalized = []
        for row in rows:
            timestamp = int(row.time)
            prices = [float(row.open), float(row.high), float(row.low), float(row.close)]
            volume = int(row.volume)
            if timestamp <= 0 or not all(math.isfinite(value) and value > 0 for value in prices):
                raise RuntimeError("Historical response contains invalid timestamps/prices.")
            if volume < 0:
                raise RuntimeError("Historical response contains negative volume.")
            if prices[1] < max(prices[0], prices[2], prices[3]):
                raise RuntimeError("Historical response contains an invalid high.")
            if prices[2] > min(prices[0], prices[1], prices[3]):
                raise RuntimeError("Historical response contains an invalid low.")
            normalized.append(timestamp)

        normalized.sort()
        if len(normalized) != len(set(normalized)):
            raise RuntimeError("Historical response contains duplicate candle timestamps.")

        result.update({
            "count": len(rows),
            "first_time": normalized[0],
            "last_time": normalized[-1],
            "asset": str(data.asset),
        })
        history_received.set()

    try:
        print("Connecting to Pocket Option DEMO for read-only history test.")
        await client.connect(Regions.DEMO)
        await asyncio.wait_for(authenticated.wait(), timeout=30)

        request = LoadHistoryPeriodRequest(
            asset=ASSET,
            index=None,
            time=float(int(time.time())),
            offset=HISTORY_OFFSET,
            period=PERIOD_SECONDS,
        )
        print("DEMO authentication confirmed; requesting historical candles.")
        await client.emit.load_history_period(request)
        await asyncio.wait_for(history_received.wait(), timeout=RESPONSE_TIMEOUT)

        print("HISTORICAL HISTORY TEST: PASS")
        print("Account mode: DEMO")
        print("Asset:", result["asset"])
        print("Period seconds:", PERIOD_SECONDS)
        print("Candles received:", result["count"])
        print("First candle timestamp:", result["first_time"])
        print("Last candle timestamp:", result["last_time"])
        print("Trading enabled: false")
    finally:
        await client.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
