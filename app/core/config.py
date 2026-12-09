from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# local: developer machine. development: shared deployed dev server (test users).
# production: real users; requires the in-app authentication middleware.
DEBUG_IDENTITY_ENVS = {"local", "development"}


class Settings(BaseSettings):
    app_name: str = "Fortfolio API"
    app_env: str = "local"
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+asyncpg://fortfolio:fortfolio@localhost:5432/fortfolio"
    database_ssl: bool = False
    # Connections this server may hold: pool_size kept open + max_overflow more under load. Supabase's
    # session pooler refuses clients past its Pool Size (15 by default), so raise that in the Supabase
    # dashboard (Database > Settings) before raising these on Render.
    database_pool_size: int = 5
    database_max_overflow: int = 10
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8081", "http://localhost:19006"]
    stress_bundle_path: Path | None = None
    # Kiwoom REST API. mock = 모의투자 server, live = 실전. Prices are read only;
    # the game never places orders with Kiwoom.
    kiwoom_mode: Literal["mock", "live"] = "mock"
    kiwoom_app_key: SecretStr | None = None
    kiwoom_secret_key: SecretStr | None = None
    # Keep one websocket open for 0B (주식체결) ticks of the symbols the app has priced.
    kiwoom_realtime: bool = False
    # OpenDART key (opendart.fss.or.kr). Without it stock pages show only app/data/financials.json.
    dart_api_key: SecretStr | None = None
    # Web Push (VAPID). Without the key no notification is sent. New key: python -m app.services.push
    vapid_private_key: SecretStr | None = None
    # Contact the push services see for this server; must be an https: or mailto: URL.
    vapid_subject: str = "https://fortfolio-backend-ig9p.onrender.com"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def debug_identity_enabled(self) -> bool:
        return self.app_env in DEBUG_IDENTITY_ENVS

    @property
    def async_database_url(self) -> str:
        """Accept the plain postgres:// URL that provider dashboards hand out."""
        url = self.database_url
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url[len(prefix):]
        return url

    @property
    def kiwoom_credentials(self) -> tuple[str, str] | None:
        app_key = self.kiwoom_app_key.get_secret_value().strip() if self.kiwoom_app_key else ""
        secret_key = self.kiwoom_secret_key.get_secret_value().strip() if self.kiwoom_secret_key else ""
        return (app_key, secret_key) if app_key and secret_key else None

    @property
    def dart_key(self) -> str | None:
        key = self.dart_api_key.get_secret_value().strip() if self.dart_api_key else ""
        return key or None

    @property
    def database_connect_args(self) -> dict:
        return {"ssl": "require"} if self.database_ssl else {}


settings = Settings()
