"""Server-side AI lead scoring using the Google Gemini Developer API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .leads import LeadRecord

ALLOWED_SCORE_CATEGORIES: tuple[str, ...] = ("Hot", "Warm", "Cold")
ALLOWED_SCORE_STATUSES: tuple[str, ...] = ("scored", "pending", "failed")
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

GEMINI_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "OBJECT",
    "properties": {
        "category": {
            "type": "STRING",
            "enum": ["Hot", "Warm", "Cold"],
        },
        "reason": {
            "type": "STRING",
        },
    },
    "required": ["category", "reason"],
}

_SYSTEM_PROMPT = (
    "You are a B2B sales lead qualification assistant. "
    "Evaluate BOTH financial readiness (monthly_revenue) and the intent shown in the written description (goals), "
    "along with company and industry, using ONLY the submitted JSON fields: company, industry, monthly_revenue, and goals.\n"
    "Weigh the written description (stated need, specificity, and buying intent) MORE HEAVILY than monthly revenue alone.\n\n"
    "Assign exactly one category:\n"
    "- Hot: The description shows a clear, specific business need or a strong intention to take action, "
    "with a plausible connection to the stated business and revenue. Strong revenue can support a Hot score, "
    "but must not make a vague enquiry Hot by itself.\n"
    "- Warm: The lead appears potentially relevant, but the description is exploratory, incomplete, or lacks clear "
    "timing or next steps; or the revenue and expressed need give mixed signals.\n"
    "- Cold: The description shows little actionable business need or clearly weak intent, especially when paired "
    "with very low or pre-revenue monthly revenue.\n\n"
    "Important scoring rules:\n"
    "- Never classify a lead as Hot based only on high revenue.\n"
    "- Never classify a lead as Cold based only on low revenue; a specific, compelling business need can still be Warm or Hot.\n"
    "- If the description is missing useful detail or evidence is ambiguous, choose Warm and explain that more information is needed.\n"
    "- Do not invent budget, urgency, company size, decision-making authority, or facts the client did not provide.\n"
    "- Do not infer scores from personal or sensitive characteristics.\n\n"
    "Return valid JSON with 'category' ('Hot', 'Warm', or 'Cold') and 'reason': "
    "one concise sentence explaining the score using the stated revenue and the client's description."
)

_ABBREVIATIONS_RE = re.compile(
    r"\b(?:e\.g|i\.e|etc|vs|U\.S|U\.K|Inc|Co|Ltd|Corp|Mr|Ms|Dr)\.",
    re.IGNORECASE,
)


class LeadScoringValidationError(ValueError):
    """Raised when a Gemini model output fails schema or content validation."""


@dataclass(frozen=True)
class LeadScoreResult:
    """Outcome of running AI lead scoring on a lead."""

    status: str  # "scored" | "pending" | "failed"
    category: str | None = None
    explanation: str | None = None
    error: str | None = None
    model: str | None = None
    scored_at: str | None = None
    persisted: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "category": self.category,
            "explanation": self.explanation,
            "error": self.error,
            "model": self.model,
            "scoredAt": self.scored_at,
            "persisted": self.persisted,
        }


def build_business_input(lead: LeadRecord | Mapping[str, object]) -> dict[str, str]:
    """Extract only business fields for AI evaluation (never personal contact fields)."""
    if isinstance(lead, LeadRecord):
        return {
            "company": lead.company,
            "industry": lead.industry,
            "monthly_revenue": lead.monthly_revenue,
            "goals": lead.goals,
        }

    return {
        "company": str(lead.get("company") or "").strip(),
        "industry": str(lead.get("industry") or "").strip(),
        "monthly_revenue": str(lead.get("monthly_revenue") or "").strip(),
        "goals": str(lead.get("goals") or "").strip(),
    }


def _is_single_concise_sentence(text: str) -> bool:
    """Verify reason is a single concise sentence without multi-sentence prose."""
    if not text or len(text) < 10 or len(text) > 280:
        return False
    if "\n" in text or "\r" in text:
        return False

    masked = re.sub(r"(?<=\d)\.(?=\d)", "", text)
    masked = _ABBREVIATIONS_RE.sub("ABBR", masked)
    if re.search(r"[.!?]+(?:\s+|$)(?=\S)", masked):
        return False
    return True


def validate_lead_score_payload(raw_payload: object) -> tuple[str, str]:
    """Validate the Gemini response against the strict {category, reason} contract."""
    if isinstance(raw_payload, str):
        try:
            data = json.loads(raw_payload)
        except json.JSONDecodeError as exc:
            raise LeadScoringValidationError("Model response was not valid JSON.") from exc
    elif isinstance(raw_payload, Mapping):
        data = dict(raw_payload)
    else:
        raise LeadScoringValidationError("Model response must be a JSON object.")

    if set(data.keys()) != {"category", "reason"}:
        raise LeadScoringValidationError(
            "Model response keys did not match schema ('category', 'reason')."
        )

    category = data.get("category")
    if not isinstance(category, str) or category not in ALLOWED_SCORE_CATEGORIES:
        raise LeadScoringValidationError(
            "Model response category must be one of Hot, Warm, or Cold."
        )

    raw_reason = data.get("reason")
    if not isinstance(raw_reason, str):
        raise LeadScoringValidationError("Model response reason must be a string.")
    if "\n" in raw_reason or "\r" in raw_reason:
        raise LeadScoringValidationError("Model response reason must be a single line.")

    reason = " ".join(raw_reason.split())
    if not _is_single_concise_sentence(reason):
        raise LeadScoringValidationError(
            "Model response reason must be a single concise sentence (10-280 chars)."
        )

    return category, reason


class GeminiLeadScorer:
    """Server-side Google Gemini lead scoring client using Structured Outputs."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        timeout_seconds: float = 12.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or DEFAULT_GEMINI_MODEL
        self.timeout_seconds = timeout_seconds

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _sanitize_error(self, message: str) -> str:
        if self.api_key:
            message = message.replace(self.api_key, "[REDACTED]")
        return message[:300]

    def score_lead(
        self, lead: LeadRecord | Mapping[str, object]
    ) -> LeadScoreResult:
        """Score a lead using only business fields. Never raises on API/validation failure."""
        if not self.is_configured():
            return LeadScoreResult(
                status="pending",
                error="GEMINI_API_KEY is not configured.",
                model=self.model,
                persisted=False,
            )

        business_input = build_business_input(lead)
        endpoint = f"{self.BASE_URL}/{quote(self.model, safe='')}:generateContent"
        request_body = {
            "systemInstruction": {
                "parts": [{"text": _SYSTEM_PROMPT}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": json.dumps(business_input, ensure_ascii=False)}],
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_RESPONSE_SCHEMA,
            },
        }

        req = Request(
            url=endpoint,
            data=json.dumps(request_body).encode("utf-8"),
            headers={
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "LeadInbox/1.0",
            },
            method="POST",
        )

        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                raw_response = resp.read().decode("utf-8")
            parsed = json.loads(raw_response)
        except HTTPError as exc:
            detail = ""
            try:
                err_body = json.loads(exc.read().decode("utf-8", errors="replace"))
                if isinstance(err_body, dict) and isinstance(err_body.get("error"), dict):
                    detail = str(err_body["error"].get("message") or "")
            except Exception:
                detail = str(exc.reason or "")
            return LeadScoreResult(
                status="failed",
                error=self._sanitize_error(
                    f"Gemini API returned HTTP {exc.code}: {detail or exc.reason}"
                ),
                model=self.model,
                persisted=False,
            )
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return LeadScoreResult(
                status="failed",
                error=self._sanitize_error(f"Gemini request failed: {exc}"),
                model=self.model,
                persisted=False,
            )

        try:
            candidates = parsed.get("candidates") if isinstance(parsed, dict) else None
            if not isinstance(candidates, list) or not candidates:
                raise LeadScoringValidationError("Gemini response had no candidates.")
            content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
            parts = content.get("parts") if isinstance(content, dict) else None
            if not isinstance(parts, list) or not parts or not isinstance(parts[0], dict):
                raise LeadScoringValidationError("Gemini response candidate had no text parts.")
            text_payload = parts[0].get("text")
            category, reason = validate_lead_score_payload(text_payload)
        except LeadScoringValidationError as exc:
            return LeadScoreResult(
                status="failed",
                error=self._sanitize_error(str(exc)),
                model=self.model,
                persisted=False,
            )

        return LeadScoreResult(
            status="scored",
            category=category,
            explanation=reason,
            model=self.model,
            scored_at=datetime.now(timezone.utc).isoformat(),
            persisted=False,
        )
