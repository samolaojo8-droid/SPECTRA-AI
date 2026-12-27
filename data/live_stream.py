import json
import logging
import os

from typing import Any, AsyncIterator, Dict, List, Optional

import httpx


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    pass


class LiveMarketStream:

    BASE_URL = "https://otcharts.com/v1/stream"

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 30.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        self.api_key = (
            api_key
            or os.getenv("OTCHARTS_API_KEY", "")
        ).strip()

        self.timeout = timeout
        self.http_client = http_client

        self.connected = False
        self.subscribed_symbols = []
        self.market = None

    def _validate_configuration(self):

        if not self.api_key:
            raise LiveStreamError(
                "OTCHARTS_API_KEY is not configured."
            )

        if self.timeout <= 0:
            raise LiveStreamError(
                "Timeout must be positive."
            )

    @staticmethod
    def _validate_symbols(symbols: List[str]) -> List[str]:

        if not isinstance(symbols, list) or not symbols:
            raise LiveStreamError(
                "At least one symbol is required."
            )

        normalized = []

        for symbol in symbols:

            if not isinstance(symbol, str):
                raise LiveStreamError(
                    "Every symbol must be a string."
                )

            symbol = symbol.strip()

            if not symbol:
                raise LiveStreamError(
                    "Symbols cannot be empty."
                )

            if "," in symbol:
                raise LiveStreamError(
                    "Pass symbols as separate list items."
                )

            if symbol not in normalized:
                normalized.append(symbol)

        return normalized

    @staticmethod
    def _validate_timestamp(value: Any) -> int:

        try:
            timestamp = int(value)

        except (TypeError, ValueError, OverflowError) as exc:
            raise LiveStreamError(
                "Invalid tick timestamp."
            ) from exc

        if timestamp <= 0:
            raise LiveStreamError(
                "Tick timestamp must be positive."
            )

        return timestamp

    @staticmethod
    def _validate_price(value: Any) -> float:

        try:
            price = float(value)

        except (TypeError, ValueError, OverflowError) as exc:
            raise LiveStreamError(
                "Invalid tick price."
            ) from exc

        if price <= 0 or price != price:
            raise LiveStreamError(
                "Tick price must be positive and finite."
            )

        if price == float("inf") or price == float("-inf"):
            raise LiveStreamError(
                "Tick price must be finite."
            )

        return price

    def _normalize_event(
        self,
        event_type: str,
        payload: Dict[str, Any],
        market: str,
    ) -> Dict[str, Any]:

        if not isinstance(payload, dict):
            raise LiveStreamError(
                "Invalid streaming event payload."
            )

        event_type = event_type.strip().lower()

        if event_type == "tick":

            symbol = payload.get("symbol")

            if not isinstance(symbol, str) or not symbol.strip():
                raise LiveStreamError(
                    "Tick event has no valid symbol."
                )

            return {
                "type": "tick",
                "symbol": symbol.strip(),
                "price": self._validate_price(
                    payload.get("price")
                ),
                "time": self._validate_timestamp(
                    payload.get("time")
                ),
                "market": market,
                "volume": payload.get("volume", 0),
            }

        return {
            "type": event_type,
            "market": market,
            "data": payload,
        }

    async def connect(
        self,
        symbols: List[str],
        market: str = "OTC",
        params: Optional[Dict[str, Any]] = None,
    ) -> AsyncIterator[Dict[str, Any]]:

        self._validate_configuration()

        normalized_symbols = self._validate_symbols(
            symbols
        )

        market = market.strip().upper()

        if market not in self.VENUES:
            raise LiveStreamError(
                f"Unsupported market: {market}"
            )

        venue = self.VENUES[market]

        query_params = {
            "venue": venue,
            "symbol": ",".join(normalized_symbols),
        }

        if params:
            raise LiveStreamError(
                "Custom query parameters are not supported."
            )

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }

        self.market = market
        self.subscribed_symbols = normalized_symbols

        owns_client = self.http_client is None

        client = self.http_client or httpx.AsyncClient(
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
                self.BASE_URL,
                params=query_params,
                headers=headers,
            ) as response:

                if response.status_code != 200:

                    body = await response.aread()

                    raise LiveStreamError(
                        f"OTCharts stream returned HTTP "
                        f"{response.status_code}: "
                        f"{body[:300].decode(errors='replace')}"
                    )

                content_type = response.headers.get(
                    "content-type", ""
                ).lower()

                if "text/event-stream" not in content_type:
                    raise LiveStreamError(
                        "Provider did not return an SSE stream."
                    )

                event_type = "message"
                data_lines = []

                self.connected = True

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

                            event = self._normalize_event(
                                event_type,
                                payload,
                                market,
                            )

                            if event["type"] == "connected":

                                actual_symbols = (
                                    payload.get("symbols", [])
                                )

                                self.subscribed_symbols = (
                                    actual_symbols
                                )

                            yield event

                        event_type = "message"
                        data_lines = []

                        continue

                    if line.startswith(":"):
                        continue

                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                        continue

                    if line.startswith("data:"):
                        data_lines.append(
                            line[5:].strip()
                        )

                if data_lines:

                    try:
                        payload = json.loads(
                            "\n".join(data_lines)
                        )

                    except json.JSONDecodeError as exc:
                        raise LiveStreamError(
                            "Provider sent invalid final JSON."
                        ) from exc

                    yield self._normalize_event(
                        event_type,
                        payload,
                        market,
                    )

        except httpx.HTTPError as exc:

            logger.exception(
                "OTCharts streaming connection failed."
            )

            raise LiveStreamError(
                "Could not maintain OTCharts connection."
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