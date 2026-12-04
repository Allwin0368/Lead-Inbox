"""Lead Inbox Flask application factory."""

from __future__ import annotations

from pathlib import Path

from flask import Flask, Response, request

from .auth import PinRateLimiter
from .config import build_config
from .leads import build_lead_storage
from .notifications import ResendEmailNotifier
from .routes import main_bp
from .scoring import DEFAULT_GEMINI_MODEL, GeminiLeadScorer


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Lead Inbox Flask application."""
    package_dir = Path(__file__).resolve().parent
    base_dir = package_dir.parent

    app = Flask(
        __name__,
        template_folder=str(package_dir / "templates"),
        static_folder=str(package_dir / "static"),
    )
    app.config.update(build_config(base_dir, overrides=test_config))
    app.extensions["pin_rate_limiter"] = PinRateLimiter()
    app.extensions["lead_storage"] = build_lead_storage(app.config)
    app.extensions["email_notifier"] = ResendEmailNotifier(
        api_key=str(app.config.get("RESEND_API_KEY") or ""),
        email_from=str(app.config.get("EMAIL_FROM") or ""),
        email_to=str(app.config.get("EMAIL_TO") or ""),
        mail_username=str(app.config.get("MAIL_USERNAME") or ""),
        mail_app_password=str(app.config.get("MAIL_APP_PASSWORD") or ""),
        smtp_host=str(app.config.get("MAIL_SMTP_HOST") or "smtp.gmail.com"),
        smtp_port=int(app.config.get("MAIL_SMTP_PORT") or 587),
    )
    app.extensions["lead_scorer"] = GeminiLeadScorer(
        api_key=str(app.config.get("GEMINI_API_KEY") or ""),
        model=str(app.config.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL),
    )

    app.register_blueprint(main_bp)

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        if request.endpoint != "static" and not response.headers.get("Cache-Control"):
            response.headers["Cache-Control"] = "no-store, private"
        return response

    return app
