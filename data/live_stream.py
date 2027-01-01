"""Read-only Pocket Option DEMO tick stream adapted into candles.

Pocket Option supplies live ticks (asset, timestamp, price). It does not send
candle-close events, so no live candle is confirmed by the provider. SPECTRA
builds candles from the ticks it observes.

Completeness is inferred conservatively from adjacent time intervals. A candle
is emitted, marked complete, only if the same connection observed ticks in the
interval before it, in its own interval, and in the interval after it.
Otherwise it is discarded. This drops:

- the partial first interval after every connect or reconnect;
- the unfinished interval when a connection ends;
- candles on both sides of a detected gap, meaning a whole interval with no
  accepted tick.

Limits: "complete" does not mean every tick was received. A short silence
within an interval, or ticks lost near its edges while the neighbouring
intervals still have at least one tick, cannot be guaranteed to be detected.
A tick rejected as invalid or out of order is left out of its candle.
"""
import asyncio
import logging
import math
import os

from datetime import datetime, timezone

from data.candle_builder import CandleBuilder, CandleBuilderError


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    """Raised when the Pocket Option DEMO stream fails."""


class LiveStreamConfigError(LiveStreamError):
    """A configuration problem that reconnecting cannot fix."""


class LiveMarketStream:
    PROVIDER = "pocket-option"
    MAX_SYMBOLS_PER_SESSION = 2

    def __init__(self, ssid=None, timeout=45, client_factory=None, idle_timeout=90):
        for name, value in (("timeout", timeout), ("idle_timeout", idle_timeout)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive finite number")
        # ssid is retained as a backwards-compatible constructor argument.
        self.session = (ssid if ssid is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = os.getenv("PO_UID", "").strip()
        self.is_demo = os.getenv("PO_IS_DEMO", "").strip()
        self.timeout = float(timeout)
        self.client_factory = client_factory
        self.idle_timeout = float(idle_timeout)
        self.last_status = "idle"
        self.last_tick_at = None
        self.rejected_ticks = 0
        self.partial_candles_discarded = 0
        self.last_disconnect_reason = None
        self.last_connection_duration_seconds = None

    @staticmethod
    def _normalize_market(market):
        if not isinstance(market, str) or market.strip().upper() not in {"OTC", "NORMAL"}:
            raise ValueError("market must be OTC or NORMAL")
        return market.strip().upper()

    @staticmethod
    def _normalize_symbols(symbols):
        if not isinstance(symbols, (list, tuple, set)) or not symbols:
            raise ValueError("symbols must be a non-empty collection")
        normalized = []
        for symbol in symbols:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Every symbol must be a non-empty string")
            value = symbol.strip().upper()
            if value not in normalized:
                normalized.append(value)
        return normalized

    @staticmethod
    def _asset_name(item):
        value = item.get("asset") if isinstance(item, dict) else getattr(item, "asset", None)
        if value is None:
            raise LiveStreamError("Pocket Option update is missing its asset.")
        value = getattr(value, "value", value)
        return str(value).strip()

    @staticmethod
    def _tick_values(item):
        if isinstance(item, dict):
            timestamp, price = item.get("timestamp"), item.get("value")
        else:
            timestamp = getattr(item, "timestamp", None)
            price = getattr(item, "value", None)
        try:
            timestamp = float(timestamp)
            price = float(price)
        except (TypeError, ValueError, OverflowError) as exc:
            raise LiveStreamError("Pocket Option returned an invalid price update.") from exc
        if not math.isfinite(timestamp) or timestamp <= 0 or not math.isfinite(price) or price <= 0:
            raise LiveStreamError("Pocket Option returned a non-finite or non-positive price update.")
        return timestamp, price

    @staticmethod
    def _safe_disconnect_reason(args):
        """Return only a recognized, non-sensitive Socket.IO disconnect reason."""
        allowed = {
            "client disconnect",
            "server disconnect",
            "ping timeout",
            "transport close",
            "transport error",
        }
        for value in args:
            # Some SDK/protocol versions may pass an enum rather than a string.
            candidate = getattr(value, "value", value)
            if isinstance(candidate, str) and candidate.strip().lower() in allowed:
                return candidate.strip().lower()
        return "unspecified"

    async def connect(self, symbols, market="NORMAL", params=None):
        if not self.session:
            raise LiveStreamConfigError("PO_SESSION is not configured.")
        if not self.uid or not self.uid.isdigit():
            raise LiveStreamConfigError("PO_UID is missing or invalid.")
        if self.is_demo != "1":
            raise LiveStreamConfigError("Refusing stream: PO_IS_DEMO must be set to 1.")
        market = self._normalize_market(market)
        symbols = self._normalize_symbols(symbols)
        if len(symbols) > self.MAX_SYMBOLS_PER_SESSION:
            raise LiveStreamConfigError("Pocket Option supports at most two subscribed symbols per session.")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be a dictionary")
        params = dict(params or {})
        timeframe = params.get("timeframe", "1m")
        if not isinstance(timeframe, str) or timeframe.strip().lower() not in CandleBuilder.TIMEFRAMES:
            raise ValueError("Unsupported live candle timeframe")
        timeframe = timeframe.strip().lower()

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import Asset, AuthorizationData
        except ImportError as exc:
            raise LiveStreamConfigError("The pocket-option SDK is not installed.") from exc

        # The coordinator owns reconnection, so the SDK's own loop is disabled.
        if self.client_factory is None:
            client = PocketOptionClient(reconnection=False)
        else:
            client = self.client_factory()
        queue = asyncio.Queue()
        authenticated = asyncio.Event()
        subscribed = set()
        builders = {symbol: CandleBuilder(symbol, market, timeframe) for symbol in symbols}
        asset_to_symbol = {}
        for symbol in symbols:
            asset_name = f"{symbol}_otc" if market == "OTC" else symbol
            try:
                asset_to_symbol[asset_name] = (symbol, getattr(Asset, asset_name))
            except AttributeError as exc:
                raise LiveStreamConfigError(f"Pocket Option SDK does not support asset {asset_name}.") from exc

        self.last_status = "connecting"
        self.last_tick_at = None
        interval = CandleBuilder.TIMEFRAMES[timeframe]
        # Start time of the last interval closed on THIS connection.
        closed_intervals = {}
        loop = asyncio.get_running_loop()
        last_valid_tick = loop.time()
        connection_started_at = loop.time()

        async def on_connect():
            auth = AuthorizationData.model_validate({
                "session": self.session,
                "isDemo": 1,
                "uid": int(self.uid),
                "platform": 2,
                "isFastHistory": True,
                "isOptimized": True,
            })
            await client.emit.auth(auth)

        async def on_auth(_data):
            try:
                for asset_name, (_, asset) in asset_to_symbol.items():
                    await client.emit.subscribe_to_asset(asset)
                    subscribed.add(asset_name)
                authenticated.set()
            except Exception as exc:
                await queue.put(("error", exc))

        async def on_prices(items):
            nonlocal last_valid_tick
            if not isinstance(items, (list, tuple)):
                items = [items]
            for item in items:
                try:
                    asset_name = self._asset_name(item)
                    mapping = asset_to_symbol.get(asset_name)
                    if mapping is None:
                        continue
                    symbol, _ = mapping
                    timestamp, price = self._tick_values(item)
                    tick = {
                        "event": "tick",
                        "symbol": symbol,
                        "market": market,
                        "time": timestamp,
                        "price": price,
                    }
                    builder = builders[symbol]
                    completed = builder.add_event(tick)
                    last_valid_tick = loop.time()
                    self.last_tick_at = datetime.now(timezone.utc).isoformat()
                    if completed is None:
                        continue
                    # A candle covers its whole interval only if this feed was
                    # already live in the interval before it and is still live
                    # in the one after it. The first interval after connecting,
                    # and intervals on either side of a gap, fail this.
                    start = completed["time"]
                    previous = closed_intervals.get(symbol)
                    closed_intervals[symbol] = start
                    if (
                        previous == start - interval
                        and builder.current_candle["time"] == start + interval
                    ):
                        await queue.put(("candle", completed))
                    else:
                        self.partial_candles_discarded += 1
                        logger.info(
                            "Discarded partial %s %s candle at %s.",
                            symbol, market, start,
                        )
                except (LiveStreamError, CandleBuilderError) as exc:
                    # One bad update says nothing about the connection.
                    self.rejected_ticks += 1
                    logger.warning(
                        "Skipped invalid %s price update: %s", market, exc
                    )

        async def on_disconnect(*args):
            reason = self._safe_disconnect_reason(args)
            duration = max(0.0, loop.time() - connection_started_at)
            self.last_disconnect_reason = reason
            self.last_connection_duration_seconds = round(duration, 3)
            logger.warning(
                "Pocket Option %s stream disconnected (reason=%s, connection_age_seconds=%.3f).",
                market, reason, duration,
            )
            await queue.put(("disconnected", None))

        # Register handlers before connecting; the SDK dispatches these callbacks.
        client.on.connect(on_connect)
        client.on.success_auth(on_auth)
        client.on.update_close_value(on_prices)
        client.on.disconnect(on_disconnect)

        try:
            await asyncio.wait_for(client.connect(Regions.DEMO), timeout=self.timeout)
            await asyncio.wait_for(authenticated.wait(), timeout=self.timeout)
            self.last_status = "connected"
            last_valid_tick = max(last_valid_tick, loop.time())
            while True:
                remaining = self.idle_timeout - (loop.time() - last_valid_tick)
                if remaining <= 0:
                    raise LiveStreamError(
                        f"No valid price update for {self.idle_timeout:g} seconds."
                    )
                try:
                    kind, payload = await asyncio.wait_for(queue.get(), timeout=remaining)
                except asyncio.TimeoutError:
                    continue
                if kind == "candle":
                    yield {
                        "event": "candle",
                        "provider": self.PROVIDER,
                        **payload,
                        "complete": True,
                    }
                elif kind == "error":
                    raise LiveStreamError(
                        f"Pocket Option DEMO stream callback failed ({type(payload).__name__})."
                    ) from payload
                elif kind == "disconnected":
                    raise LiveStreamError("Pocket Option DEMO stream disconnected.")
        except asyncio.CancelledError:
            self.last_status = "cancelled"
            raise
        except LiveStreamError:
            self.last_status = "error"
            raise
        except asyncio.TimeoutError as exc:
            self.last_status = "error"
            raise LiveStreamError("Timed out waiting for Pocket Option DEMO authentication.") from exc
        except Exception as exc:
            self.last_status = "error"
            logger.warning("Pocket Option DEMO stream failed (%s).", type(exc).__name__)
            raise LiveStreamError(f"Pocket Option DEMO stream failed ({type(exc).__name__}).") from exc
        finally:
            try:
                # shutdown() also cancels any pending SDK reconnect.
                close = getattr(client, "shutdown", None) or client.disconnect
                await asyncio.wait_for(close(), timeout=10)
            except Exception:
                logger.warning("Pocket Option client disconnect reported an error.")
            if self.last_status not in {"cancelled", "error"}:
                self.last_status = "closed"
