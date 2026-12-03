from pathlib import Path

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
    cors_origins: list[str] = ["http://localhost:8081", "http://localhost:19006"]
    stress_bundle_path: Path | None = None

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
    def database_connect_args(self) -> dict:
        return {"ssl": "require"} if self.database_ssl else {}


settings = Settings()
