from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env",), env_file_encoding="utf-8", extra="ignore")
    bot_token: str = ""
    admin_ids: str = ""
    database_url: str = "sqlite+aiosqlite:///./data/bekbuilder.db"
    app_secret: str = ""
    encryption_key: str = ""
    main_channel_id: str = ""
    main_channel_url: str = ""
    hosting_provider: str = "disabled"
    hosting_api_url: str = ""
    hosting_api_key: str = ""
    hosting_max_bots_ordinary: int = 1
    hosting_max_bots_pro: int = 5
    hosting_storage_mb_ordinary: int = 100
    hosting_storage_mb_pro: int = 500
    hosting_log_retention_days_ordinary: int = 3
    hosting_log_retention_days_pro: int = 14
    deploy_min_balance_uzs: int = 1000
    payment_card: str = ""
    payment_card_holder: str = ""
    payment_provider: str = "disabled"
    payment_merchant_id: str = ""
    payment_secret: str = ""
    payment_webhook_secret: str = ""
    payment_callback_url: str = ""
    domain: str = ""
    public_base_url: str = "http://127.0.0.1:8000"
    webapp_url: str = ""
    captcha_ttl_seconds: int = 300
    captcha_max_attempts: int = 5
    referral_bonus_uzs: int = 500
    subscription_grace_days: int = 3
    auto_create_tables: bool = False
    log_level: str = "INFO"

    @property
    def admin_id_list(self) -> list[int]:
        out=[]
        for item in self.admin_ids.split(','):
            item=item.strip()
            if item.isdigit(): out.append(int(item))
        return list(dict.fromkeys(out))

@lru_cache

def get_settings() -> Settings:
    return Settings()

settings = get_settings()
