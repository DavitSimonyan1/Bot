"""Configuration loaded from environment variables."""
from typing import List
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Telegram
    BOT_TOKEN: str
    ADMIN_IDS_RAW: str = Field(default="", alias="ADMIN_IDS")

    @property
    def ADMIN_IDS(self) -> List[int]:
        if not self.ADMIN_IDS_RAW:
            return []
        return [int(x.strip()) for x in self.ADMIN_IDS_RAW.split(",") if x.strip()]

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./capper_bot.db"

    # API-Football
    API_FOOTBALL_KEY: str = ""
    API_FOOTBALL_HOST: str = "v3.football.api-sports.io"

    # Payments (BSC / BEP-20 USDT)
    PAYMENT_WALLET_ADDRESS: str = ""
    BSC_RPC_URL: str = "https://bsc-dataseed1.binance.org/"
    USDT_BEP20_CONTRACT: str = "0x55d398326f99059fF775485246999027B3197955"

    # Tiers
    PRICE_TIER_1: float = 12.0
    PRICE_TIER_2: float = 40.0
    PRICE_TIER_3: float = 100.0

    TIER_1_COEF_MIN: float = 3.0
    TIER_1_COEF_MAX: float = 5.0
    TIER_2_COEF_MIN: float = 5.0
    TIER_2_COEF_MAX: float = 10.0
    TIER_3_COEF_MIN: float = 20.0
    TIER_3_COEF_MAX: float = 50.0

    FREE_COEF_MIN: float = 1.5
    FREE_COEF_MAX: float = 2.0
    MIN_EVENT_COEF: float = 1.25


settings = Settings()
