"""
SPECTRA-AI Generic Server-Sent Events (SSE) Market Stream.

This module provides a provider-neutral SSE transport.

IMPORTANT:
- It does not assume that Pocket Option provides a public SSE API.
- It does not assume that OTCharts supports a particular stream endpoint.
- The stream URL and authentication must come from a verified provider.
- This module only receives and normalizes market events.
- It does not place trades.
"""

import json
import logging
import math
import os

from collections.abc import AsyncIterator
from typing import Any, Optional

import httpx


logger = logging.getLogger("SPECTRA.STREAM")


class LiveStreamError(Exception):
    """Raised when the live market stream fails."""


class LiveMarketStream:
    """
    Generic asynchronous SSE market stream client.

    Expected normalized tick structure:

    {
        "event": "tick",
        "symbol": "EURUSD",
        "market": "NORMAL",
        "price": 1.08500,
        "time": 1700000000,
        "raw": {...}
    }

    Provider-specific event schemas may require adaptation.
    """

    VALID_MARKETS = {"NORMAL", "OTC"}

    def __init__(
        self,
        stream_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 15.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        self.stream_url = (
            stream_url
            or os.getenv("SPECTRA_STREAM_URL", "").strip()
        )

        self.api_key = (
            api_key
            or os.getenv("SPECTRA_STREAM_API_KEY", "").strip()
        )

        if isinstance(timeout, bool) or not isinstance(
            timeout, (int, float)
        ):
            raise ValueError("Timeout must be numeric.")

        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be positive and finite.")

        self.timeout = float(timeout)
        self.http_client = http_client

        if self.stream_url:
            if not self.stream_url.startswith(("https://", "http://")):
                raise ValueError("Stream URL must use HTTP or HTTPS.")

    @staticmethod
    def _normalize_market(market: str) -> str:
        if not isinstance(market, str):
            raise ValueError("Market must be a string.")

        normalized = market.strip().upper()

        if normalized not in LiveMarketStream.VALID_MARKETS:
            raise ValueError(
                "Market must be NORMAL or OTC."
            )

        return normalized

    @staticmethod
    def _normalize_symbols(symbols: list[str]) -> list[str]:
        if not isinstance(symbols, list) or not symbols:
            raise ValueError("At least one symbol is required.")

        normalized = []

        for symbol in symbols:
            if not isinstance(symbol, str):
                raise ValueError("Every symbol must be a string.")

            symbol = symbol.strip().upper()

            if not symbol:
                raise ValueError("Symbol cannot be empty.")

            if symbol not in normalized:
                normalized.append(symbol)

        return normalized

    @staticmethod
    def _extract_timestamp(data: dict[str, Any]) -> Any:
        for key in ("time", "timestamp", "ts"):
            if key in data:
                return data[key]

        return None

    @staticmethod
    def _validate_timestamp(value: Any) -> int | float:
        if isinstance(value, bool) or not isinstance(
            value, (int, float)
        ):
            raise LiveStreamError(
                "Tick timestamp must be numeric."
            )

        if not math.isfinite(value) or value <= 0:
            raise LiveStreamError(
                "Tick timestamp must be positive and finite."
            )

        return value

    @staticmethod
    def _validate_price(value: Any) -> float:
        if isinstance(value, bool):
            raise LiveStreamError("Tick price is invalid.")

        try:
            price = float(value)
        except (TypeError, ValueError):
            raise LiveStreamError(
                "Tick price must be numeric."
            )

        if not math.isfinite(price) or price <= 0:
            raise LiveStreamError(
                "Tick price must be positive and finite."
            )

        return price

    def _normalize_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        requested_market: str,
        allowed_symbols: set[str],
    ) -> dict[str, Any]:

        event_type = (
            event_name
            or payload.get("event")
            or payload.get("type")
            or "message"
        )

        event_type = str(event_type).strip().lower()

        symbol = payload.get(
            "symbol",
            payload.get("asset", payload.get("ticker")),
        )

        is_tick = (
            event_type == "tick"
            or (
                symbol is not None
                and "price" in payload
                and self._extract_timestamp(payload) is not None
            )
        )

        if not is_tick:
            return {
                "event": event_type,
                "market": requested_market,
                "raw": payload,
            }

        if not isinstance(symbol, str):
            raise LiveStreamError(
                "Tick event has an invalid symbol."
            )

        symbol = symbol.strip().upper()

        if symbol not in allowed_symbols:
            raise LiveStreamError(
                f"Unexpected symbol in stream: {symbol}"
            )

        price = self._validate_price(payload.get("price"))

        timestamp = self._validate_timestamp(
            self._extract_timestamp(payload)
        )

        event_market = payload.get("market", requested_market)

        if not isinstance(event_market, str):
            raise LiveStreamError(
                "Tick market must be a string."
            )

        event_market = self._normalize_market(event_market)

        if event_market != requested_market:
            raise LiveStreamError(
                "Tick market does not match requested market."
            )

        return {
            "event": "tick",
            "symbol": symbol,
            "market": event_market,
            "price": price,
            "time": timestamp,
            "raw": payload,
        }

    async def connect(
        self,
        symbols: list[str],
        market: str = "NORMAL",
        params: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Connect to an SSE endpoint and yield normalized events.

        `params` must match the verified provider's query parameter
        requirements. The default parameters are generic and may
        need adaptation for a particular provider.
        """

        if not self.stream_url:
            raise LiveStreamError(
                "SPECTRA_STREAM_URL is not configured."
            )

        normalized_symbols = self._normalize_symbols(symbols)
        normalized_market = self._normalize_market(market)

        request_params = (
            dict(params)
            if params is not None
            else {
                "symbols": ",".join(normalized_symbols),
                "market": normalized_market,
            }
        )

        if not isinstance(request_params, dict):
            raise ValueError("Stream parameters must be a dictionary.")

        headers = {
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            "User-Agent": "SPECTRA-AI/1.0",
        }

        if self.api_key:
            headers["Authorization"] = (
                f"Bearer {self.api_key}"
            )

        owns_client = self.http_client is None

        client = self.http_client

        if owns_client:
            timeout = httpx.Timeout(
                connect=self.timeout,
                read=None,
                write=self.timeout,
                pool=self.timeout,
            )

            client = httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
            )

        try:
            async with client.stream(
                "GET",
                self.stream_url,
                params=request_params,
                headers=headers,
            ) as response:

                response.raise_for_status()

                content_type = response.headers.get(
                    "content-type", ""
                ).lower()

                if "text/event-stream" not in content_type:
                    raise LiveStreamError(
                        "Provider did not return an SSE response."
                    )

                logger.info(
                    "Connected to configured market stream."
                )

                current_event = "message"
                data_lines = []

                async for line in response.aiter_lines():

                    if line == "":
                        if data_lines:
                            raw_data = "\n".join(data_lines)

                            try:
                                payload = json.loads(raw_data)
                            except json.JSONDecodeError as exc:
                                raise LiveStreamError(
                                    "Stream returned invalid JSON."
                                ) from exc

                            if not isinstance(payload, dict):
                                raise LiveStreamError(
                                    "Stream event must contain a JSON object."
                                )

                            normalized = self._normalize_event(
                                event_name=current_event,
                                payload=payload,
                                requested_market=normalized_market,
                                allowed_symbols=set(normalized_symbols),
                            )

                            yield normalized

                        current_event = "message"
                        data_lines = []
                        continue

                    if line.startswith(":"):
                        # SSE comment / keepalive.
                        continue

                    field, separator, value = line.partition(":")

                    if not separator:
                        value = ""

                    elif value.startswith(" "):
                        value = value[1:]

                    if field == "event":
                        current_event = value.strip() or "message"

                    elif field == "data":
                        data_lines.append(value)

                    elif field in ("id", "retry"):
                        # These fields are not needed for tick normalization.
                        continue

                # Process a final event even if the connection closes
                # without sending its final blank line.
                if data_lines:
                    try:
                        payload = json.loads("\n".join(data_lines))
                    except json.JSONDecodeError as exc:
                        raise LiveStreamError(
                            "Final stream event contains invalid JSON."
                        ) from exc

                    if not isinstance(payload, dict):
                        raise LiveStreamError(
                            "Final stream event must be a JSON object."
                        )

                    yield self._normalize_event(
                        event_name=current_event,
                        payload=payload,
                        requested_market=normalized_market,
                        allowed_symbols=set(normalized_symbols),
                    )

        except httpx.HTTPStatusError as exc:
            logger.exception("Market stream HTTP error.")

            raise LiveStreamError(
                f"Market stream returned HTTP {exc.response.status_code}."
            ) from exc

        except httpx.RequestError as exc:
            logger.exception("Market stream connection failed.")

            raise LiveStreamError(
                "Unable to connect to the market stream."
            ) from exc

        except LiveStreamError:
            raise

        except Exception as exc:
            logger.exception("Unexpected market stream error.")

            raise LiveStreamError(
                "Unexpected market stream failure."
            ) from exc

        finally:
            if owns_client and client is not None:
                await client.aclose()