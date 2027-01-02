import asyncio
import io
import logging
import os

from datetime import datetime, timezone, timedelta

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
from data.price_quote import PocketOptionPriceQuote, PriceQuoteError
from data.pocket_option_catalog import PocketOptionCatalog, CatalogError, filter_catalog

from data.live_stream import LiveMarketStream
from data.stream_coordinator import StreamCoordinator
from data.persistent_stream import PersistentStream
from database.candle_repository import CandleRepository
from services.market_data_service import MarketDataService
from services.quick_scan import run_quick_scan, quick_scan_min_payout
from services.signal_history import SignalHistoryRepository


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
)
# HTTPX logs request URLs at INFO level. Telegram Bot API URLs embed the
# bot token in the path (/bot<TOKEN>/...), so suppress request-level logs.
# Keep WARNING and above so transport failures remain visible without exposing
# credentials through normal request logging.
logging.getLogger("httpx").setLevel(logging.WARNING)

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


async def export_autopsy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send only the requesting Telegram chat's own signal observations."""
    repository = context.application.bot_data.get("signal_history_repository")
    if repository is None:
        await update.effective_message.reply_text("Signal history storage is unavailable.")
        return
    try:
        payload = repository.autopsy_jsonl(chat_id=update.effective_chat.id, limit=10000)
    except Exception:
        logger.exception("Could not export signal autopsy data.")
        await update.effective_message.reply_text("Signal export failed. No data was changed.")
        return
    if not payload:
        await update.effective_message.reply_text("No signal observations are available to export yet.")
        return
    document = io.BytesIO(payload.encode("utf-8"))
    document.name = "spectra_signal_observations.jsonl"
    await update.effective_message.reply_document(
        document=document,
        caption=(
            "SPECTRA signal observations with point-in-time diagnostics. "
            "These are signals, not proof of executed trades. Outcomes remain unverified "
            "until matched against a read-only DEMO closed-deal snapshot."
        ),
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
# STREAM HEALTH
# ============================================================

def describe_stream_health(service, market):

    if service is None:
        return "Live stream: NOT RUNNING"

    for stream in service.get_status()["streams"]:

        if stream.get("market") != market:
            continue

        health = str(stream.get("health", "unknown")).upper()
        line = f"Live stream: {health}"

        if health != "HEALTHY" and stream.get("last_error"):
            line += f"\nLast error: {stream['last_error']}"

        return line

    return "Live stream: NOT RUNNING"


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
            "⚡ QUICK SCAN STARTED\n\n"
            "Scanning NORMAL + OTC...\n"
            "Payout: dynamic snapshot | Chart: 1m | Expiry: 1m\n"
            "DEMO • READ-ONLY"
        )
        try:
            catalog = await PocketOptionCatalog().fetch()
            catalog_time = datetime.fromisoformat(catalog["retrieved_at"])
            if (datetime.now(timezone.utc) - catalog_time).total_seconds() > 60:
                raise CatalogError("The initial asset/payout catalogue is stale.")

            scan = await run_quick_scan(
                catalog,
                run_analysis,
                minimum_payout=minimum_payout,
                max_assets=None,
                concurrency=4,
            )

            market_stats = scan.get("market_stats", {})
            normal = market_stats.get("NORMAL", {})
            otc = market_stats.get("OTC", {})
            market_summary = (
                f"NORMAL: {normal.get('scanned', 0)}/{normal.get('eligible', 0)} scanned "
                f"• {normal.get('qualified', 0)} qualified\n"
                f"OTC: {otc.get('scanned', 0)}/{otc.get('eligible', 0)} scanned "
                f"• {otc.get('qualified', 0)} qualified"
            )
            diagnostic_summary = (
                "\n\nCATALOGUE DIAGNOSTICS\n"
                f"NORMAL: {normal.get('catalogue', 0)} listed | "
                f"{normal.get('active', 0)} active | {normal.get('model_compatible', 0)} SDK-compatible\n"
                f"  Research scan excludes: inactive {normal.get('rejected_inactive', 0)}, "
                f"SDK-incompatible {normal.get('rejected_model_incompatible', 0)}\n"
                f"  Payout snapshots: verified {normal.get('payout_verified', 0)}, "
                f"unverified {normal.get('payout_unverified', 0)}\n"
                f"OTC: {otc.get('catalogue', 0)} listed | "
                f"{otc.get('active', 0)} active | {otc.get('model_compatible', 0)} SDK-compatible\n"
                f"  Research scan excludes: inactive {otc.get('rejected_inactive', 0)}, "
                f"SDK-incompatible {otc.get('rejected_model_incompatible', 0)}\n"
                f"  Payout snapshots: verified {otc.get('payout_verified', 0)}, "
                f"unverified {otc.get('payout_unverified', 0)}"
            )
            rejection_summary = (
                "\n\nANALYSIS RESULTS\n"
                f"NORMAL: {normal.get('analysis_errors', 0)} data errors, "
                f"{normal.get('strategy_rejections', 0)} strategy rejections\n"
                f"OTC: {otc.get('analysis_errors', 0)} data errors, "
                f"{otc.get('strategy_rejections', 0)} strategy rejections"
            )

            if scan["assets_scanned"] == 0:
                await processing.edit_text(
                    "⚡ QUICK SCAN COMPLETE\n\n"
                    f"{market_summary}{diagnostic_summary}{rejection_summary}\n\n"
                    "No active SDK-compatible assets were available for analysis.\nNo signal generated.",
                    reply_markup=main_menu(),
                )
                return

            if not scan["qualified"]:
                await processing.edit_text(
                    "⚡ QUICK SCAN COMPLETE\n\n"
                    f"{market_summary}{diagnostic_summary}{rejection_summary}\n"
                    f"Total scanned: {scan['assets_scanned']}\n"
                    "Qualified setups: 0\n"
                    "No asset satisfied all four original strategy components.\n"
                    "The strategy was not relaxed.",
                    reply_markup=main_menu(),
                )
                return

            await processing.edit_text(
                f"⚡ QUICK SCAN: {len(scan['qualified'])} CANDIDATES\n\n"
                f"{market_summary}{diagnostic_summary}{rejection_summary}\n\n"
                "I will check qualified assets one at a time.\n"
                "Select the announced pair. Recheck in 60 seconds."
            )

            delivered = 0
            expired = 0
            for index, candidate in enumerate(scan["qualified"], start=1):
                try:
                    # Refresh payout/activity immediately before asking the user
                    # to prepare this asset.
                    current_catalog = await PocketOptionCatalog().fetch()
                    current_time = datetime.fromisoformat(current_catalog["retrieved_at"])
                    if (datetime.now(timezone.utc) - current_time).total_seconds() > 60:
                        await query.message.reply_text(
                            f"⏸ Candidate {index} skipped: the payout catalogue is stale."
                        )
                        expired += 1
                        continue

                    current_matches = [
                        item for item in filter_catalog(current_catalog, candidate["market"], 0, 100)
                        if item.get("payout_percent", 0) > 0
                    ]
                    current_asset = next(
                        (item for item in current_matches
                         if item["symbol"] == candidate["symbol"]),
                        None,
                    )
                    if current_asset is None:
                        await query.message.reply_text(
                            f"⏭ {candidate['symbol']} skipped: asset is inactive or payout "
                            "its current payout is unverified or zero."
                        )
                        expired += 1
                        continue

                    await query.message.reply_text(
                        f"⏳ PREPARE {index}/{len(scan['qualified'])}\n\n"
                        f"{candidate['symbol']} • {candidate['market']}\n"
                        f"Payout: {current_asset['payout_percent']}%\n"
                        "Chart: 1m • Expiry: 1m\n\n"
                        "Select this pair. Checking again in 60 seconds."
                    )

                    await asyncio.sleep(60)

                    # Re-evaluate the same pair using fresh market data. The
                    # initial scan result is never reused as an entry instruction.
                    fresh = await run_analysis(
                        symbol=candidate["symbol"],
                        market=candidate["market"],
                    )
                    checks = (fresh.get("strategy") or {}).get("checks") or {}
                    required = {"ema20", "ema50", "rsi14", "williams_fractals"}
                    checks_pass = (
                        set(checks) == required
                        and all(
                            isinstance(checks.get(name), dict)
                            and checks[name].get("passed") is True
                            for name in required
                        )
                    )
                    fresh_ok = (
                        fresh.get("status") == "SUCCESS"
                        and fresh.get("qualified") is True
                        and fresh.get("signal_ready") is True
                        and fresh.get("score") == 100
                        and fresh.get("signal") in {"BUY", "SELL"}
                        and checks_pass
                    )

                    # Recheck payout again after analysis. Never publish a
                    # directional signal if the candidate has become unavailable.
                    payout_catalog = await PocketOptionCatalog().fetch()
                    payout_time = datetime.fromisoformat(payout_catalog["retrieved_at"])
                    payout_fresh = (
                        datetime.now(timezone.utc) - payout_time
                    ).total_seconds() <= 60
                    payout_matches_now = (
                        [item for item in filter_catalog(payout_catalog, candidate["market"], 0, 100)
                         if item.get("payout_percent", 0) > 0]
                        if payout_fresh else []
                    )
                    verified_asset_now = next(
                        (item for item in payout_matches_now
                         if item["symbol"] == candidate["symbol"]),
                        None,
                    )
                    still_available = verified_asset_now is not None

                    if not fresh_ok:
                        failed_checks = [
                            name for name in required
                            if not isinstance(checks.get(name), dict)
                            or checks[name].get("passed") is not True
                        ]
                        failed_text = ", ".join(sorted(failed_checks)) or "overall qualification"
                        await query.message.reply_text(
                            f"⏭ SKIPPED • {candidate['symbol']}\n"
                            f"Fresh setup no longer qualifies (score: {fresh.get('score', 'unknown')}; "
                            f"failed: {failed_text}). No signal."
                        )
                        expired += 1
                        continue

                    if not still_available:
                        payout_reason = (
                            "catalogue snapshot is stale"
                            if not payout_fresh
                            else "asset is inactive or its current payout is unverified or zero"
                        )
                        await query.message.reply_text(
                            f"⏭ SKIPPED • {candidate['symbol']}\n"
                            f"Current payout check failed: {payout_reason}. No signal."
                        )
                        expired += 1
                        continue

                    # Use the payout from the final fresh catalogue snapshot,
                    # not the earlier preparation snapshot.
                    current_asset = verified_asset_now

                    # Obtain a separate live tick from the same Pocket Option
                    # DEMO feed. Historical candle close is not treated as the
                    # current executable chart price.
                    try:
                        live_quote = await PocketOptionPriceQuote(
                            timeout=15.0,
                            max_age_seconds=3.0,
                        ).get_latest(candidate["symbol"], candidate["market"])
                    except PriceQuoteError as exc:
                        await query.message.reply_text(
                            f"⏭ SKIPPED • {candidate['symbol']}\n"
                            f"Live quote verification failed: {exc} No signal."
                        )
                        expired += 1
                        continue

                    # Recheck quote age after the socket has returned and before
                    # composing the signal. Fail closed on stale/future timestamps.
                    now = datetime.now(timezone.utc)
                    quote_age = now.timestamp() - float(live_quote["timestamp"])
                    if quote_age < -1.0 or quote_age > 3.0:
                        await query.message.reply_text(
                            f"⏭ SKIPPED • {candidate['symbol']}\n"
                            "Price quote expired. No signal."
                        )
                        expired += 1
                        continue

                    # Entry is the next minute boundary after price verification.
                    entry_time = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
                    expiry_time = entry_time + timedelta(minutes=1)
                    direction = (
                        "🟢 CALL / BUY" if fresh["signal"] == "BUY"
                        else "🔴 PUT / SELL"
                    )
                    # Persist the research signal before delivery. This is a
                    # reference quote, not a guaranteed entry fill or a trade.
                    history_repository = context.application.bot_data.get("signal_history_repository")
                    if history_repository is None:
                        await query.message.reply_text(
                            f"⏭ SKIPPED • {candidate['symbol']}\nSignal history storage is unavailable. No signal was issued."
                        )
                        expired += 1
                        continue
                    history_repository.record_signal(
                        chat_id=query.message.chat_id,
                        symbol=candidate["symbol"],
                        market=candidate["market"],
                        direction=fresh["signal"],
                        timeframe="1m",
                        expiration="1m",
                        payout_percent=current_asset["payout_percent"],
                        reference_price=live_quote["price"],
                        quote_timestamp=datetime.fromtimestamp(float(live_quote["timestamp"]), timezone.utc),
                        planned_entry_at=entry_time,
                        planned_expiry_at=expiry_time,
                        diagnostics=fresh.get("diagnostics"),
                        strategy_family="original_four_indicator_confluence",
                        qualification_score=fresh.get("score"),
                    )

                    await query.message.reply_text(
                        "🟢 FRESH SIGNAL\n\n"
                        f"{direction} • {candidate['symbol']}\n"
                        f"Market: {candidate['market']} • Payout: {current_asset['payout_percent']}%\n"
                        f"Live price: {live_quote['price']}\n"
                        "Chart: 1m • Expiry: 1m\n"
                        f"Entry: {entry_time.strftime('%H:%M:%S')} UTC\n"
                        f"Expiry: {expiry_time.strftime('%H:%M:%S')} UTC\n\n"
                        "Check the chart price. If it has moved or entry time passed, skip.\n"
                        "DEMO / READ-ONLY ONLY.\n"
                        "NO REAL-MONEY TRADING • NO AUTOMATED ORDER PLACEMENT."
                    )
                    delivered += 1

                except Exception as candidate_error:
                    logger.exception(
                        "QUICK SCAN candidate failed: %s (%s)",
                        candidate.get("symbol"),
                        type(candidate_error).__name__,
                    )
                    await query.message.reply_text(
                        f"⚠️ ERROR • {candidate.get('symbol', 'UNKNOWN')}\n"
                        f"Revalidation failed ({type(candidate_error).__name__}). No signal."
                    )
                    expired += 1

            await query.message.reply_text(
                "🏁 SCAN COMPLETE\n\n"
                f"Candidates: {len(scan['qualified'])} • Signals: {delivered}\n"
                f"Skipped: {expired}\n"
                "DEMO / READ-ONLY ONLY.\n"
                "NO REAL-MONEY TRADING • NO AUTOMATED ORDER PLACEMENT.",
                reply_markup=main_menu(),
            )

        except (CatalogError, MarketDataError, ValueError) as exc:
            await query.message.reply_text(
                f"QUICK SCAN STOPPED\n\n{exc}\nNo stale signal was issued."
            )
        except Exception:
            logger.exception("Unexpected sequential QUICK SCAN failure.")
            await query.message.reply_text(
                "QUICK SCAN ERROR\n\nAn unexpected error occurred. "
                "No stale signal was issued."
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

        service = context.application.bot_data.get("market_data_service")
        normal_health = describe_stream_health(service, "NORMAL")
        otc_health = describe_stream_health(service, "OTC")

        message = f"""
📊 MARKET OVERVIEW

Normal markets

Asset: {NORMAL_SYMBOL}
Status: {normal_status}
{normal_health}

━━━━━━━━━━━━━━━━━━

OTC markets

Asset: {OTC_DISPLAY_SYMBOL}
Provider symbol: {OTC_PROVIDER_SYMBOL}
Status: {otc_status}
{otc_health}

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

        repository = context.application.bot_data.get("signal_history_repository")
        if repository is None:
            message = "📈 SIGNAL HISTORY\n\nHistory storage is unavailable. No results can be displayed."
        else:
            records = repository.recent(chat_id=query.message.chat_id, limit=10)
            if not records:
                message = "📈 SIGNAL HISTORY\n\nNo research signals have been recorded yet."
            else:
                lines = ["📈 RECENT RESEARCH SIGNALS", ""]
                for record in records:
                    arrow = "🟢 CALL" if record.direction == "BUY" else "🔴 PUT"
                    lines.extend([
                        f"{arrow} — {record.symbol}",
                        f"Market: {record.market}",
                        f"Payout: {record.payout_percent:g}%",
                        f"Reference price: {record.reference_price}",
                        f"Entry: {record.planned_entry_at.strftime('%H:%M:%S')} UTC",
                        f"Expiry: {record.planned_expiry_at.strftime('%H:%M:%S')} UTC",
                        "Status: UNVERIFIED",
                        "",
                    ])
                lines.append("Outcome is pending verified DEMO prices.")
                message = "\n".join(lines)

        await query.message.edit_text(message, reply_markup=main_menu())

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
        max_reconnect_attempts=None,
        retry_initial_delay=1.0,
        retry_max_delay=60.0,
        reconnect_on_clean_close=True,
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
        application.bot_data["signal_history_repository"] = SignalHistoryRepository(
            database_url=config.DATABASE_URL
        )
    except Exception:
        logger.exception("Unable to initialize persistent signal history.")
        application.bot_data["signal_history_repository"] = None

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
            restart_failed_streams=True,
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
        CommandHandler("export_autopsy", export_autopsy_command)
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