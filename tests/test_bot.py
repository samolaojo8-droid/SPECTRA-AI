import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import main


def run_async(coroutine):
    """Run an async handler inside a synchronous pytest test."""
    return asyncio.run(coroutine)


def make_update():
    message = SimpleNamespace(
        reply_text=AsyncMock()
    )

    return SimpleNamespace(
        message=message
    )


def make_context():
    # Telegram's real CallbackContext always exposes application.bot_data.
    # Keep the fixture faithful and provide a harmless history repository for
    # QUICK SCAN tests that persist research signals.
    history_repository = MagicMock()
    history_repository.record_signal.return_value = SimpleNamespace(signal_id="test-signal")
    history_repository.recent.return_value = []
    application = SimpleNamespace(bot_data={"signal_history_repository": history_repository})
    return SimpleNamespace(user_data={}, application=application)


def make_callback_update(callback_data):
    query = SimpleNamespace(
        data=callback_data,
        answer=AsyncMock(),
        message=SimpleNamespace(
            chat_id=123456,
            reply_text=AsyncMock(),
            edit_text=AsyncMock(),
        ),
    )

    return SimpleNamespace(
        callback_query=query
    )


def test_main_menu_contains_all_buttons():
    menu = main.main_menu()

    buttons = [
        button
        for row in menu.inline_keyboard
        for button in row
    ]

    callback_data = [
        button.callback_data
        for button in buttons
    ]

    assert "analyze" in callback_data
    assert "quick_scan" in callback_data
    assert "market" in callback_data
    assert "history" in callback_data
    assert "settings" in callback_data


def test_start_sends_welcome_message():
    update = make_update()
    context = make_context()

    run_async(main.start(update, context))

    update.message.reply_text.assert_awaited_once()

    args = update.message.reply_text.await_args

    assert "SPECTRA AI" in args.args[0]
    assert args.kwargs["reply_markup"] is not None


def test_help_command_sends_help_information():
    update = make_update()
    context = make_context()

    run_async(main.help_command(update, context))

    update.message.reply_text.assert_awaited_once()

    message = update.message.reply_text.await_args.args[0]

    assert "/start" in message
    assert "/help" in message
    assert "No automated trades are executed" in message


def test_analyze_button():
    update = make_callback_update("analyze")
    context = make_context()

    run_async(main.button_handler(update, context))

    update.callback_query.answer.assert_awaited_once()
    update.callback_query.message.edit_text.assert_awaited_once()

    message = (
        update.callback_query.message.edit_text.await_args.args[0]
    )

    assert "SELECT MARKET" in message
    keyboard = update.callback_query.message.edit_text.await_args.kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert "market|NORMAL" in callbacks
    assert "market|OTC" in callbacks


def test_market_button():
    update = make_callback_update("market")
    context = make_context()

    run_async(main.button_handler(update, context))

    message = (
        update.callback_query.message.edit_text.await_args.args[0]
    )

    assert "MARKET OVERVIEW" in message
    assert "Normal markets" in message
    assert "OTC markets" in message


def test_history_button():
    update = make_callback_update("history")
    context = make_context()

    run_async(main.button_handler(update, context))

    message = (
        update.callback_query.message.edit_text.await_args.args[0]
    )

    assert "SIGNAL HISTORY" in message
    assert "No research signals have been recorded yet" in message


def test_settings_button():
    update = make_callback_update("settings")
    context = make_context()

    run_async(main.button_handler(update, context))

    message = (
        update.callback_query.message.edit_text.await_args.args[0]
    )

    assert "SETTINGS" in message
    assert "1 minute" in message
    assert "Manual" in message


def test_unknown_button():
    update = make_callback_update("unknown")
    context = make_context()

    run_async(main.button_handler(update, context))

    message = (
        update.callback_query.message.edit_text.await_args.args[0]
    )

    assert message == "Unknown command."


def test_all_buttons_return_to_main_menu():
    for callback in ["analyze", "market", "history", "settings"]:
        update = make_callback_update(callback)
        context = make_context()

        run_async(main.button_handler(update, context))

        kwargs = (
            update.callback_query.message.edit_text.await_args.kwargs
        )

        assert kwargs["reply_markup"] is not None


def test_post_init_logs_bot_information():
    application = SimpleNamespace(
        bot=SimpleNamespace(
            get_me=AsyncMock(
                return_value=SimpleNamespace(
                    username="spectra_test_bot"
                )
            )
        ),
        bot_data={},
    )

    run_async(main.post_init(application))

    application.bot.get_me.assert_awaited_once()

    assert "market_data_service" in application.bot_data


def test_quick_scan_button_reports_no_qualified_setup(monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import patch

    catalog = {
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "assets": [],
    }
    catalog_client = MagicMock()
    catalog_client.fetch = AsyncMock(return_value=catalog)

    update = make_callback_update("quick_scan")
    context = make_context()
    processing_message = SimpleNamespace(edit_text=AsyncMock())
    update.callback_query.message.edit_text.return_value = processing_message

    with patch("main.PocketOptionCatalog", return_value=catalog_client), patch(
        "main.run_quick_scan",
        new_callable=AsyncMock,
    ) as scan:
        scan.return_value = {
            "assets_scanned": 0,
            "qualified": [],
            "qualified_count": 0,
        }
        run_async(main.button_handler(update, context))

    update.callback_query.answer.assert_awaited_once()
    update.callback_query.message.edit_text.assert_awaited_once()
    processing_message.edit_text.assert_awaited_once()
    scan.assert_awaited_once()
    catalog_client.fetch.assert_awaited_once()
    final_message = processing_message.edit_text.await_args.args[0]
    assert "No active SDK-compatible assets" in final_message
    assert "No signal generated" in final_message



def _quick_scan_asset(symbol, market="NORMAL", payout=85):
    return {
        "symbol": symbol,
        "market": market,
        "asset_type": "currency",
        "is_active": True,
        "sdk_model_compatible": True,
        "payout_percent": payout,
        "payout_verified": True,
    }


def _fresh_qualified_result(signal="BUY"):
    return {
        "status": "SUCCESS",
        "qualified": True,
        "signal_ready": True,
        "signal": signal,
        "score": 100,
        "strategy": {
            "checks": {
                "ema20": {"passed": True},
                "ema50": {"passed": True},
                "rsi14": {"passed": True},
                "williams_fractals": {"passed": True},
            }
        },
    }


def _fresh_wait_result():
    result = _fresh_qualified_result("WAIT")
    result["qualified"] = False
    result["signal_ready"] = False
    result["score"] = 75
    result["strategy"]["checks"]["rsi14"]["passed"] = False
    return result


def _catalog_with(*assets):
    from datetime import datetime, timezone

    return {
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "assets": list(assets),
    }


def _quick_scan_result(*candidates):
    return {
        "assets_scanned": len(candidates),
        "qualified_count": len(candidates),
        "qualified": list(candidates),
    }


def _prepare_quick_scan_test(monkeypatch, candidates, catalog_snapshots, fresh_results):
    from unittest.mock import patch

    catalog_client = MagicMock()
    catalog_client.fetch = AsyncMock(side_effect=catalog_snapshots)

    update = make_callback_update("quick_scan")
    context = make_context()
    processing_message = SimpleNamespace(edit_text=AsyncMock())
    update.callback_query.message.edit_text.return_value = processing_message

    patches = [
        patch("main.PocketOptionCatalog", return_value=catalog_client),
        patch("main.run_quick_scan", new_callable=AsyncMock, return_value=_quick_scan_result(*candidates)),
        patch("main.run_analysis", new_callable=AsyncMock, side_effect=fresh_results),
        patch("main.asyncio.sleep", new_callable=AsyncMock),
        patch(
            "main.PocketOptionPriceQuote",
            return_value=SimpleNamespace(
                get_latest=AsyncMock(return_value={
                    "price": 1.10125,
                    "timestamp": __import__("time").time(),
                    "age_seconds": 0.1,
                })
            ),
        ),
    ]
    return update, context, processing_message, catalog_client, patches


def test_quick_scan_delivers_multiple_candidates_sequentially_with_fresh_analysis():
    from unittest.mock import patch

    candidates = [
        {"symbol": "EURUSD", "market": "NORMAL", "payout_percent": 90},
        {"symbol": "GBPUSD_otc", "market": "OTC", "payout_percent": 85},
    ]
    snapshots = [
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("GBPUSD_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("GBPUSD_otc", "OTC", 85)),
    ]
    update, context, processing, catalog_client, patches = _prepare_quick_scan_test(
        None, candidates, snapshots, [_fresh_qualified_result("BUY"), _fresh_qualified_result("SELL")]
    )

    with patches[0], patches[1], patches[2] as analysis, patches[3] as sleep, patches[4] as quote:
        run_async(main.button_handler(update, context))

    assert catalog_client.fetch.await_count == 5
    assert analysis.await_args_list[0].kwargs == {"symbol": "EURUSD", "market": "NORMAL"}
    assert analysis.await_args_list[1].kwargs == {"symbol": "GBPUSD_otc", "market": "OTC"}
    assert [item.args for item in sleep.await_args_list] == [(60,), (60,)]

    messages = [call.args[0] for call in update.callback_query.message.reply_text.await_args_list]
    signal_messages = [message for message in messages if "FRESH SIGNAL" in message]
    assert len(signal_messages) == 2
    assert "CALL / BUY" in signal_messages[0]
    assert "Live price: 1.10125" in signal_messages[0]
    assert "PUT / SELL" in signal_messages[1]
    assert "Live price: 1.10125" in signal_messages[1]
    assert "SCAN COMPLETE" in messages[-1]

    # Each issued signal must reference a one-minute entry-to-expiry interval.
    import re
    from datetime import datetime, timedelta

    for message in signal_messages:
        entry = re.search(r"Entry: (\d{2}:\d{2}:\d{2}) UTC", message)
        expiry = re.search(r"Expiry: (\d{2}:\d{2}:\d{2}) UTC", message)
        assert entry and expiry
        entry_time = datetime.strptime(entry.group(1), "%H:%M:%S")
        expiry_time = datetime.strptime(expiry.group(1), "%H:%M:%S")
        assert expiry_time - entry_time == timedelta(minutes=1)


def test_quick_scan_skips_candidate_when_fresh_confluence_is_lost():
    candidates = [
        {"symbol": "EURUSD", "market": "NORMAL", "payout_percent": 90},
        {"symbol": "GBPUSD", "market": "NORMAL", "payout_percent": 85},
    ]
    snapshots = [
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("GBPUSD", payout=85)),
    ]
    update, context, _, catalog_client, patches = _prepare_quick_scan_test(
        None, candidates, snapshots, [_fresh_wait_result(), _fresh_qualified_result("SELL")]
    )

    with patches[0], patches[1], patches[2] as analysis, patches[3] as sleep, patches[4] as quote:
        run_async(main.button_handler(update, context))

    assert analysis.await_count == 2
    assert sleep.await_count == 2
    messages = [call.args[0] for call in update.callback_query.message.reply_text.await_args_list]
    assert any("EURUSD" in message and "SKIPPED" in message and "failed: rsi14" in message for message in messages)
    signals = [message for message in messages if "FRESH SIGNAL" in message]
    assert len(signals) == 1
    assert "GBPUSD" in signals[0]
    assert "PUT / SELL" in signals[0]


def test_quick_scan_skips_candidate_when_payout_disappears_after_reanalysis():
    candidates = [
        {"symbol": "EURUSD", "market": "NORMAL", "payout_percent": 90},
        {"symbol": "GBPUSD", "market": "NORMAL", "payout_percent": 85},
    ]
    snapshots = [
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("EURUSD", payout=90), _quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("GBPUSD", payout=85)),
        _catalog_with(_quick_scan_asset("GBPUSD", payout=85)),
    ]
    update, context, _, catalog_client, patches = _prepare_quick_scan_test(
        None, candidates, snapshots, [_fresh_qualified_result("BUY"), _fresh_qualified_result("SELL")]
    )

    with patches[0], patches[1], patches[2] as analysis, patches[3] as sleep, patches[4] as quote:
        run_async(main.button_handler(update, context))

    assert catalog_client.fetch.await_count == 5
    assert analysis.await_count == 2
    assert sleep.await_count == 2
    messages = [call.args[0] for call in update.callback_query.message.reply_text.await_args_list]
    assert any("EURUSD" in message and "SKIPPED" in message for message in messages)
    signals = [message for message in messages if "FRESH SIGNAL" in message]
    assert len(signals) == 1
    assert "GBPUSD" in signals[0]


def test_quick_scan_reports_live_quote_failure_reason():
    from unittest.mock import patch
    from main import PriceQuoteError

    candidate = {"symbol": "#AAPL_otc", "market": "OTC", "payout_percent": 85}
    snapshots = [
        _catalog_with(_quick_scan_asset("#AAPL_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("#AAPL_otc", "OTC", 85)),
        _catalog_with(_quick_scan_asset("#AAPL_otc", "OTC", 85)),
    ]
    update, context, _, _, patches = _prepare_quick_scan_test(
        None, [candidate], snapshots, [_fresh_qualified_result("BUY")]
    )
    quote_patch = patch(
        "main.PocketOptionPriceQuote",
        return_value=SimpleNamespace(
            get_latest=AsyncMock(
                side_effect=PriceQuoteError("Timed out waiting for a fresh Pocket Option price tick for #AAPL_otc.")
            )
        ),
    )
    with patches[0], patches[1], patches[2], patches[3], quote_patch:
        run_async(main.button_handler(update, context))

    messages = [call.args[0] for call in update.callback_query.message.reply_text.await_args_list]
    skipped = next(message for message in messages if "SKIPPED" in message)
    assert "Live quote verification failed" in skipped
    assert "Timed out waiting for a fresh Pocket Option price tick" in skipped
    assert "No signal" in skipped
