"""AI scoring tests: Google Gemini Developer API, schema validation, and persistence."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from lead_inbox import create_app
from lead_inbox.leads import LeadRecord, SQLiteLeadStorage
from lead_inbox.scoring import (
    DEFAULT_GEMINI_MODEL,
    GeminiLeadScorer,
    LeadScoringValidationError,
    build_business_input,
    validate_lead_score_payload,
)


class _MockGeminiHTTPResponse:
    def __init__(self, body: object) -> None:
        self._bytes = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class GeminiAIScoringTestCase(unittest.TestCase):
    """Verify Gemini scoring contract, privacy boundaries, persistence, and resilience."""

    PROJECT_ROOT = Path(__file__).resolve().parent.parent

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "gemini_leads.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": "778899",
                "GEMINI_API_KEY": "AIza-test-secret-do-not-leak",
                "GEMINI_MODEL": DEFAULT_GEMINI_MODEL,
            }
        )
        self.app.extensions["lead_storage"] = SQLiteLeadStorage(self.db_path)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _extract_csrf(self, html: str) -> str:
        match = re.search(
            r'<input[^>]+name="csrf_token"[^>]+value="([^"]+)"', html
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def _unlock_session(self) -> str:
        csrf = self._extract_csrf(self.client.get("/").get_data(as_text=True))
        res = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf},
            json={"pin": "778899"},
        )
        self.assertEqual(res.status_code, 200)
        return self._extract_csrf(self.client.get("/inbox").get_data(as_text=True))

    def _sample_lead_payload(self) -> dict[str, str]:
        return {
            "name": "Priya Nair",
            "phone": "+1 415 555 0188",
            "email": "priya@meridiancloud.io",
            "company": "Meridian Cloud",
            "industry": "B2B SaaS / Software",
            "monthly_revenue": "$250k - $1M",
            "goals": "Consolidate inbound enterprise demo requests within 30 days.",
        }

    def test_business_input_excludes_personal_contact_fields(self) -> None:
        lead = LeadRecord.from_row(
            {
                "id": "11111111-2222-3333-4444-555555555555",
                **self._sample_lead_payload(),
                "status": "New",
                "created_at": "2026-12-04T12:00:00+00:00",
            }
        )
        business = build_business_input(lead)
        self.assertEqual(
            set(business.keys()),
            {"company", "industry", "monthly_revenue", "goals"},
        )
        self.assertNotIn("Priya Nair", json.dumps(business))
        self.assertNotIn("priya@meridiancloud.io", json.dumps(business))
        self.assertNotIn("+1 415 555 0188", json.dumps(business))

    def test_validate_lead_score_payload_enforces_schema_and_single_sentence(self) -> None:
        cat, reason = validate_lead_score_payload(
            json.dumps(
                {
                    "category": "Hot",
                    "reason": "Strong $1.5M revenue band and a 30-day timeline indicate immediate buying intent.",
                }
            )
        )
        self.assertEqual(cat, "Hot")
        self.assertIn("$1.5M", reason)

        invalid_cases = [
            "not json",
            {"category": "Urgent", "reason": "Valid single sentence here."},
            {"category": "Warm", "reason": "Valid sentence.", "extra": 1},
            {"category": "Cold", "reason": "Short"},
            {"category": "Warm", "reason": "Sentence one. Sentence two."},
            {"category": "Warm", "reason": "Line one\nLine two."},
        ]
        for bad in invalid_cases:
            with self.assertRaises(LeadScoringValidationError):
                validate_lead_score_payload(bad)

    def test_scorer_sends_only_business_fields_and_handles_missing_key(self) -> None:
        unconfigured = GeminiLeadScorer(api_key="")
        pending_res = unconfigured.score_lead(self._sample_lead_payload())
        self.assertEqual(pending_res.status, "pending")
        self.assertIsNone(pending_res.category)
        self.assertFalse(pending_res.persisted)

        scorer = GeminiLeadScorer(
            api_key="AIza-test-secret-123", model=DEFAULT_GEMINI_MODEL
        )
        captured_requests = []

        def fake_gemini(req, timeout=12.0):
            captured_requests.append(
                {
                    "url": req.full_url,
                    "headers": dict(req.header_items()),
                    "body": json.loads(req.data.decode("utf-8")),
                }
            )
            return _MockGeminiHTTPResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "category": "Hot",
                                                "reason": "Meridian Cloud reports $250k - $1M monthly revenue and an urgent 30-day goal to consolidate demos.",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

        with patch("lead_inbox.scoring.urlopen", side_effect=fake_gemini):
            result = scorer.score_lead(self._sample_lead_payload())

        self.assertEqual(result.status, "scored")
        self.assertEqual(result.category, "Hot")
        self.assertFalse(result.persisted)
        self.assertIn(DEFAULT_GEMINI_MODEL, captured_requests[0]["url"])
        self.assertEqual(
            captured_requests[0]["headers"]["X-goog-api-key"],
            "AIza-test-secret-123",
        )
        user_content = captured_requests[0]["body"]["contents"][0]["parts"][0]["text"]
        system_text = captured_requests[0]["body"]["systemInstruction"]["parts"][0]["text"]
        self.assertIn("Never classify a lead as Hot based only on high revenue", system_text)
        self.assertIn("Never classify a lead as Cold based only on low revenue", system_text)
        self.assertIn("Meridian Cloud", user_content)
        self.assertNotIn("Priya Nair", user_content)
        self.assertNotIn("priya@meridiancloud.io", user_content)
        self.assertNotIn("+1 415 555 0188", user_content)

    def test_scorer_marks_failed_and_redacts_api_key_on_error(self) -> None:
        secret = "AIza-very-secret-key-xyz"
        scorer = GeminiLeadScorer(api_key=secret)

        def fake_http_error(req, timeout=12.0):
            raise HTTPError(
                url=req.full_url,
                code=401,
                msg="Unauthorized",
                hdrs=None,
                fp=BytesIO(
                    json.dumps(
                        {"error": {"message": f"API key not valid: {secret}"}}
                    ).encode("utf-8")
                ),
            )

        with patch("lead_inbox.scoring.urlopen", side_effect=fake_http_error):
            res = scorer.score_lead(self._sample_lead_payload())

        self.assertEqual(res.status, "failed")
        self.assertIsNone(res.category)
        self.assertNotIn(secret, res.error or "")
        self.assertIn("[REDACTED]", res.error or "")

    def test_submission_keeps_lead_when_gemini_fails_and_supports_idempotent_retry(
        self,
    ) -> None:
        apply_csrf = self._extract_csrf(
            self.client.get("/apply").get_data(as_text=True)
        )

        def fail_gemini(req, timeout=12.0):
            raise TimeoutError("Gemini timed out")

        with patch("lead_inbox.scoring.urlopen", side_effect=fail_gemini):
            submit_res = self.client.post(
                "/api/leads",
                headers={"X-CSRF-Token": apply_csrf},
                json=self._sample_lead_payload(),
            )

        self.assertEqual(submit_res.status_code, 201)
        lead_id = submit_res.get_json()["lead"]["id"]

        for path in ("/", "/apply", "/static/js/apply.js", "/static/js/inbox.js"):
            resp = self.client.get(path)
            try:
                self.assertNotIn(
                    "AIza-test-secret-do-not-leak", resp.get_data(as_text=True)
                )
            finally:
                resp.close()

        unauth = self.client.post(f"/api/inbox/leads/{lead_id}/score", json={})
        self.assertEqual(unauth.status_code, 401)

        inbox_csrf = self._unlock_session()

        def succeed_gemini(req, timeout=12.0):
            return _MockGeminiHTTPResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "category": "Warm",
                                                "reason": "Strong SaaS revenue is paired with a clear consolidation need.",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

        with patch("lead_inbox.scoring.urlopen", side_effect=succeed_gemini):
            score_res = self.client.post(
                f"/api/inbox/leads/{lead_id}/score",
                headers={"X-CSRF-Token": inbox_csrf},
                json={},
            )

        self.assertEqual(score_res.status_code, 200)
        body = score_res.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["persisted"])
        self.assertFalse(body["idempotent"])
        self.assertEqual(body["score"]["status"], "scored")
        self.assertEqual(body["score"]["category"], "Warm")

        # Calling score again is idempotent and does not invoke Gemini a second time
        with patch(
            "lead_inbox.scoring.urlopen",
            side_effect=AssertionError("Gemini should not be called again"),
        ):
            repeat_res = self.client.post(
                f"/api/inbox/leads/{lead_id}/score",
                headers={"X-CSRF-Token": inbox_csrf},
                json={},
            )
        self.assertEqual(repeat_res.status_code, 200)
        self.assertTrue(repeat_res.get_json()["idempotent"])

        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        self.assertIn("Warm", inbox_html)
        self.assertIn(
            "Strong SaaS revenue is paired with a clear consolidation need.",
            inbox_html,
        )

    def test_env_example_documents_gemini_vars_without_values(self) -> None:
        env_example = (self.PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertNotIn("OPENAI_API_KEY", env_example)
        for var_name in ("GEMINI_API_KEY=", "GEMINI_MODEL="):
            self.assertIn(var_name, env_example)
            line = next(l for l in env_example.splitlines() if l.startswith(var_name))
            self.assertEqual(line, var_name)


if __name__ == "__main__":
    unittest.main()
