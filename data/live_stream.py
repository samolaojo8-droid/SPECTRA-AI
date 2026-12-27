import json
import logging
import math
import os

from typing import Any, AsyncIterator, Dict, List, Optional
from urllib.parse import urlparse

import httpx


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    pass


class LiveMarketStream:

    DEFAULT_STREAM_URL = os.getenv(
        "SPECTRA_STREAM_URL",
        "https://otcharts.com/v1/stream",
    )

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    def __init__(
        self,
        stream_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 30.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("Timeout must be a positive finite number.")

        self.stream_url = (
            stream_url
            if stream_url is not None
            else self.DEFAULT_STREAM_URL
        )

        if self.stream_url:
            parsed = urlparse(self.stream_url)

            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
            ):
                raise ValueError("Invalid stream URL.")

        self.api_key = (
            api_key
            if api_key is not None
            else os.getenv("OTCHARTS_API_KEY", "")
        ).strip()

        self.timeout = float(timeout)
        self.http_client = http_client

        self.connected = False
        self.subscribed_symbols = []
        self.market = None

    @staticmethod
    def _normalize_market(market: str) -> str:

        if not isinstance(market, str):
            raise ValueError("Invalid market.")

        normalized = market.strip().upper()

        if normalized not in LiveMarketStream.VENUES:
            raise ValueError(
                f"Unsupported market: {market}"
            )

        return normalized

    @staticmethod
    def _normalize_symbols(symbols: List[str]) -> List[str]:

        if not isinstance(symbols, list) or not symbols:
            raise ValueError(
                "At least one symbol is required."
            )

        normalized = []

        for symbol in symbols:

            if not isinstance(symbol, str):
                raise ValueError(
                    "Every symbol must be a string."
                )

            symbol = symbol.strip().upper()

            if not symbol:
                raise ValueError(
                    "Symbols cannot be empty."
                )

            if "," in symbol:
                raise ValueError(
                    "Pass symbols as separate list items."
                )

            if symbol not in normalized:
                normalized.append(symbol)

        return normalized

    @staticmethod
    def _validate_price(value: Any) -> float:

        if isinstance(value, bool):
            raise LiveStreamError(
                "Invalid tick price."
            )

        try:
            price = float(value)

        except (TypeError, ValueError, OverflowError) as exc:
            raise LiveStreamError(
                "Invalid tick price."
            ) from exc

        if not math.isfinite(price) or price <= 0:
            raise LiveStreamError(
                "Tick price must be positive and finite."
            )

        return price

    @staticmethod
    def _validate_timestamp(value: Any) -> int:

        if isinstance(value, bool) or not isinstance(value, int):
            raise LiveStreamError(
                "Invalid tick timestamp."
            )

        if value <= 0:
            raise LiveStreamError(
                "Tick timestamp must be positive."
            )

        return value

    def _normalize_event(
        self,
        event_name: str,
        payload: Dict[str, Any],
        requested_market: str,
        allowed_symbols: set,
    ) -> Dict[str, Any]:

        if not isinstance(payload, dict):
            raise LiveStreamError(
                "Provider event must contain a JSON object."
            )

        if not isinstance(event_name, str):
            event_name = "message"

        event_name = event_name.strip().lower() or "message"

        if event_name == "message":
            if (
                "symbol" in payload
                or "asset" in payload
            ):
                event_name = "tick"

        if event_name != "tick":

            return {
                "event": event_name,
                "market": requested_market,
                "raw": payload,
            }

        symbol = payload.get(
            "symbol",
            payload.get("asset"),
        )

        if not isinstance(symbol, str) or not symbol.strip():
            raise LiveStreamError(
                "Tick event has no valid symbol."
            )

        symbol = symbol.strip().upper()

        if symbol not in allowed_symbols:
            raise LiveStreamError(
                f"Unexpected symbol: {symbol}"
            )

        incoming_market = payload.get("market")

        if incoming_market is not None:

            try:
                incoming_market = self._normalize_market(
                    incoming_market
                )

            except ValueError as exc:
                raise LiveStreamError(
                    "Incoming market does not match the requested market."
                ) from exc

            if incoming_market != requested_market:
                raise LiveStreamError(
                    "Incoming market does not match the requested market."
                )

        timestamp = payload.get(
            "time",
            payload.get("timestamp"),
        )

        return {
            "event": "tick",
            "symbol": symbol,
            "market": requested_market,
            "price": self._validate_price(
                payload.get("price")
            ),
            "time": self._validate_timestamp(
                timestamp
            ),
        }

    async def connect(
        self,
        symbols: List[str],
        market: str = "NORMAL",
        params: Optional[Dict[str, Any]] = None,
    ) -> AsyncIterator[Dict[str, Any]]:

        if not self.stream_url:
            raise LiveStreamError(
                "SPECTRA_STREAM_URL is not configured."
            )

        try:
            normalized_market = self._normalize_market(
                market
            )

            normalized_symbols = self._normalize_symbols(
                symbols
            )

        except ValueError as exc:
            raise LiveStreamError(str(exc)) from exc

        if not self.api_key:
            raise LiveStreamError(
                "OTCHARTS_API_KEY is not configured."
            )

        if params is not None and not isinstance(params, dict):
            raise LiveStreamError(
                "Custom query parameters must be a dictionary."
            )

        query_params = {
            "symbols": ",".join(normalized_symbols),
            "market": normalized_market,
        }

        if params:
            query_params.update(params)

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }

        self.market = normalized_market
        self.subscribed_symbols = normalized_symbols.copy()

        owns_client = self.http_client is None

        client = self.http_client

        if client is None:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self.timeout,
                    connect=15.0,
                    read=None,
                    write=15.0,
                    pool=15.0,
                ),
                follow_redirects=False,
            )

        try:

            async with client.stream(
                "GET",
                self.stream_url,
                params=query_params,
                headers=headers,
            ) as response:

                if response.status_code != 200:

                    body = await response.aread()

                    raise LiveStreamError(
                        f"Stream returned HTTP "
                        f"{response.status_code}: "
                        f"{body[:300].decode(errors='replace')}"
                    )

                content_type = response.headers.get(
                    "content-type",
                    "",
                ).lower()

                if "text/event-stream" not in content_type:
                    raise LiveStreamError(
                        "Provider did not return an SSE response."
                    )

                self.connected = True

                event_name = "message"
                data_lines = []

                async for line in response.aiter_lines():

                    if line == "":

                        if data_lines:

                            raw_data = "\n".join(data_lines)

                            try:
                                payload = json.loads(raw_data)

                            except json.JSONDecodeError as exc:
                                raise LiveStreamError(
                                    "Provider sent invalid JSON."
                                ) from exc

                            if not isinstance(payload, dict):
                                raise LiveStreamError(
                                    "Provider must send a JSON object."
                                )

                            event = self._normalize_event(
                                event_name=event_name,
                                payload=payload,
                                requested_market=normalized_market,
                                allowed_symbols=set(
                                    normalized_symbols
                                ),
                            )

                            yield event

                        event_name = "message"
                        data_lines = []

                        continue

                    if line.startswith(":"):
                        continue

                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                        continue

                    if line.startswith("data:"):
                        data_lines.append(
                            line[5:].strip()
                        )

                # Process a final event even when the stream
                # closes without a trailing blank line.
                if data_lines:

                    try:
                        payload = json.loads(
                            "\n".join(data_lines)
                        )

                    except json.JSONDecodeError as exc:
                        raise LiveStreamError(
                            "Provider sent invalid JSON."
                        ) from exc

                    if not isinstance(payload, dict):
                        raise LiveStreamError(
                            "Provider must send a JSON object."
                        )

                    event = self._normalize_event(
                        event_name=event_name,
                        payload=payload,
                        requested_market=normalized_market,
                        allowed_symbols=set(
                            normalized_symbols
                        ),
                    )

                    yield event

        except httpx.HTTPStatusError as exc:

            raise LiveStreamError(
                f"HTTP {exc.response.status_code}"
            ) from exc

        except httpx.HTTPError as exc:

            logger.exception(
                "Live stream connection failed."
            )

            raise LiveStreamError(
                "Unable to connect to the live stream."
            ) from exc

        finally:

            self.connected = False

            if owns_client:
                await client.aclose()

    def get_status(self) -> Dict[str, Any]:

        return {
            "provider": "OTCHARTS",
            "connected": self.connected,
            "market": self.market,
            "symbols": self.subscribed_symbols,
        }