import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    APP_NAME = os.getenv("APP_NAME", "SPECTRA-AI")
    APP_ENV = os.getenv("APP_ENV", "development")

    TELEGRAM_BOT_TOKEN = os.getenv(
        "TELEGRAM_BOT_TOKEN", ""
    )

    DATABASE_URL = os.getenv(
        "DATABASE_URL", "sqlite:///spectra.db"
    )

    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

    DEFAULT_TIMEFRAME = os.getenv(
        "DEFAULT_TIMEFRAME", "1m"
    )

    DEFAULT_EXPIRATION = os.getenv(
        "DEFAULT_EXPIRATION", "1m"
    )

    MIN_SIGNAL_SCORE = int(
        os.getenv("MIN_SIGNAL_SCORE", "80")
    )

    NORMAL_MARKET_ENABLED = (
        os.getenv("NORMAL_MARKET_ENABLED", "false").lower()
        == "true"
    )

    OTC_MARKET_ENABLED = (
        os.getenv("OTC_MARKET_ENABLED", "true").lower()
        == "true"
    )

    POCKET_OPTION_DATA_MODE = os.getenv(
        "POCKET_OPTION_DATA_MODE", "research_only"
    )


config = Config()