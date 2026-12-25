"""Settings, read from the environment or .env (or the file named in ENV_FILE). Unsafe combinations refuse to start."""
import os
import re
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
    model_config = SettingsConfigDict(env_file=os.environ.get("ENV_FILE") or ROOT / ".env", extra="ignore",
                                      hide_input_in_errors=True)  # settings must not end up in a log

    environment: Literal["development", "production"] = "development"
    database_url: str
    test_database_url: str = ""
    secret_key: str
    base_url: str = os.environ.get("RENDER_EXTERNAL_URL") or "http://127.0.0.1:8000"
    university_name: str = "UdaanX University"
    portal_name: str = "UdaanX"
    timezone: str = "Asia/Kolkata"
    trusted_proxy_count: int = 0
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = ""
    gmail_script_url: str = ""
    gmail_script_key: str = ""
    cloudinary_url: str = ""
    # Used once, by "python -m app.cli prepare", when a new site is set up.
    admin_email: str = ""
    admin_password: str = ""
    sample_data: str = ""

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @property
    def emails(self) -> bool:
        """Whether the site can send email. In development, messages are saved to var/outbox instead."""
        return bool(self.gmail_script_url or self.smtp_host) or not self.production

    @property
    def photos_in_database(self) -> bool:
        """A free server loses the files on its own disk at every restart."""
        return self.production and not self.cloudinary_url

    @model_validator(mode="after")
    def refuse_unsafe(self):
        # Neon's copy button can give a whole psql command around the address.
        if found := re.search(r"postgres(?:ql)?://[^\s'\"]+", self.database_url):
            self.database_url = found[0]
        # Neon and Render hand out postgres:// addresses; SQLAlchemy needs the driver name.
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                self.database_url = "postgresql+psycopg://" + self.database_url[len(prefix):]
        self.base_url = self.base_url.rstrip("/")
        self.sample_data = self.sample_data.strip().lower()
        if len(self.secret_key) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if not self.production and not is_local_database(self.database_url):
            raise ValueError("Development mode only runs against a database on this computer")
        if self.production:
            if urlsplit(self.base_url).scheme != "https":
                raise ValueError("BASE_URL must start with https:// in production")
            by_script = self.gmail_script_url.startswith("https://script.google.com/") and len(self.gmail_script_key) >= 32
            if (self.gmail_script_url and not by_script) or (self.smtp_host and not self.mail_from):
                raise ValueError("Email is only half set up. It needs GMAIL_SCRIPT_URL with a GMAIL_SCRIPT_KEY of at "
                                 "least 32 characters, or SMTP_HOST with MAIL_FROM. Leave all of them empty for no email")
            if self.cloudinary_url and not self.cloudinary_url.startswith("cloudinary://"):
                raise ValueError("CLOUDINARY_URL must start with cloudinary://. Leave it empty to keep photos in the database")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
