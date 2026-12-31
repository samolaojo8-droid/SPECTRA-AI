import logging
import os

from datetime import datetime, timezone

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
from data.pocket_option_catalog import PocketOptionCatalog, CatalogError, filter_catalog

from data.live_stream import LiveMarketStream
from data.stream_coordinator import StreamCoordinator
from data.persistent_stream import PersistentStream
from database.candle_repository import CandleRepository
from services.market_data_service import MarketDataService
from services.quick_scan import run_quick_scan, quick_scan_min_payout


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

DEFAULT_SYMBOL = os.getenv(
    "DEFAULT_SYMBOL",
    "EURUSD",
).strip().upper()

DEFAULT_MARKET = os.getenv(
    "DEFAULT_MARKET",
    "NORMAL",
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
                "⚡ QUICK SCAN — NORMAL + OTC",
                callback_data="quick_scan",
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

async def run_analysis(symbol=DEFAULT_SYMBOL, market=DEFAULT_MARKET):

    pipeline = AnalysisPipeline()

    return await pipeline.analyze(
        symbol=symbol,
        market=market,
        timeframe=DEFAULT_TIMEFRAME,
        limit=300,
        include_research=True,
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

Confluence score: {result.get("score", 0)}/100

Strategy: ORIGINAL 4-COMPONENT BASELINE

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

⚠️ Score is a confluence checklist, not a win probability.
Seven-component output below is research-only.
No orders are placed by SPECTRA-AI.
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
    # ANALYSIS: MARKET -> PAYOUT -> ASSET -> ANALYSIS
    # Inline navigation replaces this message instead of stacking messages.
    # --------------------------------------------------------

    if query.data == "analyze":
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("NORMAL", callback_data="market|NORMAL"),
                InlineKeyboardButton("OTC", callback_data="market|OTC"),
            ],
            [InlineKeyboardButton("⬅️ Main menu", callback_data="home")],
        ])
        await query.message.edit_text(
            "SELECT MARKET\n\nChoose the Pocket Option market to scan.\n\nExecution: DEMO / READ-ONLY",
            reply_markup=keyboard,
        )

    elif query.data == "home":
        await query.message.edit_text(WELCOME_MESSAGE, reply_markup=main_menu())

    elif query.data == "quick_scan":
        try:
            minimum_payout = quick_scan_min_payout()
        except ValueError as exc:
            await query.message.edit_text(
                f"QUICK SCAN CONFIGURATION ERROR\n\n{exc}",
                reply_markup=main_menu(),
            )
            return

        processing = await query.message.edit_text(
            "⚡ SPECTRA QUICK SCAN STARTED\n\n"
            "Checking NORMAL and OTC markets.\n"
            f"Minimum verified payout: {minimum_payout}%\n"
            "The original four-component strategy remains unchanged.\n\n"
            "This can take a few minutes. No orders are placed."
        )
        try:
            catalog = await PocketOptionCatalog().fetch()
            catalog_time = datetime.fromisoformat(catalog["retrieved_at"])
            catalog_age = max(
                0.0,
                (datetime.now(timezone.utc) - catalog_time).total_seconds(),
            )
            if catalog_age > 60:
                raise CatalogError(
                    "The initial asset/payout catalogue is stale. Please run QUICK SCAN again."
                )

            scan = await run_quick_scan(
                catalog,
                run_analysis,
                minimum_payout=minimum_payout,
                max_assets=10,
                concurrency=4,
            )

            if scan["assets_scanned"] == 0:
                await processing.edit_text(
                    "⚡ QUICK SCAN COMPLETE\n\n"
                    "No supported, active assets with verified payout at or above "
                    f"{minimum_payout}% were available.\n\n"
                    "No signal generated."
                )
                return

            if not scan["qualified"]:
                await processing.edit_text(
                    "⚡ QUICK SCAN COMPLETE\n\n"
                    f"Markets scanned: NORMAL + OTC\n"
                    f"Eligible assets checked: {scan['assets_scanned']}\n"
                    f"Minimum verified payout: {minimum_payout}%\n"
                    "Qualified setups: 0\n\n"
                    "No asset satisfied all four baseline components.\n"
                    "No signal generated. The strategy was not relaxed."
                )
                return

            # Recheck payout and activity after the scan; never display a
            # candidate against an expired or changed catalogue snapshot.
            final_catalog = await PocketOptionCatalog().fetch()
            final_time = datetime.fromisoformat(final_catalog["retrieved_at"])
            final_age = max(
                0.0,
                (datetime.now(timezone.utc) - final_time).total_seconds(),
            )
            if final_age > 60:
                raise CatalogError(
                    "The final payout snapshot is stale. No candidate was displayed."
                )

            refreshed_candidates = []
            for candidate in scan["qualified"]:
                matching = filter_catalog(
                    final_catalog,
                    candidate["market"],
                    minimum_payout,
                    100,
                )
                current = next(
                    (
                        item for item in matching
                        if item["symbol"] == candidate["symbol"]
                    ),
                    None,
                )
                if current is not None:
                    refreshed_candidates.append((candidate, current))

            refreshed_candidates.sort(
                key=lambda pair: (
                    -pair[1]["payout_percent"],
                    pair[1]["market"],
                    pair[1]["symbol"],
                )
            )
            winner = refreshed_candidates[0] if refreshed_candidates else None

            if winner is None:
                await processing.edit_text(
                    "⚡ QUICK SCAN RESULT WITHHELD\n\n"
                    "The qualified candidate no longer has a current verified payout "
                    "or is no longer active.\n"
                    "Please run QUICK SCAN again."
                )
                return

            candidate, current_asset = winner
            direction = (
                "🟢 CALL / BUY"
                if candidate["signal"] == "BUY"
                else "🔴 PUT / SELL"
            )
            await processing.edit_text(
                "⚡ SPECTRA AI — QUICK SCAN\n\n"
                "STATUS: QUALIFIED SETUP\n\n"
                f"Asset: {candidate['symbol']}\n"
                f"Market: {candidate['market']}\n"
                f"Direction: {direction}\n"
                f"Timeframe: {DEFAULT_TIMEFRAME}\n"
                f"Expiration reference: {DEFAULT_EXPIRATION}\n"
                f"Verified payout: {current_asset['payout_percent']}%\n\n"
                "CONFLUENCE CHECKS\n"
                "EMA 20 / EMA 50: PASSED\n"
                "RSI 14: PASSED\n"
                "Confirmed Williams Fractals: PASSED\n"
                f"Confluence checklist: {candidate['score']}/100\n\n"
                f"Assets scanned: {scan['assets_scanned']}\n"
                f"Qualified candidates: {scan['qualified_count']}\n"
                "Selection: Highest verified payout among qualified candidates.\n\n"
                "⚠️ Payout ranking is not a win-probability estimate. "
                "This is a research-only qualified setup, not proof of an edge.\n"
                "Execution: DEMO / MANUAL ONLY\n"
                "No orders are placed by SPECTRA-AI.",
                reply_markup=main_menu(),
            )
        except (CatalogError, MarketDataError, ValueError) as exc:
            await processing.edit_text(
                f"QUICK SCAN UNAVAILABLE\n\n{exc}\n\nNo signal was issued."
            )
        except Exception:
            logger.exception("Unexpected QUICK SCAN failure.")
            await processing.edit_text(
                "QUICK SCAN ERROR\n\nAn unexpected error occurred. "
                "No signal was issued."
            )

    elif query.data.startswith("market|"):
        market = query.data.split("|", 1)[1].upper()
        if market not in {"NORMAL", "OTC"}:
            await query.message.edit_text("Invalid market selection.")
            return
        context.user_data["spectra_market"] = market
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("95–100%", callback_data=f"payout|{market}|95|100")],
            [InlineKeyboardButton("90–94%", callback_data=f"payout|{market}|90|94")],
            [InlineKeyboardButton("80–89%", callback_data=f"payout|{market}|80|89")],
            [InlineKeyboardButton("70–79%", callback_data=f"payout|{market}|70|79")],
            [InlineKeyboardButton("Below 70%", callback_data=f"payout|{market}|0|69")],
            [InlineKeyboardButton("⬅️ Main menu", callback_data="home")],
        ])
        await query.message.edit_text(
            f"SELECT PAYOUT RANGE\n\nMarket: {market}\nChoose the minimum payout you want.",
            reply_markup=keyboard,
        )

    elif query.data.startswith("payout|") or query.data.startswith("assets_page|"):
        parts = query.data.split("|")
        if parts[0] == "payout":
            _, market, minimum_text, maximum_text = parts
            page = 0
        else:
            _, market, minimum_text, maximum_text, page_text = parts
            page = int(page_text)
        market = market.upper()
        minimum, maximum = int(minimum_text), int(maximum_text)
        processing = await query.message.edit_text(
            "Refreshing Pocket Option DEMO assets and live payouts. Please wait..."
        )
        try:
            catalog = await PocketOptionCatalog().fetch()
            assets = filter_catalog(catalog, market, minimum, maximum)
            assets = [item for item in assets if item.get("payout_verified")]
            if not assets:
                await processing.edit_text(
                    f"No active {market} assets with a verified payout between {minimum}% and {maximum}% were returned.\n\nNo stale or unverified payout will be shown."
                )
                return
            page_size = 20
            page_count = (len(assets) + page_size - 1) // page_size
            page = max(0, min(page, page_count - 1))
            selected = assets[page * page_size:(page + 1) * page_size]
            rows = []
            for item in selected:
                symbol = item["symbol"]
                payout = item["payout_percent"]
                label = f"{symbol} — {payout}%"
                rows.append([InlineKeyboardButton(
                    label,
                    callback_data=f"asset|{market}|{minimum}|{maximum}|{symbol}",
                )])
            navigation = []
            if page > 0:
                navigation.append(InlineKeyboardButton(
                    "⬅️ Previous",
                    callback_data=f"assets_page|{market}|{minimum}|{maximum}|{page-1}",
                ))
            if page + 1 < page_count:
                navigation.append(InlineKeyboardButton(
                    "Next ➡️",
                    callback_data=f"assets_page|{market}|{minimum}|{maximum}|{page+1}",
                ))
            if navigation:
                rows.append(navigation)
            rows.append([InlineKeyboardButton("⬅️ Main menu", callback_data="home")])
            await processing.edit_text(
                f"AVAILABLE ASSETS\n\nMarket: {market}\nPayout range: {minimum}–{maximum}%\nAssets found: {len(assets)}\nCatalogue retrieved: {catalog['retrieved_at']}\n\nSelect an asset. Its payout will be checked again before analysis.",
                reply_markup=InlineKeyboardMarkup(rows),
            )
        except (CatalogError, ValueError) as exc:
            await processing.edit_text(
                f"ASSET DISCOVERY UNAVAILABLE\n\n{exc}\n\nNo asset was offered because current payout data could not be verified."
            )

    elif query.data.startswith("asset|"):
        parts = query.data.split("|", 4)
        if len(parts) != 5:
            await query.message.edit_text("Invalid asset selection.")
            return
        _, market, minimum_text, maximum_text, symbol = parts
        market = market.upper()
        minimum, maximum = int(minimum_text), int(maximum_text)
        processing = await query.message.edit_text(
            f"Rechecking live payout and retrieving 1-minute candles for {symbol}..."
        )
        try:
            catalog = await PocketOptionCatalog().fetch()
            matching = filter_catalog(catalog, market, minimum, maximum)
            asset = next((item for item in matching if item["symbol"] == symbol), None)
            if asset is None:
                await processing.edit_text(
                    f"{symbol} is no longer active in the selected payout range, or its payout could not be verified. Please start analysis again."
                )
                return

            result = await run_analysis(symbol=symbol, market=market)

            # Refresh payout after candle analysis so delivery uses a current snapshot.
            final_catalog = await PocketOptionCatalog().fetch()
            final_matching = filter_catalog(final_catalog, market, minimum, maximum)
            final_asset = next(
                (item for item in final_matching if item["symbol"] == symbol),
                None,
            )
            if final_asset is None:
                await processing.edit_text(
                    f"ANALYSIS WITHHELD\n\n{symbol} no longer meets the selected market and payout range. No signal is being presented."
                )
                return

            retrieved_at = final_catalog["retrieved_at"]
            age_seconds = max(
                0.0,
                (datetime.now(timezone.utc) - datetime.fromisoformat(retrieved_at)).total_seconds(),
            )
            if age_seconds > 60:
                await processing.edit_text(
                    f"ANALYSIS WITHHELD\n\nThe final payout snapshot is stale ({age_seconds:.0f} seconds old). No signal is being presented. Please analyze the asset again."
                )
                return

            message = format_analysis(result)
            research = result.get("seven_component_research") or {}
            research_signal = research.get("signal", "NO TRADE")
            research_checks = research.get("checks", {})
            passed_names = [
                name.upper() for name, item in research_checks.items()
                if item.get("passed")
            ]
            failed_names = [
                name.upper() for name, item in research_checks.items()
                if not item.get("passed")
            ]
            passed = len(passed_names)
            passed_text = ", ".join(passed_names) if passed_names else "None"
            failed_text = ", ".join(failed_names) if failed_names else "None"
            research_text = (
                f"\n\nSEVEN-COMPONENT RESEARCH CANDIDATE\n"
                f"Candidate: {research_signal}\n"
                f"Checks passed: {passed}/7\n"
                f"Passed: {passed_text}\n"
                f"Not met: {failed_text}\n"
                f"Status: RESEARCH ONLY — NOT A PRODUCTION SIGNAL"
            )
            payout_text = (
                f"\n\nVerified payout: {final_asset['payout_percent']}%"
                f"\nPayout retrieved: {retrieved_at}"
                f"\nMarket: {market}"
            )
            await processing.edit_text(
                message + payout_text + research_text,
                reply_markup=main_menu(),
            )
        except (CatalogError, MarketDataError, ValueError) as exc:
            await processing.edit_text(
                f"ANALYSIS UNAVAILABLE\n\n{exc}\n\nNo signal was issued."
            )
        except Exception:
            logger.exception("Unexpected selected-asset analysis error.")
            await processing.edit_text(
                "ANALYSIS ERROR\n\nAn unexpected error occurred. No signal was issued."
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

Data provider: Pocket Option SDK

OTC demo candle subscription verified.

Execution: READ-ONLY
"""

        await query.message.edit_text(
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

        await query.message.edit_text(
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

        await query.message.edit_text(
            message,
            reply_markup=main_menu(),
        )

    # --------------------------------------------------------
    # UNKNOWN CALLBACK
    # --------------------------------------------------------

    else:

        await query.message.edit_text(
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

    live_stream = LiveMarketStream()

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
                "OTC demo provider symbol configured: %s.",
                OTC_PROVIDER_SYMBOL,
            )

            persistent_streams.append(
                create_market_stream(
                    repository=repository,
                    market="OTC",
                    # LiveMarketStream appends the OTC suffix when mapping
                    # the base symbol to the Pocket Option Asset enum.
                    symbol=OTC_PROVIDER_SYMBOL.removesuffix("_OTC"),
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