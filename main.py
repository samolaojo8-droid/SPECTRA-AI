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

TECHN