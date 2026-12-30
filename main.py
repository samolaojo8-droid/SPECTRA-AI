import logging
import os

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

from config import config
from engine.analysis_pipeline import AnalysisPipeline
from data.market_data import MarketDataError

from data.live_stream import LiveMarketStream\nfrom data.pocket_option_live_stream import PocketOptionLiveStream
from data.stream_coordinator import StreamCoordinator
from data.persistent_stream import PersistentStream
from database.candle_repository import CandleRepository
from services.market_data_service import MarketDataService


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
)

logger = logging.getLogger("SPECTRA-AI")


# ============================================================
# CONFIGURATION
# ============================================================

DEFAULT_MARKET = os.getenv(
    "DEFAULT_MARKET",
    "OTC",
).strip().upper()

DEFAULT_SYMBOL = os.getenv(
    "DEFAULT_SYMBOL",
    "EURUSD_OTC" if DEFAULT_MARKET == "OTC" else "EURUSD",
).strip().upper()

NORMAL_SYMBOL = os.getenv(
    "NORMAL_SYMBOL",
    "EURUSD",
).strip().upper()

OTC_DISPLAY_SYMBOL = os.getenv(
    "OTC_DISPLAY_SYMBOL",
    "EURUSD-OTC",
).strip().upper()

OTC_PROVIDER_SYMBOL = os.getenv(
    "OTC_PROVIDER_SYMBOL",
    "EURUSD_OTC",
).strip().upper()

DEFAULT_TIMEFRAME = config.DEFAULT_TIMEFRAME
DEFAULT_EXPIRATION = config.DEFAULT_EXPIRATION


# ============================================================
# WELCOME MESSAGE
# ============================================================

WELCOME_MESSAGE = """
🟣 SPECTRA AI

Binary Market Intelligence System

Welcome to SPECTRA.

Your personal market analysis assistant.

Select an option below to continue.
"""


# ============================================================
# MAIN MENU
# ============================================================

def main_menu():

    keyboard = [
        [
            InlineKeyboardButton(
                "🚀 START ANALYSIS",
                callback_data="analyze",
            )
        ],
        [
            InlineKeyboardButton(
                "📊 MARKET OVERVIEW",
                callback_data="market",
            ),
            InlineKeyboardButton(
                "📈 SIGNAL HISTORY",
                callback_data="history",
            ),
        ],
        [
            InlineKeyboardButton(
                "⚙️ SETTINGS",
                callback_data="settings",
            )
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


# ============================================================
# TIMEFRAME DISPLAY
# ============================================================

def display_timeframe(timeframe):

    normalized = str(timeframe).strip().lower()

    known_timeframes = {
        "1m": "1 minute",
        "5m": "5 minutes",
        "15m": "15 minutes",
        "30m": "30 minutes",
        "1h": "1 hour",
        "4h": "4 hours",
        "1d": "1 day",
    }

    return known_timeframes.get(
        normalized,
        str(timeframe),
    )


# ============================================================
# START COMMAND
# ============================================================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    await update.message.reply_text(
        WELCOME_MESSAGE,
        reply_markup=main_menu(),
    )


# ============================================================
# HELP COMMAND
# ============================================================

async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    message = """
SPECTRA AI — HELP

/start - Open the main menu
/help - Display help information

START ANALYSIS:

Requests market data and evaluates
the configured trading strategy.

Signals are research outputs only.

No automated trades are executed.
"""

    await update.message.reply_text(message)


# ============================================================
# ANALYSIS ENGINE
# ============================================================

async def run_analysis():

    pipeline = AnalysisPipeline()

    return await pipeline.analyze(
        symbol=DEFAULT_SYMBOL,
        market=DEFAULT_MARKET,
        timeframe=DEFAULT_TIMEFRAME,
        limit=300,
    )


# ============================================================
# ANALYSIS FORMATTER
# ============================================================

def format_analysis(result):

    if result.get("status") == "REJECTED":

        return f"""
🚫 SPECTRA ANALYSIS REJECTED

Asset: {result.get("symbol")}
Market: {result.get("market")}

Signal: NO TRADE

Reason:
{result.get("reason")}

Candles analyzed: {result.get("candles_analyzed", 0)}

No signal was issued because
market data failed validation.

Execution: READ-ONLY
"""

    indicators = result.get("indicators", {})
    strategy = result.get("strategy", {})

    reasons = strategy.get("reasons", [])

    reasons_text = (
        "\n".join(
            f"• {reason}"
            for reason in reasons
        )
        if reasons
        else "No qualifying reasons available."
    )

    signal = result.get("signal", "WAIT")

    signal_display = {
        "BUY": "🟢 BUY",
        "SELL": "🔴 SELL",
    }.get(
        signal,
        "🟡 WAIT",
    )

    qualification = (
        "QUALIFIED"
        if result.get("qualified")
        else "NOT QUALIFIED"
    )

    return f"""
🟣 SPECTRA AI ANALYSIS

Asset: {result.get("symbol")}
Market: {result.get("market")}

Timeframe: {result.get("timeframe")}
Expiration reference: {DEFAULT_EXPIRATION}

━━━━━━━━━━━━━━━━━━

SIGNAL: {signal_display}

Confidence score: {result.get("score", 0)}/100

Qualification: {qualification}

━━━━━━━━━━━━━━━━━━

TECHNICAL INDICATORS

Price: {indicators.get("price")}
EMA 20: {indicators.get("ema20")}
EMA 50: {indicators.get("ema50")}
RSI 14: {indicators.get("rsi")}

Trend: {indicators.get("trend")}

━━━━━━━━━━━━━━━━━━

STRATEGY REASONS

{reasons_text}

━━━━━━━━━━━━━━━━━━

Candles analyzed: {result.get("candles_analyzed", 0)}

Execution: MANUAL ONLY

⚠️ Research output, not a guarantee
of future price movement.
"""


# ============================================================
# CALLBACK HANDLER
# ============================================================

async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    query = update.callback_query

    await query.answer()

    # --------------------------------------------------------
    # ANALYZE
    # --------------------------------------------------------

    if query.data == "analyze":

        processing_message = await query.message.reply_text(
            f"""
🔍 MARKET ANALYSIS

Asset: {DEFAULT_SYMBOL}
Market: {DEFAULT_MARKET}

Retrieving reliable market data...

SPECTRA is validating market candles
before evaluating the configured strategy.

Please wait.

Execution: READ-ONLY
""",
            reply_markup=main_menu(),
        )

        try:

            result = await run_analysis()

            await processing_message.edit_text(
                format_analysis(result),
                reply_markup=main_menu(),
            )

            logger.info(
                "Analysis completed. Symbol=%s Market=%s "
                "Signal=%s Score=%s Qualified=%s",
                result.get("symbol"),
                result.get("market"),
                result.get("signal"),
                result.get("score"),
                result.get("qualified"),
            )

        except MarketDataError as exc:

            logger.exception(
                "Market analysis failed."
            )

            await processing_message.edit_text(
                f"""
🚫 ANALYSIS FAILED

Asset: {DEFAULT_SYMBOL}
Market: {DEFAULT_MARKET}

SPECTRA could not validate the
market data required for analysis.

Reason:
{str(exc)}

No signal was issued.

Execution: READ-ONLY
""",
                reply_markup=main_menu(),
            )

        except Exception:

            logger.exception(
                "Unexpected Telegram analysis error."
            )

            await processing_message.edit_text(
                """
🚫 ANALYSIS ERROR

An unexpected error occurred while
processing the analysis.

No signal was issued.

Check the application logs.

Execution: READ-ONLY
""",
                reply_markup=main_menu(),
            )

    # --------------------------------------------------------
    # MARKET OVERVIEW
    # --------------------------------------------------------

    elif query.data == "market":

        normal_status = (
            "Enabled"
            if config.NORMAL_MARKET_ENABLED
            else "Disabled"
        )

        otc_status = (
            "Enabled"
            if config.OTC_MARKET_ENABLED
            else "Disabled"
        )

        message = f"""
📊 MARKET OVERVIEW

Normal markets

Asset: {NORMAL_SYMBOL}
Status: {normal_status}

━━━━━━━━━━━━━━━━━━

OTC markets

Asset: {OTC_DISPLAY_SYMBOL}
Provider symbol: {OTC_PROVIDER_SYMBOL}
Status: {otc_status}

━━━━━━━━━━━━━━━━━━

Timeframe: {display_timeframe(DEFAULT_TIMEFRAME)}

Data providers:\nNORMAL: OTCHARTS (if enabled)\nOTC: POCKET OPTION DEMO

OTC provider symbol remains subject
to live subscription verification.

Execution: READ-ONLY
"""

        await query.message.reply_text(
            message,
            reply_markup=main_menu(),
        )

    # --------------------------------------------------------
    # SIGNAL HISTORY
    # --------------------------------------------------------

    elif query.data == "history":

        message = """
📈 SIGNAL HISTORY

No validated signals are available.

Signal history storage has not yet
been connected.
"""

        await query.message.reply_text(
            message,
            reply_markup=main_menu(),
        )

    # --------------------------------------------------------
    # SETTINGS
    # --------------------------------------------------------

    elif query.data == "settings":

        message = f"""
⚙️ SPECTRA SETTINGS

Default asset: {DEFAULT_SYMBOL}

Default market: {DEFAULT_MARKET}

NORMAL asset: {NORMAL_SYMBOL}

OTC asset: {OTC_DISPLAY_SYMBOL}

Timeframe: {display_timeframe(DEFAULT_TIMEFRAME)}

Expiration: {DEFAULT_EXPIRATION}

Execution: Manual only

Analysis: Research mode
"""

        await query.message.reply_text(
            message,
            reply_markup=main_menu(),
        )

    # --------------------------------------------------------
    # UNKNOWN CALLBACK
    # --------------------------------------------------------

    else:

        await query.message.reply_text(
            "Unknown command.",
            reply_markup=main_menu(),
        )


# ============================================================
# MARKET STREAM FACTORY
# ============================================================

def create_market_stream(
    repository,
    market,
    symbol,
):

    live_stream = (\n        PocketOptionLiveStream()\n        if str(market).strip().upper() == "OTC"\n        else LiveMarketStream()\n    )

    coordinator = StreamCoordinator(
        stream=live_stream,
        market=market,
        timeframe=DEFAULT_TIMEFRAME,
    )

    persistent_stream = PersistentStream(
        coordinator=coordinator,
        repository=repository,
        symbols=[symbol],
    )

    logger.info(
        "Created %s market stream for %s",
        market,
        symbol,
    )

    return persistent_stream


# ============================================================
# BOT INITIALIZATION
# ============================================================

async def post_init(application: Application):

    bot_info = await application.bot.get_me()

    logger.info(
        "SPECTRA AI started successfully: @%s",
        bot_info.username,
    )

    repository = None

    try:

        if (
            not config.NORMAL_MARKET_ENABLED
            and not config.OTC_MARKET_ENABLED
        ):

            raise RuntimeError(
                "Both NORMAL and OTC markets are disabled."
            )

        repository = CandleRepository()

        persistent_streams = []

        # NORMAL MARKET

        if config.NORMAL_MARKET_ENABLED:

            persistent_streams.append(
                create_market_stream(
                    repository=repository,
                    market="NORMAL",
                    symbol=NORMAL_SYMBOL,
                )
            )

        # OTC MARKET

        if config.OTC_MARKET_ENABLED:

            logger.warning(
                "OTC provider symbol %s is provisional.",
                OTC_PROVIDER_SYMBOL,
            )

            persistent_streams.append(
                create_market_stream(
                    repository=repository,
                    market="OTC",
                    symbol=OTC_PROVIDER_SYMBOL,
                )
            )

        market_data_service = MarketDataService(
            persistent_streams=persistent_streams,
        )

        application.bot_data[
            "market_data_service"
        ] = market_data_service

        status = await market_data_service.start()

        logger.info(
            "Market data service initialized: %s",
            status,
        )

    except Exception:

        logger.exception(
            "Unable to initialize live market data service."
        )

        application.bot_data[
            "market_data_service"
        ] = None

        if repository is not None:

            try:
                repository.close()

            except Exception:

                logger.exception(
                    "Failed to close market repository."
                )


# ============================================================
# BOT SHUTDOWN
# ============================================================

async def post_shutdown(application: Application):

    market_data_service = application.bot_data.get(
        "market_data_service"
    )

    if market_data_service is None:

        logger.info(
            "No market data service requires shutdown."
        )

        return

    try:

        await market_data_service.stop()

        market_data_service.close()

        logger.info(
            "Market data service shut down successfully."
        )

    except Exception:

        logger.exception(
            "Error while shutting down market data service."
        )


# ============================================================
# APPLICATION
# ============================================================

def run():

    if not config.TELEGRAM_BOT_TOKEN:

        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing."
        )

    application = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        CallbackQueryHandler(button_handler)
    )

    logger.info("Starting SPECTRA AI...")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    run()