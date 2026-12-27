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
from engine.asset_selector import AssetSelector
from data.market_data import MarketDataError


# ============================================================
# CONFIGURATION
# ============================================================

APP_NAME = config.APP_NAME

DEFAULT_MARKET = os.getenv(
    "DEFAULT_MARKET",
    "NORMAL",
).upper()

DEFAULT_TIMEFRAME = config.DEFAULT_TIMEFRAME
DEFAULT_EXPIRATION = config.DEFAULT_EXPIRATION

MAX_ASSETS_TO_SCAN = 10
CANDLE_LIMIT = 300

CURRENT_MARKET = DEFAULT_MARKET


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
)

logger = logging.getLogger("SPECTRA.MAIN")


# ============================================================
# WELCOME MESSAGE
# ============================================================

WELCOME_MESSAGE = (
    "Welcome to SPECTRA-AI.\n\n"
    "Your automated market analysis assistant.\n\n"
    "SPECTRA-AI scans available assets, evaluates "
    "market conditions, and identifies potential "
    "BUY, SELL, or WAIT opportunities.\n\n"
    "All signals are research-based. "
    "Trade execution is manual only.\n\n"
    "Select an option below to continue."
)


# ============================================================
# MARKET VALIDATION
# ============================================================

def is_market_enabled(market: str) -> bool:
    """
    Check whether a market is enabled in configuration.
    """

    market = market.upper()

    if market == "NORMAL":
        return config.NORMAL_MARKET_ENABLED

    if market == "OTC":
        return config.OTC_MARKET_ENABLED

    return False


# ============================================================
# TELEGRAM KEYBOARDS
# ============================================================

def main_menu():
    """
    Main Telegram menu.
    """

    keyboard = [
        [
            InlineKeyboardButton(
                "Analyze Market",
                callback_data="analyze",
            ),
        ],
        [
            InlineKeyboardButton(
                "Select Market",
                callback_data="market",
            ),
        ],
        [
            InlineKeyboardButton(
                "Signal History",
                callback_data="history",
            ),
        ],
        [
            InlineKeyboardButton(
                "Settings",
                callback_data="settings",
            ),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


def market_menu():
    """
    Market selection keyboard.
    """

    keyboard = []

    if config.NORMAL_MARKET_ENABLED:
        keyboard.append([
            InlineKeyboardButton(
                "Normal Market",
                callback_data="market_normal",
            ),
        ])

    if config.OTC_MARKET_ENABLED:
        keyboard.append([
            InlineKeyboardButton(
                "OTC Market",
                callback_data="market_otc",
            ),
        ])

    keyboard