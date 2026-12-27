import asyncio
import json
import logging
import os

from datetime import datetime, timezone

import httpx


logger = logging.getLogger("SPECTRA.STREAM")


class StreamError(Exception):
    pass


class MarketStream:

    BASE_URL = "https://otcharts.com/v1/stream"

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    def __init__(self):

        self.api_key = os.getenv(
            "OTCHARTS_API_KEY", ""
        )

        self.running = False

        self.connected_symbols = set()
        self.closed_symbols = set()

        self.reconnect_delay = 3
        self.max_reconnect_delay = 60

    def headers(self):

        if not self.api_key:
            raise StreamError(
                "OTCHARTS_API_KEY is missing."
            )

        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }

    async def connect(self, symbols, market="OTC"):

        venue = self.VENUES.get(market.upper())

        if not venue:
            raise StreamError("Unsupported market.")

        if not symbols:
            raise StreamError("No symbols provided.")

        if len(symbols) != len(set(symbols)):
            raise StreamError("Duplicate symbols.")

        self.running = True
        delay = self.reconnect_delay

        params = {
            "venue": venue,
            "symbol": ",".join(symbols),
        }

        timeout = httpx.Timeout(
            connect=15,
            read=None,
            write=15,
            pool=15,
        )

        while self.running:

            try:

                async with httpx.AsyncClient(
                    timeout=timeout
                ) as client:

                    async with client.stream(
                        "GET",
                        self.BASE_URL,
                        params=params,
                        headers=self.headers(),
                    ) as response:

                        response.raise_for_status()

                        logger.info(
                            "Stream connection established: %s",
                            venue,
                        )

                        event = "message"
                        data_lines = []

                        async for line in response.aiter_lines():

                            if not self.running:
                                break

                            if not line:

                                if data_lines:

                                    payload = "\n".join(
                                        data_lines
                                    )

                                    await self._handle_event(
                                        event,
                                        payload,
                                    )

                                event = "message"
                                data_lines = []
                                continue

                            if line.startswith(":"):
                                continue

                            if line.startswith("event:"):
                                event = line[6:].strip()

                            elif line.startswith("data:"):
                                data_lines.append(
                                    line[5:].strip()
                                )

                if not self.running:
                    break

                raise StreamError(
                    "Market stream ended unexpectedly."
                )

            except asyncio.CancelledError:
                raise

            except Exception as exc:

                logger.error(
                    "Stream error: %s. Reconnecting in %s seconds.",
                    exc,
                    delay,
                )

                self.connected_symbols.clear()

                await asyncio.sleep(delay)

                delay = min(
                    delay * 2,
                    self.max_reconnect_delay,
                )

    async def _handle_event(self, event, payload):

        try:
            message = json.loads(payload)

        except json.JSONDecodeError:

            logger.error("Invalid SSE JSON.")
            return

        if event == "connected":

            symbols = message.get("symbols", [])

            self.connected_symbols = set(symbols)

            logger.info(
                "Subscribed instruments: %s",
                symbols,
            )

        elif event == "tick":

            symbol = message.get("symbol")
            price = message.get("price")
            timestamp = message.get("time")

            if not symbol or price is None or timestamp is None:
                return

            try:
                price = float(price)
                timestamp = int(timestamp)

                if price <= 0:
                    return

            except (TypeError, ValueError):
                return

            tick = {
                "symbol": symbol,
                "price": price,
                "timestamp": timestamp,
                "received_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "event": "tick",
            }

            await self.on_tick(tick)

        elif event == "closed":

            symbols = message.get("closed", [])

            self.closed_symbols.update(symbols)

            logger.warning(
                "Broker-closed instruments: %s",
                symbols,
            )

        elif event == "dropped":

            logger.warning(
                "Dropped instruments: %s",
                message.get("dropped", []),
            )

        elif event == "replaced":

            logger.warning(
                "Stream replaced: %s",
                message,
            )

        elif event == "unavailable":

            logger.warning(
                "Market feed temporarily unavailable."
            )

        else:

            logger.info(
                "Stream event %s: %s",
                event,
                message,
            )

    async def on_tick(self, tick):

        logger.info(
            "PRICE | %s | %s",
            tick["symbol"],
            tick["price"],
        )

        # Future integration:
        # 1. Store tick.
        # 2. Update candle builder.
        # 3. Notify analysis engine.

    def stop(self):

        self.running = False
        logger.info("Stopping market stream.")