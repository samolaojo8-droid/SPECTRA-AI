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


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
)

logger = logging.getLogger("SPECTRA-AI")


# Analysis defaults can be changed through environment variables.
DEFAULT_SYMBOL = os.getenv("DEFAULT_SYMBOL", "EURUSD")
DEFAULT_MARKET = os.getenv("DEFAULT_MARKET", "NORMAL")
DEFAULT_TIMEFRAME = config.DEFAULT_TIMEFRAME
DEFAULT_EXPIRATION = config.DEFAULT_EXPIRATION


WELCOME_MESSAGE = """
🟣 SPECTRA AI

Binary Market Intelligence System

Welcome to SPECTRA.

Your personal market analysis assistant.

Select an option below to continue.
"""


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


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    await update.message.reply_text(
        WELCOME_MESSAGE,
        reply_markup=main_menu(),
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    await update.message.reply_text(
        """
SPECTRA AI — HELP

/start - Open the main menu
/help - Display help information

START ANALYSIS:
Requests market data and evaluates
the configured trading strategy.

Signals are research outputs only.
No automated trades are executed.
"""
    )


async def run_analysis(query):

    pipeline = AnalysisPipeline()

    return await pipeline.analyze(
        symbol=DEFAULT_SYMBOL,
        market=DEFAULT_MARKET,
        timeframe=DEFAULT_TIMEFRAME,
        limit=300,
    )


def format_analysis(result):

    if result["status"] == "REJECTED":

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
        "\n".join(f"• {reason}" for reason in reasons)
        if reasons
        else "No qualifying reasons available."
    )

    signal = result["signal"]

    if signal == "BUY":
        signal_display = "🟢 BUY"
    elif signal == "SELL":
        signal_display = "🔴 SELL"
    else:
        signal_display = "🟡 WAIT"

    return f"""
🟣 SPECTRA AI ANALYSIS

Asset: {result["symbol"]}
Market: {result["market"]}

Timeframe: {result["timeframe"]}
Expiration reference: {DEFAULT_EXPIRATION}

━━━━━━━━━━━━━━━━━━

SIGNAL: {signal_display}

Confidence score: {result["score"]}/100

Qualification: {
    "QUALIFIED" if result["qualified"]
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

Candles analyzed: {result["candles_analyzed"]}

Execution: MANUAL ONLY

⚠️ Research output, not a guarantee
of future price movement.
"""


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):

    query = update.callback_query

    await query.answer()

    if query.data == "analyze":

        status_message = await query.message.reply_text(
            f"""
🔍 SPECTRA ANALYSIS STARTED

Asset: {DEFAULT_SYMBOL}
Market: {DEFAULT_MARKET}
Timeframe: {DEFAULT_TIMEFRAME}

Retrieving market data...
Please wait.
"""
        )

        try:

            result = await run_analysis(query)

            message = format_analysis(result)

            await status_message.edit_text(message)

        except MarketDataError as exc:

            logger.warning(
                "Market analysis unavailable: %s",
                exc,
            )

            await status_message.edit_text(
                f"""
⚠️ ANALYSIS UNAVAILABLE

{str(exc)}

Please check the market-data
provider configuration.
"""
            )

        except Exception:

            logger.exception(
                "Unexpected Telegram analysis failure."
            )

            await status_message.edit_text(
                "⚠️ SPECTRA encountered an unexpected error."
            )

    elif query.data == "market":

        await query.message.reply_text(
            f"""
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
""",
            reply_markup=main_menu(),
        )

    elif query.data == "history":

        await query.message.reply_text(
            """
📈 SIGNAL HISTORY

Signal history storage is
not yet connected.

No historical signals displayed.
""",
            reply_markup=main_menu(),
        )

    elif query.data == "settings":

        await query.message.reply_text(
            f"""
⚙️ SPECTRA SETTINGS

Asset: {DEFAULT_SYMBOL}

Market: {DEFAULT_MARKET}

Timeframe: {DEFAULT_TIMEFRAME}

Expiration: {DEFAULT_EXPIRATION}

Execution: Manual only

Analysis: Research mode
""",
            reply_markup=main_menu(),
        )

    else:

        await query.message.reply_text(
            "Unknown command.",
            reply_markup=main_menu(),
        )


async def post_init(application: Application):

    bot_info = await application.bot.get_me()

    logger.info(
        "SPECTRA AI started successfully: @%s",
        bot_info.username,
    )


def run():

    if not config.TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing."
        )

    application = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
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


if __name__ == "__main__":
    run(