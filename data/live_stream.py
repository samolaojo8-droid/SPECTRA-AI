import json
import logging
import math
import os

from urllib.parse import urlparse

import httpx


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    pass


class LiveMarketStream:

    DEFAULT_STREAM_URL = (
        "https://otcharts.com/v1/stream"
    )

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    def __init__(
        self,
        stream_url=None,
        api_key=None,
        timeout=30,
        http_client=None,
    ):
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError(
                "timeout must be a positive finite number"
            )

        self.stream_url = (
            stream_url
            if stream_url is not None
            else os.getenv(
                "SPECTRA_STREAM_URL",
                self.DEFAULT_STREAM_URL,
            )
        )

        self.api_key = (
            api_key
            if api_key is not None
            else os.getenv("OTCHARTS_API_KEY")
        )

        self.timeout = float(timeout)
        self.http_client = http_client

        if self.stream_url:
            parsed = urlparse(self.stream_url)

            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
            ):
                raise ValueError(
                    "stream_url must be a valid HTTP or HTTPS URL"
                )

    @staticmethod
    def _normalize_market(market):
        if not isinstance(market, str):
            raise ValueError(
                "market must be OTC or NORMAL"
            )

        normalized = market.strip().upper()

        if normalized not in (
            "OTC",
            "NORMAL",
        ):
            raise ValueError(
                "market must be OTC or NORMAL"
            )

        return normalized

    @staticmethod
    def _normalize_symbols(symbols):
        if (
            not isinstance(symbols, (list, tuple, set))
            or not symbols
        ):
            raise ValueError(
                "symbols must be a non-empty collection"
            )

        normalized = []

        for symbol in symbols:
            if (
                not isinstance(symbol, str)
                or not symbol.strip()
            ):
                raise ValueError(
                    "Every symbol must be a non-empty string"
                )

            value = symbol.strip().upper()

            if value not in normalized:
                normalized.append(value)

        if not normalized:
            raise ValueError(
                "At least one valid symbol is required"
            )

        return normalized

    @staticmethod
    def _validate_price(price):
        if isinstance(price, bool):
            raise LiveStreamError(
                "Invalid tick price"
            )

        try:
            value = float(price)
        except (TypeError, ValueError):
            raise LiveStreamError(
                "Invalid tick price"
            )

        if (
            not math.isfinite(value)
            or value <= 0
        ):
            raise LiveStreamError(
                "Invalid tick price"
            )

        return value

    @staticmethod
    def _validate_timestamp(timestamp):
        if (
            isinstance(timestamp, bool)
            or not isinstance(timestamp, int)
            or timestamp <= 0
        ):
            raise LiveStreamError(
                "Invalid tick timestamp"
            )

        return timestamp

    def _normalize_event(
        self,
        event_name,
        payload,
        requested_market,
        allowed_symbols,
    ):
        if not isinstance(payload, dict):
            raise LiveStreamError(
                "SSE payload must be a JSON object"
            )

        event_type = (
            event_name or "message"
        ).strip().lower()

        if event_type not in (
            "tick",
            "message",
        ):
            return {
                "event": event_type,
                "market": requested_market,
                "raw": payload,
            }

        symbol = (
            payload.get("symbol")
            or payload.get("asset")
        )

        if not isinstance(symbol, str) or not symbol.strip():
            raise LiveStreamError(
                "Tick event is missing a valid symbol"
            )

        symbol = symbol.strip().upper()

        if symbol not in allowed_symbols:
            raise LiveStreamError(
                f"Unexpected symbol: {symbol}"
            )

        incoming_market = payload.get("market")

        if incoming_market is not None:
            incoming_market = self._normalize_market(
                incoming_market
            )

            if incoming_market != requested_market:
                raise LiveStreamError(
                    "Incoming market does not match requested market"
                )

        price = self._validate_price(
            payload.get("price")
        )

        timestamp = self._validate_timestamp(
            payload.get("time", payload.get("timestamp"))
        )

        return {
            "event": "tick",
            "market": requested_market,
            "symbol": symbol,
            "price": price,
            "time": timestamp,
        }

    @staticmethod
    def _is_otcharts_endpoint(stream_url):
        parsed = urlparse(stream_url)

        return (
            parsed.hostname is not None
            and parsed.hostname.lower()
            in (
                "otcharts.com",
                "www.otcharts.com",
            )
        )

    def _build_query_params(
        self,
        symbols,
        market,
        params=None,
    ):
        if self._is_otcharts_endpoint(
            self.stream_url
        ):
            query_params = {
                "venue": self.VENUES[market],
                "symbol": ",".join(symbols),
            }
        else:
            query_params = {
                "symbols": ",".join(symbols),
                "market": market,
            }

        if params is not None:
            if not isinstance(params, dict):
                raise ValueError(
                    "params must be a dictionary"
                )

            query_params.update(params)

        return query_params

    async def connect(
        self,
        symbols,
        market="NORMAL",
        params=None,
    ):
        if not self.stream_url:
            raise LiveStreamError(
                "SPECTRA_STREAM_URL is not configured"
            )

        if not self.api_key:
            raise LiveStreamError(
                "OTCHARTS_API_KEY is not configured"
            )

        normalized_market = self._normalize_market(
            market
        )

        normalized_symbols = self._normalize_symbols(
            symbols
        )

        allowed_symbols = set(
            normalized_symbols
        )

        query_params = self._build_query_params(
            normalized_symbols,
            normalized_market,
            params,
        )

        headers = {
            "Authorization": (
                f"Bearer {self.api_key}"
            ),
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }

        owns_client = self.http_client is None

        client = self.http_client

        if owns_client:
            client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    self.timeout,
                    connect=self.timeout,
                ),
                follow_redirects=False,
            )

        event_name = None
        data_lines = []

        try:
            async with client.stream(
                "GET",
                self.stream_url,
                params=query_params,
                headers=headers,
            ) as response:

                if response.status_code != 200:
                    body = await response.aread()

                    body_text = body.decode(
                        "utf-8",
                        errors="replace",
                    )

                    raise LiveStreamError(
                        f"Stream HTTP {response.status_code}: "
                        f"{body_text[:500]}"
                    )

                content_type = response.headers.get(
                    "content-type",
                    "",
                ).lower()

                if "text/event-stream" not in content_type:
                    raise LiveStreamError(
                        "Provider did not return an SSE response"
                    )

                async for line in response.aiter_lines():

                    if line == "":
                        if data_lines:
                            raw_data = "\n".join(
                                data_lines
                            )

                            try:
                                payload = json.loads(
                                    raw_data
                                )
                            except json.JSONDecodeError as exc:
                                raise LiveStreamError(
                                    "Stream returned invalid JSON"
                                ) from exc

                            if not isinstance(payload, dict):
                                raise LiveStreamError(
                                    "Stream payload must be a JSON object"
                                )

                            event = self._normalize_event(
                                event_name=event_name,
                                payload=payload,
                                requested_market=normalized_market,
                                allowed_symbols=allowed_symbols,
                            )

                            yield event

                        event_name = None
                        data_lines = []
                        continue

                    if line.startswith(":"):
                        continue

                    if line.startswith("event:"):
                        event_name = line[
                            len("event:"):
                        ].strip()

                    elif line.startswith("data:"):
                        data_lines.append(
                            line[len("data:"):].strip()
                        )

                # Process a final event even when the
                # provider does not terminate it with
                # a blank line.

                if data_lines:
                    raw_data = "\n".join(
                        data_lines
                    )

                    try:
                        payload = json.loads(
                            raw_data
                        )
                    except json.JSONDecodeError as exc:
                        raise LiveStreamError(
                            "Stream returned invalid JSON"
                        ) from exc

                    if not isinstance(payload, dict):
                        raise LiveStreamError(
                            "Stream payload must be a JSON object"
                        )

                    event = self._normalize_event(
                        event_name=event_name,
                        payload=payload,
                        requested_market=normalized_market,
                        allowed_symbols=allowed_symbols,
                    )

                    yield event

        except LiveStreamError:
            raise

        except httpx.ConnectError as exc:
            raise LiveStreamError(
                f"Unable to connect to market stream: {exc}"
            ) from exc

        except httpx.TimeoutException as exc:
            raise LiveStreamError(
                f"Market stream connection timed out: {exc}"
            ) from exc

        except httpx.HTTPError as exc:
            raise LiveStreamError(
                f"Market stream HTTP error: {exc}"
            ) from exc

        except Exception as exc:
            raise LiveStreamError(
                f"Unexpected market stream error: {exc}"
            ) from exc

        finally:
            if owns_client and client is not None:
                await client.aclose()