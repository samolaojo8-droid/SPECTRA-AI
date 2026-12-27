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

from data.live_stream import LiveMarketStream
from data.stream_coordinator import StreamCoordinator
from data.persistent_stream import PersistentStream
from database.candle_repository import CandleRepository
from services.market_data_service import MarketDataService


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(
        logging,
        config.LOG_LEVEL.upper(),
        logging.INFO,
    ),
)

logger = logging.getLogger("SPECTRA-AI")


# ============================================================
# CONFIGURATION
# ============================================================

DEFAULT_SYMBOL = os.getenv(
    "DEFAULT_SYMBOL",
    "EURUSD",
)

DEFAULT_MARKET = os.getenv(
    "DEFAULT_MARKET",
    "NORMAL",
).upper()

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

async def run_analysis(query=None):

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

No signal was issued because
market data failed validation.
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

    if signal == "BUY":
        signal_display = "🟢 BUY"

    elif signal == "SELL":
        signal_display = "🔴 SELL"

    else:
        signal_display = "🟡 WAIT"

    return f"""
🟣 SPECTRA AI ANALYSIS

Asset: {result.get("symbol")}
Market: {result.get("market")}

Timeframe: {result.get("timeframe")}
Expiration reference: {DEFAULT_EXPIRATION}

━━━━━━━━━━━━━━━━━━

SIGNAL: {signal_display}

Confidence score: {result.get("score", 0)}/100

Qualification: {
    "QUALIFIED" if result.get("qualified")
    else "NOT QUALIFIED"
}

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

        message = """
🔍 MARKET ANALYSIS

SPECTRA AI is preparing to evaluate
the selected market.

Asset: {symbol}
Market: {market}

reliable market data is required
before any signal can be generated.

No unvalidated signal will be issued.

Execution: MANUAL ONLY
""".format(
            symbol=DEFAULT_SYMBOL,
            market=DEFAULT_MARKET,
        )

        await query.message.reply_text(
            message,
            reply_markup=main_menu(),
        )

    # --------------------------------------------------------
    # MARKET OVERVIEW
    # --------------------------------------------------------

    elif query.data == "market":

        message = f"""
📊 MARKET OVERVIEW

Configured asset: {DEFAULT_SYMBOL}

Market: {DEFAULT_MARKET}

Normal markets: {
    "Enabled" if config.NORMAL_MARKET_ENABLED
    else "Disabled"
}

OTC markets: {
    "Enabled" if config.OTC_MARKET_ENABLED
    else "Disabled"
}

Data provider: OTCHARTS

Market availability must be verified
before analysis.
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

Asset: {DEFAULT_SYMBOL}

Market: {DEFAULT_MARKET}

Timeframe: {DEFAULT_TIMEFRAME}

Expiration: {DEFAULT_EXPIRATION}

Default reference: 1 minute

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
# BOT INITIALIZATION
# ============================================================

async def post_init(application: Application):

    bot_info = await application.bot.get_me()

    logger.info(
        "SPECTRA AI started successfully: @%s",
        bot_info.username,
    )

    try:

        # ----------------------------------------------------
        # DATABASE
        # ----------------------------------------------------

        repository = CandleRepository()

        # ----------------------------------------------------
        # LIVE MARKET STREAM
        # ----------------------------------------------------

        live_stream = LiveMarketStream()

        # ----------------------------------------------------
        # STREAM COORDINATOR
        # ----------------------------------------------------

        coordinator = StreamCoordinator(
            stream=live_stream,
            market=DEFAULT_MARKET,
            timeframe=DEFAULT_TIMEFRAME,
        )

        # ----------------------------------------------------
        # PERSISTENT STREAM
        # ----------------------------------------------------

        persistent_stream = PersistentStream(
            coordinator=coordinator,
            repository=repository,
        )

        # ----------------------------------------------------
        # MARKET DATA SERVICE
        # ----------------------------------------------------

        market_data_service = MarketDataService(
            persistent_stream=persistent_stream,
        )

        application.bot_data[
            "market_data_service"
        ] = market_data_service

        # ----------------------------------------------------
        # START BACKGROUND STREAM
        # ----------------------------------------------------

        status = await market_data_service.start()

        logger.info(
            "Market data service initialized: %s",
            status,
        )

        logger.info(
            "Configured market symbols: %s",
            status["stream"].get("symbols"),
        )

    except Exception:

        logger.exception(
            "Unable to initialize live market data service."
        )

        application.bot_data[
            "market_data_service"
        ] = None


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