import logging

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


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
)

logger = logging.getLogger("SPECTRA-AI")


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

SPECTRA provides market analysis
and binary trading research.

No automated trades are executed.
"""
    )


async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = update.callback_query

    await query.answer()

    if query.data == "analyze":
        message = """
🔍 SPECTRA MARKET ANALYSIS

Analysis engine is being initialized.

Market data connections and strategy
validation are the next development components.

No trading signal will be issued until
reliable market data is available.
"""

    elif query.data == "market":
        message = """
📊 MARKET OVERVIEW

Normal markets: Under development
OTC markets: Under development

Data validation is required before
market information can be displayed.
"""

    elif query.data == "history":
        message = """
📈 SIGNAL HISTORY

No validated signals recorded yet.
"""

    elif query.data == "settings":
        message = """
⚙️ SPECTRA SETTINGS

Default timeframe: 1 minute
Default expiration: 1 minute

Signal execution: Manual
Market analysis: Under development
"""

    else:
        message = "Unknown command."

    await query.message.reply_text(
        message,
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
    run()