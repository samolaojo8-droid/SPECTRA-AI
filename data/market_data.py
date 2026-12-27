import os
import math
import logging

from datetime import datetime, timezone
from numbers import Real

import httpx


logger = logging.getLogger("SPECTRA.DATA")


# ============================================================
# MARKET DATA ERROR
# ============================================================

class MarketDataError(Exception):
    """Raised when market data cannot be retrieved or validated."""
    pass


# ============================================================
# MARKET DATA CLIENT
# ============================================================

class MarketDataClient:

    BASE_URL = "https://otcharts.com/v1"

    PROVIDER = "OTCHARTS"

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
    }

    MIN_CANDLES = 60
    MAX_CANDLES = 5000

    REQUEST_TIMEOUT = 15.0

    # ========================================================
    # INITIALIZATION
    # ========================================================

    def __init__(
        self,
        api_key=None,
        timeout=None,
    ):

        self.api_key = (
            api_key
            if api_key is not None
            else os.getenv("OTCHARTS_API_KEY", "")
        )

        self.timeout = (
            timeout
            if timeout is not None
            else self.REQUEST_TIMEOUT
        )

        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, Real)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ValueError(
                "Request timeout must be a positive number."
            )

    # ========================================================
    # REQUEST HEADERS
    # ========================================================

    def _headers(self):

        headers = {
            "Accept": "application/json",
            "User-Agent": "SPECTRA-AI/1.0",
        }

        if self.api_key:

            headers["Authorization"] = (
                f"Bearer {self.api_key}"
            )

        return headers

    # ========================================================
    # HTTP REQUEST
    # ========================================================

    async def _get(
        self,
        endpoint,
        params=None,
    ):
        """
        Perform an asynchronous GET request.

        Authentication and endpoint compatibility must
        be verified against the provider before production.
        """

        if not isinstance(endpoint, str) or not endpoint:

            raise MarketDataError(
                "Invalid market data endpoint."
            )

        url = (
            f"{self.BASE_URL.rstrip('/')}/"
            f"{endpoint.lstrip('/')}"
        )

        try:

            async with httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=False,
            ) as client:

                response = await client.get(
                    url,
                    params=params,
                    headers=self._headers(),
                )

                response.raise_for_status()

                try:

                    data = response.json()

                except ValueError as exc:

                    raise MarketDataError(
                        "Provider returned invalid JSON."
                    ) from exc

                if not isinstance(data, dict):

                    raise MarketDataError(
                        "Provider returned an invalid response."
                    )

                return data

        except httpx.TimeoutException as exc:

            logger.warning(
                "Market data request timed out: %s",
                endpoint,
            )

            raise MarketDataError(
                "Market data provider request timed out."
            ) from exc

        except httpx.HTTPStatusError as exc:

            status = exc.response.status_code

            logger.error(
                "Provider HTTP error: %s",
                status,
            )

            raise MarketDataError(
                f"Market data provider returned HTTP {status}."
            ) from exc

        except httpx.RequestError as exc:

            logger.exception(
                "Market data connection failed."
            )

            raise MarketDataError(
                "Unable to connect to market data provider."
            ) from exc

        except MarketDataError:

            raise

        except Exception as exc:

            logger.exception(
                "Unexpected market data request failure."
            )

            raise MarketDataError(
                "Unexpected market data request failure."
            ) from exc

    # ========================================================
    # MARKET VALIDATION
    # ========================================================

    @classmethod
    def normalize_market(cls, market):

        if not isinstance(market, str):

            raise MarketDataError(
                "Market must be a string."
            )

        market = market.strip().upper()

        if market not in cls.VENUES:

            raise MarketDataError(
                f"Unsupported market: {market}"
            )

        return market

    # ========================================================
    # TIMEFRAME VALIDATION
    # ========================================================

    @classmethod
    def normalize_timeframe(cls, timeframe):

        if not isinstance(timeframe, str):

            raise MarketDataError(
                "Timeframe must be a string."
            )

        timeframe = timeframe.strip().lower()

        if timeframe not in cls.TIMEFRAMES:

            raise MarketDataError(
                f"Unsupported timeframe: {timeframe}"
            )

        return timeframe

    # ========================================================
    # SYMBOL VALIDATION
    # ========================================================

    @staticmethod
    def normalize_symbol(symbol):

        if not isinstance(symbol, str):

            raise MarketDataError(
                "Symbol must be a string."
            )

        symbol = symbol.strip()

        if not symbol:

            raise MarketDataError(
                "Symbol cannot be empty."
            )

        if len(symbol) > 40:

            raise MarketDataError(
                "Symbol is too long."
            )

        if any(character.isspace() for character in symbol):

            raise MarketDataError(
                "Symbol cannot contain whitespace."
            )

        return symbol

    # ========================================================
    # VENUE RETRIEVAL
    # ========================================================

    async def get_venues(self):

        response = await self._get(
            "venues"
        )

        venues = response.get("venues")

        if not isinstance(venues, list):

            raise MarketDataError(
                "Invalid provider venues response."
            )

        return venues

    # ========================================================
    # SYMBOL RETRIEVAL
    # ========================================================

    async def get_symbols(
        self,
        market="OTC",
    ):

        market = self.normalize_market(market)

        venue = self.VENUES[market]

        response = await self._get(
            "symbols",
            params={
                "venue": venue,
            },
        )

        symbols = response.get("symbols")

        if not isinstance(symbols, list):

            raise MarketDataError(
                "Invalid provider symbols response."
            )

        return symbols

    # ========================================================
    # NUMERIC VALIDATION
    # ========================================================

    @staticmethod
    def _finite_number(value, field):

        if (
            isinstance(value, bool)
            or not isinstance(value, Real)
        ):

            raise MarketDataError(
                f"Invalid numeric candle field: {field}"
            )

        number = float(value)

        if not math.isfinite(number):

            raise MarketDataError(
                f"Non-finite candle value: {field}"
            )

        return number

    # ========================================================
    # TIMESTAMP VALIDATION
    # ========================================================

    @staticmethod
    def _validate_timestamp(value):

        if (
            isinstance(value, bool)
            or not isinstance(value, Real)
        ):

            raise MarketDataError(
                "Candle timestamp must be numeric."
            )

        if not math.isfinite(value):

            raise MarketDataError(
                "Candle timestamp must be finite."
            )

        timestamp = int(value)

        if timestamp <= 0:

            raise MarketDataError(
                "Candle timestamp must be positive."
            )

        # Reject fractional Unix timestamps instead of
        # silently truncating them.
        if timestamp != value:

            raise MarketDataError(
                "Fractional candle timestamps are unsupported."
            )

        return timestamp

    # ========================================================
    # CANDLE VALIDATION
    # ========================================================

    @classmethod
    def _validate_candle(cls, candle):

        if not isinstance(candle, dict):

            raise MarketDataError(
                "Invalid candle format."
            )

        required_fields = (
            "time",
            "open",
            "high",
            "low",
            "close",
        )

        for field in required_fields:

            if field not in candle:

                raise MarketDataError(
                    f"Missing candle field: {field}"
                )

        timestamp = cls._validate_timestamp(
            candle["time"]
        )

        open_price = cls._finite_number(
            candle["open"],
            "open",
        )

        high_price = cls._finite_number(
            candle["high"],
            "high",
        )

        low_price = cls._finite_number(
            candle["low"],
            "low",
        )

        close_price = cls._finite_number(
            candle["close"],
            "close",
        )

        if min(
            open_price,
            high_price,
            low_price,
            close_price,
        ) <= 0:

            raise MarketDataError(
                "Candle prices must be positive."
            )

        if high_price < low_price:

            raise MarketDataError(
                "Candle high cannot be below candle low."
            )

        if high_price < max(
            open_price,
            close_price,
        ):

            raise MarketDataError(
                "Candle high is inconsistent with OHLC prices."
            )

        if low_price > min(
            open_price,
            close_price,
        ):

            raise MarketDataError(
                "Candle low is inconsistent with OHLC prices."
            )

        return {
            "time": timestamp,
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
        }

    # ========================================================
    # CANDLE GAP DETECTION
    # ========================================================

    @staticmethod
    def _detect_gaps(
        candles,
        timeframe_seconds,
    ):
        """
        Count missing candle intervals.

        A gap is reported when adjacent candle timestamps
        are separated by more than the expected interval.
        """

        if len(candles) < 2:

            return 0

        gaps = 0

        for index in range(1, len(candles)):

            previous_time = candles[index - 1]["time"]

            current_time = candles[index]["time"]

            difference = (
                current_time - previous_time
            )

            if difference <= 0:

                raise MarketDataError(
                    "Candle timestamps are not strictly increasing."
                )

            if difference % timeframe_seconds != 0:

                raise MarketDataError(
                    "Candle timestamps are not aligned "
                    "to the requested timeframe."
                )

            if difference > timeframe_seconds:

                missing = (
                    difference // timeframe_seconds
                ) - 1

                gaps += missing

        return gaps

    # ========================================================
    # CANDLE RETRIEVAL
    # ========================================================

    async def get_candles(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
    ):

        # ----------------------------------------------------
        # VALIDATE REQUEST PARAMETERS
        # ----------------------------------------------------

        symbol = self.normalize_symbol(
            symbol
        )

        market = self.normalize_market(
            market
        )

        timeframe = self.normalize_timeframe(
            timeframe
        )

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not self.MIN_CANDLES <= limit <= self.MAX_CANDLES
        ):

            raise MarketDataError(
                f"Candle limit must be between "
                f"{self.MIN_CANDLES} and {self.MAX_CANDLES}."
            )

        venue = self.VENUES[market]

        timeframe_seconds = self.TIMEFRAMES[
            timeframe
        ]

        # ----------------------------------------------------
        # REQUEST CANDLES
        # ----------------------------------------------------

        response = await self._get(
            "candles",
            params={
                "venue": venue,
                "symbol": symbol,
                "tf": timeframe_seconds,
                "limit": limit,
            },
        )

        raw_candles = response.get("candles")

        if not isinstance(raw_candles, list):

            raise MarketDataError(
                "Invalid provider candle response."
            )

        if not raw_candles:

            raise MarketDataError(
                f"No candles returned for {symbol}."
            )

        if len(raw_candles) > limit:

            raise MarketDataError(
                "Provider returned more candles than requested."
            )

        # ----------------------------------------------------
        # VALIDATE EACH CANDLE
        # ----------------------------------------------------

        candles = []

        for raw_candle in raw_candles:

            candle = self._validate_candle(
                raw_candle
            )

            candles.append(candle)

        # ----------------------------------------------------
        # SORT CANDLES
        # ----------------------------------------------------

        candles.sort(
            key=lambda item: item["time"]
        )

        # ----------------------------------------------------
        # REJECT DUPLICATE TIMESTAMPS
        # ----------------------------------------------------

        timestamps = [
            candle["time"]
            for candle in candles
        ]

        if len(timestamps) != len(set(timestamps)):

            raise MarketDataError(
                "Duplicate candle timestamps detected."
            )

        # ----------------------------------------------------
        # VERIFY CHRONOLOGICAL ORDER
        # ----------------------------------------------------

        for index in range(1, len(candles)):

            if (
                candles[index]["time"]
                <= candles[index - 1]["time"]
            ):

                raise MarketDataError(
                    "Candle timestamps are not chronological."
                )

        # ----------------------------------------------------
        # DETECT MISSING CANDLES
        # ----------------------------------------------------

        gaps = self._detect_gaps(
            candles,
            timeframe_seconds,
        )

        if gaps:

            logger.warning(
                "%s has %s missing candle intervals.",
                symbol,
                gaps,
            )

        # ----------------------------------------------------
        # PREPARE RESPONSE
        # ----------------------------------------------------

        result = {
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,

            "candles": candles,

            "count": len(candles),

            "gaps": gaps,

            "provider": self.PROVIDER,

            "retrieved_at": datetime.now(
                timezone.utc
            ).isoformat(),

            # Data retrieval does not automatically
            # authorize a trading signal.
            "signal_ready": False,
        }

        logger.info(
            "Retrieved %s candles for %s (%s). Gaps: %s",
            len(candles),
            symbol,
            market,
            gaps,
        )

        return result