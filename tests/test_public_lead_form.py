"""Automated tests for the public lead submission form (/apply and /api/leads)."""

from __future__ import annotations

import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from lead_inbox import create_app
from lead_inbox.leads import LeadStorageError, SQLiteLeadStorage


class _FailingLeadStorage:
    """Stub storage that simulates persistence failure."""

    def save_lead(self, cleaned):
        raise LeadStorageError("Simulated database outage")


class PublicLeadFormTestCase(unittest.TestCase):
    """Verify public accessibility, validation, persistence, and failure handling."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "test_leads.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "LEAD_INBOX_PIN": "482910",
            }
        )
        self.app.extensions["lead_storage"] = SQLiteLeadStorage(self.db_path)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _extract_csrf_token(self, html: str) -> str:
        match = re.search(
            r'<input[^>]+name="csrf_token"[^>]+value="([^"]+)"', html
        )
        self.assertIsNotNone(match, "Expected csrf_token hidden input in HTML")
        return match.group(1)

    def _valid_payload(self) -> dict[str, str]:
        return {
            "name": "Jordan Taylor",
            "phone": "+44 20 7946 0958",
            "email": "jordan+sales@northstar.co.uk",
            "company": "Northstar Logistics",
            "industry": "Logistics & Supply Chain",
            "monthly_revenue": "$50k - $250k",
            "goals": "Automate inbound lead routing and track team follow-ups.",
        }

    def test_apply_page_is_public_and_renders_all_required_fields(self) -> None:
        response = self.client.get("/apply")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        for label in (
            "Name",
            "Phone Number",
            "Email Address",
            "Company Name",
            "Industry",
            "Monthly Revenue",
            "What are you looking to achieve?",
        ):
            self.assertIn(label, html)

        self.assertIn("Other", html)
        self.assertIn("Other / Prefer to specify", html)
        self.assertNotIn("Unlock inbox", html)

        js_response = self.client.get("/static/js/apply.js")
        try:
            self.assertEqual(js_response.status_code, 200)
        finally:
            js_response.close()

        # Visiting /apply must not grant access to /inbox
        inbox_res = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(inbox_res.status_code, 302)

    def test_api_leads_validates_fields_and_accepts_international_formats(self) -> None:
        csrf_token = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )

        invalid_res = self.client.post(
            "/api/leads",
            headers={"X-CSRF-Token": csrf_token},
            json={
                "name": "",
                "phone": "123",
                "email": "not-an-email",
                "company": "",
                "industry": "Unknown Industry",
                "monthly_revenue": "Invalid Range",
                "goals": "   ",
            },
        )
        self.assertEqual(invalid_res.status_code, 422)
        payload = invalid_res.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(
            set(payload["errors"].keys()),
            {
                "name",
                "phone",
                "email",
                "company",
                "industry",
                "monthly_revenue",
                "goals",
            },
        )

    def test_api_leads_requires_csrf(self) -> None:
        res = self.client.post("/api/leads", json=self._valid_payload())
        self.assertEqual(res.status_code, 403)
        self.assertFalse(res.get_json()["ok"])

    def test_api_leads_persists_valid_lead_to_sqlite(self) -> None:
        csrf_token = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )
        data = self._valid_payload()
        res = self.client.post(
            "/api/leads",
            headers={"X-CSRF-Token": csrf_token},
            json=data,
        )
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["lead"]["reference"], "LI-0001")

        self.assertTrue(os.path.exists(self.db_path))
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT name, phone, email, company, industry, monthly_revenue, goals, status FROM leads"
            ).fetchone()
        finally:
            conn.close()

        self.assertEqual(
            row,
            (
                data["name"],
                data["phone"],
                data["email"],
                data["company"],
                data["industry"],
                data["monthly_revenue"],
                data["goals"],
                "New",
            ),
        )

    def test_api_leads_returns_503_when_storage_fails(self) -> None:
        csrf_token = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )
        self.app.extensions["lead_storage"] = _FailingLeadStorage()

        res = self.client.post(
            "/api/leads",
            headers={"X-CSRF-Token": csrf_token},
            json=self._valid_payload(),
        )
        self.assertEqual(res.status_code, 503)
        body = res.get_json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["code"], "storage_unavailable")

    def test_form_fallback_preserves_values_on_validation_and_storage_failure(self) -> None:
        csrf_token = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )

        # Validation error should preserve valid fields
        bad_post = self.client.post(
            "/apply",
            data={
                "csrf_token": csrf_token,
                "name": "Morgan Lee",
                "phone": "+1 415 555 0199",
                "email": "bad-email",
                "company": "Acme Corp",
                "industry": "Other",
                "monthly_revenue": "Other / Prefer to specify",
                "goals": "Need faster lead follow-up.",
            },
        )
        self.assertEqual(bad_post.status_code, 422)
        bad_html = bad_post.get_data(as_text=True)
        self.assertIn('value="Morgan Lee"', bad_html)
        self.assertIn('value="Acme Corp"', bad_html)
        self.assertIn("Need faster lead follow-up.", bad_html)
        self.assertNotIn("Inquiry received", bad_html)

        # Storage failure should return 503 and preserve all values
        self.app.extensions["lead_storage"] = _FailingLeadStorage()
        fail_post = self.client.post(
            "/apply",
            data={"csrf_token": csrf_token, **self._valid_payload()},
        )
        self.assertEqual(fail_post.status_code, 503)
        fail_html = fail_post.get_data(as_text=True)
        self.assertIn('value="Jordan Taylor"', fail_html)
        self.assertIn("We couldn&#39;t save your inquiry right now.", fail_html)
        self.assertNotIn("Inquiry received", fail_html)

    def test_form_fallback_saves_valid_lead_and_shows_confirmation(self) -> None:
        csrf_token = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )
        res = self.client.post(
            "/apply",
            data={"csrf_token": csrf_token, **self._valid_payload()},
        )
        self.assertEqual(res.status_code, 201)
        html = res.get_data(as_text=True)
        self.assertIn("Inquiry received", html)
        self.assertIn("LI-0001", html)


if __name__ == "__main__":
    unittest.main()
