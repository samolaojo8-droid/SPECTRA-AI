import importlib
import config as config_module


def reload_config(monkeypatch, values=None):
    """Reload configuration using controlled environment variables."""

    env_keys = [
        "APP_NAME",
        "APP_ENV",
        "TELEGRAM_BOT_TOKEN",
        "DATABASE_URL",
        "LOG_LEVEL",
        "DEFAULT_TIMEFRAME",
        "DEFAULT_EXPIRATION",
        "MIN_SIGNAL_SCORE",
        "NORMAL_MARKET_ENABLED",
        "OTC_MARKET_ENABLED",
        "POCKET_OPTION_DATA_MODE",
    ]

    for key in env_keys:
        monkeypatch.delenv(key, raising=False)

    if values:
        for key, value in values.items():
            monkeypatch.setenv(key, str(value))

    return importlib.reload(config_module)


def test_default_configuration(monkeypatch):
    cfg = reload_config(monkeypatch)

    assert cfg.config.APP_NAME == "SPECTRA-AI"
    assert cfg.config.APP_ENV == "development"
    assert cfg.config.TELEGRAM_BOT_TOKEN == ""
    assert cfg.config.DATABASE_URL == "sqlite:///spectra.db"
    assert cfg.config.LOG_LEVEL == "INFO"
    assert cfg.config.DEFAULT_TIMEFRAME == "1m"
    assert cfg.config.DEFAULT_EXPIRATION == "1m"
    assert cfg.config.MIN_SIGNAL_SCORE == 80
    assert cfg.config.NORMAL_MARKET_ENABLED is False
    assert cfg.config.OTC_MARKET_ENABLED is True
    assert cfg.config.POCKET_OPTION_DATA_MODE == "research_only"


def test_custom_configuration(monkeypatch):
    cfg = reload_config(
        monkeypatch,
        {
            "APP_NAME": "SPECTRA-TEST",
            "APP_ENV": "production",
            "TELEGRAM_BOT_TOKEN": "test-token",
            "DATABASE_URL": "postgresql://localhost/test",
            "LOG_LEVEL": "DEBUG",
            "DEFAULT_TIMEFRAME": "5m",
            "DEFAULT_EXPIRATION": "5m",
            "MIN_SIGNAL_SCORE": "90",
            "NORMAL_MARKET_ENABLED": "false",
            "OTC_MARKET_ENABLED": "true",
            "POCKET_OPTION_DATA_MODE": "research_only",
        },
    )

    assert cfg.config.APP_NAME == "SPECTRA-TEST"
    assert cfg.config.APP_ENV == "production"
    assert cfg.config.TELEGRAM_BOT_TOKEN == "test-token"
    assert cfg.config.DATABASE_URL == "postgresql://localhost/test"
    assert cfg.config.LOG_LEVEL == "DEBUG"
    assert cfg.config.DEFAULT_TIMEFRAME == "5m"
    assert cfg.config.DEFAULT_EXPIRATION == "5m"
    assert cfg.config.MIN_SIGNAL_SCORE == 90
    assert cfg.config.NORMAL_MARKET_ENABLED is False
    assert cfg.config.OTC_MARKET_ENABLED is True


def test_boolean_configuration_is_case_insensitive(monkeypatch):
    cfg = reload_config(
        monkeypatch,
        {
            "NORMAL_MARKET_ENABLED": "TRUE",
            "OTC_MARKET_ENABLED": "FALSE",
        },
    )

    assert cfg.config.NORMAL_MARKET_ENABLED is True
    assert cfg.config.OTC_MARKET_ENABLED is False


def test_invalid_signal_score_raises_error(monkeypatch):
    try:
        reload_config(
            monkeypatch,
            {"MIN_SIGNAL_SCORE": "invalid"},
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "Invalid MIN_SIGNAL_SCORE should raise ValueError"
        )


def test_signal_score_is_integer(monkeypatch):
    cfg = reload_config(
        monkeypatch,
        {"MIN_SIGNAL_SCORE": "75"},
    )

    assert isinstance(cfg.config.MIN_SIGNAL_SCORE, int)
    assert cfg.config.MIN_SIGNAL_SCORE == 75


def test_missing_telegram_token_defaults_to_empty(monkeypatch):
    cfg = reload_config(monkeypatch)

    assert cfg.config.TELEGRAM_BOT_TOKEN == ""


def test_market_flags_can_both_be_disabled(monkeypatch):
    cfg = reload_config(
        monkeypatch,
        {
            "NORMAL_MARKET_ENABLED": "false",
            "OTC_MARKET_ENABLED": "false",
        },
    )

    assert cfg.config.NORMAL_MARKET_ENABLED is False
    assert cfg.config.OTC_MARKET_ENABLED is False