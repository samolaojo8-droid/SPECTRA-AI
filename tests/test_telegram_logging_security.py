"""Security regression: HTTPX request logs must not expose Telegram URLs."""

import logging


def test_httpx_request_level_logging_is_suppressed():
    # Importing main applies the production logging configuration.
    import main  # noqa: F401

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
