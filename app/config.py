"""Settings, read from the environment or .env (or the file named in ENV_FILE). Unsafe combinations refuse to start."""
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_local_database(url: str) -> bool:
    parsed = make_url(url)
    # libpq also accepts these in the query string, where they would override the host.
    if {"host", "hostaddr", "service"} & set(parsed.query):
        return False
    return parsed.host in LOCAL_HOSTS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=os.environ.get("ENV_FILE") or ROOT / ".env", extra="ignore")

    environment: Literal["development", "production"] = "development"
    database_url: str
    test_database_url: str = ""
    secret_key: str
    base_url: str = "http://127.0.0.1:8000"
    university_name: str = "UdaanX University"
    portal_name: str = "UdaanX"
    timezone: str = "Asia/Kolkata"
    trusted_proxy_count: int = 0
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = ""
    brevo_api_key: str = ""
    cloudinary_url: str = ""

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def refuse_unsafe(self):
        # Neon and Render hand out postgres:// addresses; SQLAlchemy needs the driver name.
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                self.database_url = "postgresql+psycopg://" + self.database_url[len(prefix):]
        self.base_url = self.base_url.rstrip("/")
        if len(self.secret_key) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if not self.production and not is_local_database(self.database_url):
            raise ValueError("Development mode only runs against a database on this computer")
        if self.production:
            if urlsplit(self.base_url).scheme != "https":
                raise ValueError("BASE_URL must start with https:// in production")
            if not ((self.smtp_host or self.brevo_api_key) and self.mail_from):
                raise ValueError("Production needs MAIL_FROM and either BREVO_API_KEY or SMTP_HOST: sign-up and "
                                 "password reset cannot work without email")
            if not self.cloudinary_url.startswith("cloudinary://"):
                raise ValueError("Production needs CLOUDINARY_URL: photos saved on the server's "
                                 "own disk are lost at every restart")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
