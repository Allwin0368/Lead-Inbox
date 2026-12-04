"""Lead form options, server-side validation, and Supabase / SQLite storage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


INDUSTRY_OPTIONS: tuple[str, ...] = (
    "B2B SaaS / Software",
    "Professional Services & Consulting",
    "Financial Services & Insurance",
    "Healthcare & Life Sciences",
    "E-commerce & Retail",
    "Manufacturing & Industrial",
    "Real Estate & Construction",
    "Education & Training",
    "Media, Marketing & Agencies",
    "Logistics & Supply Chain",
    "Other",
)

MONTHLY_REVENUE_OPTIONS: tuple[str, ...] = (
    "Pre-revenue / Under $10k",
    "$10k - $50k",
    "$50k - $250k",
    "$250k - $1M",
    "$1M+",
    "Other / Prefer to specify",
)

LEAD_FIELD_KEYS: tuple[str, ...] = (
    "name",
    "phone",
    "email",
    "company",
    "industry",
    "monthly_revenue",
    "goals",
)

FOLLOWUP_STATUS_OPTIONS: tuple[str, ...] = (
    "New",
    "Contacted",
    "Meeting Scheduled",
    "Not Relevant",
)

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
_PHONE_ALLOWED_RE = re.compile(r"^[0-9+\-().\s]+$")

_SUPABASE_SELECT_COLUMNS = (
    "id,name,phone,email,company,industry,monthly_revenue,goals,"
    "status,follow_up_status,ai_category,ai_explanation,ai_status,ai_error,ai_scored_at,"
    "notification_status,notification_error,notified_at,created_at"
)


class LeadStorageError(Exception):
    """Raised when a lead cannot be read from or persisted to storage."""


class LeadStorageNotConfiguredError(LeadStorageError):
    """Raised when Supabase storage environment variables are missing."""


def format_tel_href(phone: str | None) -> str | None:
    """Convert a submitted phone number into a valid tel: URI, preserving leading '+'."""
    if not isinstance(phone, str):
        return None
    stripped = phone.strip()
    if not stripped:
        return None
    has_plus = stripped.startswith("+")
    digits = re.sub(r"\D", "", stripped)
    if len(digits) < 7 or len(digits) > 15:
        return None
    return f"tel:{'+' if has_plus else ''}{digits}"


def format_lead_reference(lead_id: str | int) -> str:
    """Create a short human-friendly reference code from a UUID or integer ID."""
    if isinstance(lead_id, int):
        return f"LI-{lead_id:04d}"
    text = str(lead_id).strip()
    if text.isdigit():
        return f"LI-{int(text):04d}"
    compact = re.sub(r"[^a-zA-Z0-9]", "", text)[:8].upper()
    return f"LI-{compact}" if compact else "LI-NEW"


@dataclass(frozen=True)
class LeadRecord:
    """Normalized lead record shared across Supabase, SQLite, routes, and UI."""

    id: str
    reference: str
    name: str
    phone: str
    email: str
    company: str
    industry: str
    monthly_revenue: str
    goals: str
    status: str
    ai_category: str | None
    ai_explanation: str | None
    notification_status: str
    notification_error: str | None
    notified_at: str | None
    created_at: str
    ai_status: str = "pending"
    ai_error: str | None = None
    ai_scored_at: str | None = None

    @property
    def tel_href(self) -> str | None:
        return format_tel_href(self.phone)

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> LeadRecord:
        raw_id = row.get("id", "")
        lead_id = str(raw_id)
        ai_category = (
            str(row["ai_category"]) if row.get("ai_category") is not None else None
        )
        raw_ai_status = row.get("ai_status")
        ai_status = (
            str(raw_ai_status)
            if raw_ai_status is not None
            else ("scored" if ai_category else "pending")
        )
        resolved_status = str(
            row.get("follow_up_status") or row.get("status") or "New"
        )
        return cls(
            id=lead_id,
            reference=format_lead_reference(raw_id if isinstance(raw_id, int) else lead_id),
            name=str(row.get("name") or ""),
            phone=str(row.get("phone") or ""),
            email=str(row.get("email") or ""),
            company=str(row.get("company") or ""),
            industry=str(row.get("industry") or ""),
            monthly_revenue=str(row.get("monthly_revenue") or ""),
            goals=str(row.get("goals") or ""),
            status=resolved_status,
            ai_category=ai_category,
            ai_explanation=(
                str(row["ai_explanation"])
                if row.get("ai_explanation") is not None
                else None
            ),
            notification_status=str(row.get("notification_status") or "pending"),
            notification_error=(
                str(row["notification_error"])
                if row.get("notification_error") is not None
                else None
            ),
            notified_at=(
                str(row["notified_at"]) if row.get("notified_at") is not None else None
            ),
            created_at=str(row.get("created_at") or ""),
            ai_status=ai_status,
            ai_error=(
                str(row["ai_error"]) if row.get("ai_error") is not None else None
            ),
            ai_scored_at=(
                str(row["ai_scored_at"]) if row.get("ai_scored_at") is not None else None
            ),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "reference": self.reference,
            "name": self.name,
            "phone": self.phone,
            "tel_href": self.tel_href,
            "email": self.email,
            "company": self.company,
            "industry": self.industry,
            "monthly_revenue": self.monthly_revenue,
            "goals": self.goals,
            "status": self.status,
            "follow_up_status": self.status,
            "ai_category": self.ai_category,
            "ai_explanation": self.ai_explanation,
            "ai_status": self.ai_status,
            "ai_error": self.ai_error,
            "ai_scored_at": self.ai_scored_at,
            "notification_status": self.notification_status,
            "notification_error": self.notification_error,
            "notified_at": self.notified_at,
            "created_at": self.created_at,
        }


def empty_lead_values() -> dict[str, str]:
    """Return an empty dictionary of lead form fields."""
    return {key: "" for key in LEAD_FIELD_KEYS}


def _clean_text(raw: object) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def validate_lead_payload(
    payload: Mapping[str, object],
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate and normalize public lead form fields.

    Returns (cleaned_values, field_errors).
    """
    cleaned = {key: _clean_text(payload.get(key)) for key in LEAD_FIELD_KEYS}
    errors: dict[str, str] = {}

    if not cleaned["name"]:
        errors["name"] = "Enter your full name."
    elif len(cleaned["name"]) > 120:
        errors["name"] = "Name must be 120 characters or fewer."

    phone = cleaned["phone"]
    if not phone:
        errors["phone"] = "Enter a phone number so our team can reach you."
    elif len(phone) > 32 or not _PHONE_ALLOWED_RE.match(phone):
        errors["phone"] = (
            "Enter a valid phone number (digits, spaces, +, -, or parentheses)."
        )
    else:
        digit_count = sum(1 for ch in phone if ch.isdigit())
        if digit_count < 7 or digit_count > 15:
            errors["phone"] = (
                "Enter a valid phone number with 7 to 15 digits (for example, +1 555 234 5678)."
            )

    email = cleaned["email"]
    if not email:
        errors["email"] = "Enter your work email address."
    elif len(email) > 254 or not _EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address (for example, alex@company.com)."

    if not cleaned["company"]:
        errors["company"] = "Enter your company name."
    elif len(cleaned["company"]) > 150:
        errors["company"] = "Company name must be 150 characters or fewer."

    if not cleaned["industry"]:
        errors["industry"] = "Select your industry."
    elif cleaned["industry"] not in INDUSTRY_OPTIONS:
        errors["industry"] = "Choose a valid industry from the list."

    if not cleaned["monthly_revenue"]:
        errors["monthly_revenue"] = "Select your approximate monthly revenue."
    elif cleaned["monthly_revenue"] not in MONTHLY_REVENUE_OPTIONS:
        errors["monthly_revenue"] = "Choose a valid monthly revenue range."

    if not cleaned["goals"]:
        errors["goals"] = "Tell us briefly what you are looking to achieve."
    elif len(cleaned["goals"]) > 2000:
        errors["goals"] = "Please keep your message within 2,000 characters."

    return cleaned, errors


class SupabaseLeadStorage:
    """Server-side Supabase PostgreSQL storage via PostgREST."""

    def __init__(
        self,
        supabase_url: str,
        secret_key: str,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.supabase_url = supabase_url.strip().rstrip("/")
        self.secret_key = secret_key.strip()
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return bool(self.supabase_url and self.secret_key)

    def _require_configured(self) -> None:
        if not self.is_configured():
            raise LeadStorageNotConfiguredError(
                "Supabase storage is not configured. Set SUPABASE_URL and SUPABASE_SECRET_KEY."
            )

    def _request(
        self,
        method: str,
        path_and_query: str,
        *,
        payload: dict[str, object] | None = None,
        prefer: str | None = None,
    ) -> list[dict[str, object]]:
        self._require_configured()
        url = f"{self.supabase_url}/rest/v1/{path_and_query.lstrip('/')}"
        headers = {
            "apikey": self.secret_key,
            "Authorization": f"Bearer {self.secret_key}",
            "Accept": "application/json",
        }
        body_bytes: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(payload).encode("utf-8")
        if prefer:
            headers["Prefer"] = prefer

        req = Request(url=url, data=body_bytes, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
        except HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                detail = ""
            raise LeadStorageError(
                f"Supabase request failed with HTTP {exc.code}: {detail}"
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise LeadStorageError("Unable to reach Supabase storage.") from exc

        if not raw.strip():
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LeadStorageError("Unexpected response format from Supabase.") from exc

        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            return [parsed]
        return []

    def save_lead(self, cleaned: Mapping[str, str]) -> LeadRecord:
        """Persist a new lead in Supabase with status='New'."""
        rows = self._request(
            "POST",
            "leads",
            payload={
                "name": cleaned["name"],
                "phone": cleaned["phone"],
                "email": cleaned["email"],
                "company": cleaned["company"],
                "industry": cleaned["industry"],
                "monthly_revenue": cleaned["monthly_revenue"],
                "goals": cleaned["goals"],
                "status": "New",
                "notification_status": "pending",
            },
            prefer="return=representation",
        )
        if not rows:
            raise LeadStorageError("Supabase did not return the saved lead record.")
        return LeadRecord.from_row(rows[0])

    def list_leads(self, limit: int = 100) -> list[LeadRecord]:
        """List leads ordered newest first."""
        rows = self._request(
            "GET",
            f"leads?select={_SUPABASE_SELECT_COLUMNS}&order=created_at.desc&limit={int(limit)}",
        )
        return [LeadRecord.from_row(row) for row in rows]

    def get_lead(self, lead_id: str) -> LeadRecord | None:
        """Fetch a single lead by ID."""
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "GET",
            f"leads?id=eq.{encoded_id}&select={_SUPABASE_SELECT_COLUMNS}&limit=1",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only follow_up_status without altering AI score or lead details."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={"follow_up_status": status},
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_ai_score_state(
        self,
        lead_id: str,
        *,
        status: str,
        category: str | None = None,
        explanation: str | None = None,
        error: str | None = None,
        scored_at: str | None = None,
    ) -> LeadRecord | None:
        """Persist AI scoring result onto an existing lead record."""
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={
                "ai_status": status,
                "ai_category": category,
                "ai_explanation": explanation,
                "ai_error": error[:500] if error else None,
                "ai_scored_at": scored_at,
            },
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only follow_up_status without altering AI score or lead details."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={"follow_up_status": status},
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_notification_state(
        self,
        lead_id: str,
        *,
        status: str,
        error: str | None = None,
        notified_at: str | None = None,
    ) -> LeadRecord | None:
        """Record notification delivery status on a saved lead."""
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={
                "notification_status": status,
                "notification_error": error[:500] if error else None,
                "notified_at": notified_at,
            },
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only follow_up_status without altering AI score or lead details."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={"follow_up_status": status},
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_ai_score_state(
        self,
        lead_id: str,
        *,
        status: str,
        category: str | None = None,
        explanation: str | None = None,
        error: str | None = None,
        scored_at: str | None = None,
    ) -> LeadRecord | None:
        """Persist AI scoring result onto an existing lead record."""
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={
                "ai_status": status,
                "ai_category": category,
                "ai_explanation": explanation,
                "ai_error": error[:500] if error else None,
                "ai_scored_at": scored_at,
            },
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only follow_up_status without altering AI score or lead details."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        encoded_id = quote(str(lead_id), safe="")
        rows = self._request(
            "PATCH",
            f"leads?id=eq.{encoded_id}",
            payload={"follow_up_status": status},
            prefer="return=representation",
        )
        if not rows:
            return None
        return LeadRecord.from_row(rows[0])

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        encoded_id = quote(clean_id, safe="")
        rows = self._request(
            "DELETE",
            f"leads?id=eq.{encoded_id}",
            prefer="return=representation",
        )
        return len(rows) > 0


class SQLiteLeadStorage:
    """Optional SQLite storage backend for explicit local/offline testing."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def is_configured(self) -> bool:
        return bool(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def ensure_schema(self) -> None:
        """Create the leads table if it does not yet exist."""
        try:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS leads (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            name TEXT NOT NULL,
                            phone TEXT NOT NULL,
                            email TEXT NOT NULL,
                            company TEXT NOT NULL,
                            industry TEXT NOT NULL,
                            monthly_revenue TEXT NOT NULL,
                            goals TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'New',
                            follow_up_status TEXT NOT NULL DEFAULT 'New',
                            ai_category TEXT NULL,
                            ai_explanation TEXT NULL,
                            ai_status TEXT NOT NULL DEFAULT 'pending',
                            ai_error TEXT NULL,
                            ai_scored_at TEXT NULL,
                            notification_status TEXT NOT NULL DEFAULT 'pending',
                            notification_error TEXT NULL,
                            notified_at TEXT NULL,
                            created_at TEXT NOT NULL
                        )
                        """
                    )
                    existing_cols = {
                        row["name"]
                        for row in conn.execute("PRAGMA table_info(leads)").fetchall()
                    }
                    required_cols = [
                        ("follow_up_status", "TEXT NOT NULL DEFAULT 'New'"),
                        ("ai_category", "TEXT NULL"),
                        ("ai_explanation", "TEXT NULL"),
                        ("ai_status", "TEXT NOT NULL DEFAULT 'pending'"),
                        ("ai_error", "TEXT NULL"),
                        ("ai_scored_at", "TEXT NULL"),
                        ("notification_status", "TEXT NOT NULL DEFAULT 'pending'"),
                        ("notification_error", "TEXT NULL"),
                        ("notified_at", "TEXT NULL"),
                    ]
                    added_followup = False
                    for col_name, col_def in required_cols:
                        if col_name not in existing_cols:
                            conn.execute(
                                f"ALTER TABLE leads ADD COLUMN {col_name} {col_def}"
                            )
                            if col_name == "follow_up_status":
                                added_followup = True
                    if added_followup and "status" in existing_cols:
                        conn.execute(
                            "UPDATE leads SET follow_up_status = status WHERE status IS NOT NULL AND status != ''"
                        )
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to initialize lead storage.") from exc

    def save_lead(self, cleaned: Mapping[str, str]) -> LeadRecord:
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO leads (
                            name, phone, email, company, industry,
                            monthly_revenue, goals, status,
                            notification_status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'New', 'pending', ?)
                        """,
                        (
                            cleaned["name"],
                            cleaned["phone"],
                            cleaned["email"],
                            cleaned["company"],
                            cleaned["industry"],
                            cleaned["monthly_revenue"],
                            cleaned["goals"],
                            created_at,
                        ),
                    )
                    lead_id = cursor.lastrowid
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to persist lead submission.") from exc

        if row is None:
            raise LeadStorageError("Lead storage did not confirm a saved record.")
        return LeadRecord.from_row(dict(row))

    def list_leads(self, limit: int = 100) -> list[LeadRecord]:
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM leads ORDER BY created_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to read leads from storage.") from exc
        return [LeadRecord.from_row(dict(row)) for row in rows]

    def get_lead(self, lead_id: str) -> LeadRecord | None:
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM leads WHERE id = ?", (lead_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to read lead from storage.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only the sales follow-up status without altering AI score fields."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE leads SET follow_up_status = ?, status = ? WHERE id = ?",
                        (status, status, lead_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update follow-up status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_ai_score_state(
        self,
        lead_id: str,
        *,
        status: str,
        category: str | None = None,
        explanation: str | None = None,
        error: str | None = None,
        scored_at: str | None = None,
    ) -> LeadRecord | None:
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE leads
                        SET ai_status = ?,
                            ai_category = ?,
                            ai_explanation = ?,
                            ai_error = ?,
                            ai_scored_at = ?
                        WHERE id = ?
                        """,
                        (
                            status,
                            category,
                            explanation,
                            error[:500] if error else None,
                            scored_at,
                            lead_id,
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update AI score status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only the sales follow-up status without altering AI score fields."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE leads SET follow_up_status = ?, status = ? WHERE id = ?",
                        (status, status, lead_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update follow-up status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_notification_state(
        self,
        lead_id: str,
        *,
        status: str,
        error: str | None = None,
        notified_at: str | None = None,
    ) -> LeadRecord | None:
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE leads
                        SET notification_status = ?,
                            notification_error = ?,
                            notified_at = ?
                        WHERE id = ?
                        """,
                        (status, error[:500] if error else None, notified_at, lead_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update notification status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only the sales follow-up status without altering AI score fields."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE leads SET follow_up_status = ?, status = ? WHERE id = ?",
                        (status, status, lead_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update follow-up status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_ai_score_state(
        self,
        lead_id: str,
        *,
        status: str,
        category: str | None = None,
        explanation: str | None = None,
        error: str | None = None,
        scored_at: str | None = None,
    ) -> LeadRecord | None:
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE leads
                        SET ai_status = ?,
                            ai_category = ?,
                            ai_explanation = ?,
                            ai_error = ?,
                            ai_scored_at = ?
                        WHERE id = ?
                        """,
                        (
                            status,
                            category,
                            explanation,
                            error[:500] if error else None,
                            scored_at,
                            lead_id,
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update AI score status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc

    def update_followup_status(self, lead_id: str, status: str) -> LeadRecord | None:
        """Update only the sales follow-up status without altering AI score fields."""
        if status not in FOLLOWUP_STATUS_OPTIONS:
            raise ValueError(f"Unsupported follow-up status: {status}")
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "UPDATE leads SET follow_up_status = ?, status = ? WHERE id = ?",
                        (status, status, lead_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM leads WHERE id = ?", (lead_id,)
                    ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to update follow-up status.") from exc
        return LeadRecord.from_row(dict(row)) if row else None

    def delete_lead(self, lead_id: str) -> bool:
        """Permanently delete a single lead by ID. Returns True if a row was deleted."""
        clean_id = str(lead_id).strip()
        if not clean_id:
            return False
        try:
            self.ensure_schema()
            conn = self._connect()
            try:
                with conn:
                    cursor = conn.execute(
                        "DELETE FROM leads WHERE id = ?", (clean_id,)
                    )
                    return cursor.rowcount > 0
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise LeadStorageError("Unable to delete lead.") from exc


def build_lead_storage(config: Mapping[str, object]):
    """Select Supabase storage by default, or SQLite if LEAD_INBOX_DB_PATH is set."""
    db_path = str(config.get("LEAD_INBOX_DB_PATH") or "").strip()
    if db_path:
        return SQLiteLeadStorage(db_path)

    return SupabaseLeadStorage(
        supabase_url=str(config.get("SUPABASE_URL") or ""),
        secret_key=str(config.get("SUPABASE_SECRET_KEY") or ""),
    )
