from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
DEVELOPMENT_SECRET = "change-me-to-a-long-random-string"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "Meskel Square Parking"
    app_env: str = "local"
    secret_key: str = DEVELOPMENT_SECRET
    public_app_url: str = "http://localhost:5173"
    api_url: str = "http://localhost:8001"
    frontend_origin: str = "http://localhost:5173"
    database_url: str = "sqlite:///./parking.db"

    parking_hourly_rate_cents: int = 4000
    parking_minimum_cents: int = 8000
    parking_currency: str = "ETB"
    parking_timezone: str = "Africa/Addis_Ababa"

    gate_mode: str = "mock"
    gate_base_url: str = "http://192.168.18.60"
    gate_operator: str = "nu"
    gate_ctrl: str = "1"
    gate_close_ctrl: str = "2"
    gate_timeout: int = 5
    gate_passage_id: str = "731"
    gate_entry_passage_id: str = "729"
    gate_exit_passage_id: str = "731"
    gate_agent_token: str = ""
    gate_agent_cloud_url: str = ""
    gate_agent_poll_seconds: int = 2

    anpr_enabled: bool = False
    anpr_camera_url: str = "http://192.168.18.20/cgi-bin/eventManager.cgi?action=attach&codes=[All]"
    anpr_camera_user: str = "admin"
    anpr_camera_password: str = ""
    anpr_ingest_token: str = ""
    anpr_forward_url: str = ""
    anpr_dedupe_seconds: int = 15
    anpr_entry_lanes: str = "1"
    anpr_exit_lanes: str = "2"

    telebirr_mock: bool = True
    telebirr_fabric_app_id: str = ""
    telebirr_app_secret: str = ""
    telebirr_merchant_app_id: str = ""
    telebirr_short_code: str = ""
    telebirr_private_key: str = ""
    telebirr_public_key: str = ""
    telebirr_base_url: str = "https://developerportal.ethiotelebirr.et:38443/apiaccess/payment/gateway"
    telebirr_web_base_url: str = "https://developerportal.ethiotelebirr.et:38443/payment/web/paygate?"
    telebirr_timeout_express: str = "120m"

    admin_name: str = "Admin"
    admin_email: str = ""
    admin_password: str = ""
    staff_seed_password: str = ""

    session_cookie: str = "parking_session"
    csrf_cookie: str = "parking_csrf"
    session_hours: int = 12
    password_reset_minutes: int = Field(default=30, ge=1, le=60)
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_tls_mode: Literal["starttls", "implicit"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_environment(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_security_settings(self) -> Self:
        if self.is_production and (
            self.secret_key == DEVELOPMENT_SECRET or len(self.secret_key.strip().encode("utf-8")) < 32
        ):
            raise ValueError("Set a unique SECRET_KEY of at least 32 bytes in production.")
        if self.smtp_host and not self.smtp_from:
            raise ValueError("Set SMTP_FROM when SMTP_HOST is configured.")
        if self.is_production and self.smtp_host and not self.public_app_url.startswith("https://"):
            raise ValueError("Use an HTTPS PUBLIC_APP_URL for production password reset links.")
        if self.is_production and not self.telebirr_mock:
            urls = (self.telebirr_base_url, self.telebirr_web_base_url)
            if any(urlsplit(url).scheme != "https" or not urlsplit(url).hostname for url in urls):
                raise ValueError("Live Telebirr endpoints must use HTTPS in production.")
        return self

    @property
    def ingest_token(self) -> str:
        return self.anpr_ingest_token or self.gate_agent_token

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cors_origins(self) -> list[str]:
        origins = [self.frontend_origin.rstrip("/")]
        if self.app_env in {"local", "development", "testing"}:
            origins.extend(("http://localhost:5173", "http://127.0.0.1:5173"))
        return list(dict.fromkeys(origin for origin in origins if origin and origin != "*"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
