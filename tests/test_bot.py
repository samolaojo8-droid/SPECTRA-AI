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
    return SimpleNamespace(user_data={})


def make_callback_update(callback_data):
    query = SimpleNamespace(
        data=callback_data,
        answer=AsyncMock(),
        message=SimpleNamespace(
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
    assert "No validated signals" in message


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
    assert "No supported, active assets" in final_message
    assert "No signal generated" in final_message
