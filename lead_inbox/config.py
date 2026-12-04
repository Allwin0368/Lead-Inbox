"""Application configuration and lightweight .env file loader."""

from __future__ import annotations

from datetime import timedelta
import os
from pathlib import Path
import secrets


def load_dotenv_file(env_path: Path) -> None:
    """Populate os.environ from a local .env file without overriding existing vars."""
    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue

        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]

        os.environ.setdefault(key, value)


def parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse common environment variable boolean strings."""
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_config(base_dir: Path, overrides: dict | None = None) -> dict:
    """Build Flask configuration dictionary from environment variables."""
    load_dotenv_file(base_dir / ".env")
    overrides = overrides or {}

    app_env = str(
        overrides.get("APP_ENV") or os.environ.get("APP_ENV") or "development"
    ).strip().lower()
    is_production = app_env == "production"
    is_vercel = parse_bool(os.environ.get("VERCEL"), default=False)

    secret_key = (
        overrides.get("SECRET_KEY")
        or os.environ.get("SECRET_KEY")
        or os.environ.get("LEAD_INBOX_SECRET_KEY")
    )
    if not secret_key:
        if is_production:
            raise RuntimeError(
                "SECRET_KEY environment variable is required when APP_ENV=production."
            )
        # Ephemeral key for local development when SECRET_KEY is unset; never hard-coded.
        secret_key = secrets.token_hex(32)

    cookie_secure_default = is_production or is_vercel
    if "SESSION_COOKIE_SECURE" in overrides:
        cookie_secure = bool(overrides["SESSION_COOKIE_SECURE"])
    elif cookie_secure_default:
        cookie_secure = True
    else:
        cookie_secure = parse_bool(
            os.environ.get("SESSION_COOKIE_SECURE"),
            default=False,
        )

    inbox_pin = (
        os.environ.get("INBOX_PIN")
        or os.environ.get("LEAD_INBOX_PIN")
        or ""
    )

    supabase_secret_key = (
        os.environ.get("SUPABASE_SECRET_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or ""
    )

    config = {
        "APP_ENV": app_env,
        "IS_PRODUCTION": is_production,
        "SECRET_KEY": secret_key,
        "INBOX_PIN": inbox_pin,
        "LEAD_INBOX_PIN": inbox_pin,
        "SUPABASE_URL": os.environ.get("SUPABASE_URL", "").strip().rstrip("/"),
        "SUPABASE_PUBLISHABLE_KEY": os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip(),
        "SUPABASE_SECRET_KEY": supabase_secret_key.strip(),
        "RESEND_API_KEY": os.environ.get("RESEND_API_KEY", "").strip(),
        "MAIL_USERNAME": os.environ.get("MAIL_USERNAME", "").strip(),
        "MAIL_APP_PASSWORD": os.environ.get("MAIL_APP_PASSWORD", "").strip(),
        "MAIL_SMTP_HOST": os.environ.get("MAIL_SMTP_HOST", "smtp.gmail.com").strip(),
        "MAIL_SMTP_PORT": int(os.environ.get("MAIL_SMTP_PORT", "587")),
        "EMAIL_FROM": os.environ.get("EMAIL_FROM", "allwinedward4@gmail.com").strip(),
        "EMAIL_TO": os.environ.get("EMAIL_TO", "allwinedward4@gmail.com").strip(),
        "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY", "").strip(),
        "GEMINI_MODEL": (
            os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
            or "gemini-3.5-flash-lite"
        ),
        "APP_BASE_URL": os.environ.get("APP_BASE_URL", "").strip().rstrip("/"),
        "LEAD_INBOX_DB_PATH": os.environ.get("LEAD_INBOX_DB_PATH", "").strip(),
        "SESSION_COOKIE_NAME": "lead_inbox_session",
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": cookie_secure,
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=8),
        "PIN_MAX_ATTEMPTS": int(os.environ.get("PIN_MAX_ATTEMPTS", "5")),
        "PIN_WINDOW_SECONDS": int(os.environ.get("PIN_WINDOW_SECONDS", "60")),
        "MAX_PIN_LENGTH": 32,
    }
    config.update(overrides)
    return config
