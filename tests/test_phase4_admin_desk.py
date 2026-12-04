"""Phase 4 tests: sales follow-up status updates, AI score preservation, and inbox UI."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lead_inbox import create_app
from lead_inbox.leads import SQLiteLeadStorage, format_tel_href


class _MockGeminiResponse:
    def __init__(self, category: str, reason: str) -> None:
        self._bytes = json.dumps(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {"category": category, "reason": reason}
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
        ).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class Phase4AdminDeskTestCase(unittest.TestCase):
    """Verify Phase 4 follow-up status controls, filters, Call button, and protection."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "phase4_leads.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": "998877",
                "GEMINI_API_KEY": "AIza-test-phase4-only",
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

    def _unlock(self) -> str:
        csrf = self._extract_csrf(self.client.get("/").get_data(as_text=True))
        res = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf},
            json={"pin": "998877"},
        )
        self.assertEqual(res.status_code, 200)
        return self._extract_csrf(self.client.get("/inbox").get_data(as_text=True))

    def test_followup_status_update_is_protected_and_preserves_ai_score(self) -> None:
        apply_csrf = self._extract_csrf(
            self.client.get("/apply").get_data(as_text=True)
        )
        with patch(
            "lead_inbox.scoring.urlopen",
            return_value=_MockGeminiResponse(
                "Hot",
                "High monthly revenue and immediate rollout timeline indicate strong fit.",
            ),
        ):
            create_res = self.client.post(
                "/api/leads",
                headers={"X-CSRF-Token": apply_csrf},
                json={
                    "name": "Marcus Vance",
                    "phone": "+1 312 555 0190",
                    "email": "marcus@vancegroup.com",
                    "company": "Vance Group",
                    "industry": "Financial Services & Insurance",
                    "monthly_revenue": "$250k - $1M",
                    "goals": "Roll out centralized lead triage this month.",
                },
            )
        self.assertEqual(create_res.status_code, 201)
        lead_id = create_res.get_json()["lead"]["id"]

        # Unauthenticated status update must be rejected
        unauth = self.client.patch(
            f"/api/inbox/leads/{lead_id}/status",
            json={"status": "Contacted"},
        )
        self.assertEqual(unauth.status_code, 401)

        inbox_csrf = self._unlock()

        # Invalid status rejected
        bad = self.client.patch(
            f"/api/inbox/leads/{lead_id}/status",
            headers={"X-CSRF-Token": inbox_csrf},
            json={"status": "Closed Won"},
        )
        self.assertEqual(bad.status_code, 422)

        # Valid status updates persist and preserve AI score & explanation
        for next_status in ("Contacted", "Meeting Scheduled", "Not Relevant", "New"):
            res = self.client.patch(
                f"/api/inbox/leads/{lead_id}/status",
                headers={"X-CSRF-Token": inbox_csrf},
                json={"status": next_status},
            )
            self.assertEqual(res.status_code, 200)
            updated = res.get_json()["lead"]
            self.assertEqual(updated["status"], next_status)
            self.assertEqual(updated["ai_category"], "Hot")
            self.assertEqual(
                updated["ai_explanation"],
                "High monthly revenue and immediate rollout timeline indicate strong fit.",
            )

        # Inbox page renders compact row with Details button and hidden details panel
        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        self.assertIn('id="inbox-search"', inbox_html)
        self.assertIn('id="filter-status"', inbox_html)
        self.assertIn('id="filter-score"', inbox_html)
        self.assertIn('class="btn btn-secondary btn-sm details-toggle-btn"', inbox_html)
        self.assertIn('aria-expanded="false"', inbox_html)
        self.assertIn(f'id="details-{lead_id}"', inbox_html)
        self.assertIn('class="lead-details-panel is-hidden"', inbox_html)
        self.assertIn('href="tel:+13125550190"', inbox_html)
        self.assertIn("Meeting Scheduled", inbox_html)
        self.assertIn("Not Relevant", inbox_html)

    def test_format_tel_href_preserves_international_prefix_and_rejects_invalid(self) -> None:
        self.assertEqual(format_tel_href("+1 (312) 555-0190"), "tel:+13125550190")
        self.assertEqual(format_tel_href("+91 98765-43210"), "tel:+919876543210")
        self.assertEqual(format_tel_href("(555) 234-5678"), "tel:5552345678")
        self.assertIsNone(format_tel_href(""))
        self.assertIsNone(format_tel_href("123"))
        self.assertIsNone(format_tel_href("abc"))

    def test_delete_lead_requires_auth_and_persists_after_refresh(self) -> None:
        apply_csrf = self._extract_csrf(
            self.client.get("/apply").get_data(as_text=True)
        )
        with patch(
            "lead_inbox.scoring.urlopen",
            return_value=_MockGeminiResponse(
                "Warm",
                "Clear company context with exploratory goals.",
            ),
        ):
            create_res = self.client.post(
                "/api/leads",
                headers={"X-CSRF-Token": apply_csrf},
                json={
                    "name": "Delete Target",
                    "phone": "+1 415 555 0177",
                    "email": "target@example.com",
                    "company": "Target Co",
                    "industry": "Other",
                    "monthly_revenue": "$10k - $50k",
                    "goals": "Evaluate CRM options.",
                },
            )
        self.assertEqual(create_res.status_code, 201)
        lead_id = create_res.get_json()["lead"]["id"]

        # Unauthenticated delete must be rejected
        unauth = self.client.delete(f"/api/inbox/leads/{lead_id}")
        self.assertEqual(unauth.status_code, 401)

        inbox_csrf = self._unlock()
        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        self.assertIn(f'data-delete-id="{lead_id}"', inbox_html)

        # Confirmed delete removes lead permanently
        del_res = self.client.delete(
            f"/api/inbox/leads/{lead_id}",
            headers={"X-CSRF-Token": inbox_csrf},
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertTrue(del_res.get_json()["ok"])

        # Subsequent delete returns 404 and /inbox no longer contains the lead
        repeat_del = self.client.delete(
            f"/api/inbox/leads/{lead_id}",
            headers={"X-CSRF-Token": inbox_csrf},
        )
        self.assertEqual(repeat_del.status_code, 404)

        refreshed_html = self.client.get("/inbox").get_data(as_text=True)
        self.assertNotIn("Delete Target", refreshed_html)


if __name__ == "__main__":
    unittest.main()
