"""Automated tests for Lead Inbox PIN authentication and route protection."""

from __future__ import annotations

import os
import re
import unittest
from unittest.mock import patch

from lead_inbox import create_app


class LeadInboxAuthTestCase(unittest.TestCase):
    """Verify server-side PIN verification, HTTP-only sessions, and /inbox protection."""

    TEST_PIN = "482910"

    def setUp(self) -> None:
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": self.TEST_PIN,
                "LEAD_INBOX_PIN": self.TEST_PIN,
                "PIN_MAX_ATTEMPTS": 5,
                "PIN_WINDOW_SECONDS": 60,
            }
        )
        self.client = self.app.test_client()

    def _extract_csrf_token(self, html: str) -> str:
        match = re.search(
            r'<input[^>]+name="csrf_token"[^>]+value="([^"]+)"', html
        )
        self.assertIsNotNone(match, "Expected csrf_token hidden input in HTML")
        return match.group(1)

    def test_unlock_page_renders_required_copy_and_hides_pin(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        self.assertIn("<title>Lead Inbox</title>", html)
        self.assertIn("Lead Inbox", html)
        self.assertIn("Sign in to review and follow up with new leads.", html)
        self.assertIn("Team PIN", html)
        self.assertIn("Unlock inbox", html)
        self.assertIn('type="password"', html)
        self.assertIn('inputmode="numeric"', html)
        self.assertNotIn(self.TEST_PIN, html)

        js_response = self.client.get("/static/js/unlock.js")
        try:
            self.assertEqual(js_response.status_code, 200)
            self.assertNotIn(self.TEST_PIN, js_response.get_data(as_text=True))
        finally:
            js_response.close()

        css_response = self.client.get("/static/css/styles.css")
        try:
            self.assertEqual(css_response.status_code, 200)
            self.assertIn("prefers-reduced-motion", css_response.get_data(as_text=True))
        finally:
            css_response.close()

    def test_unauthenticated_inbox_redirects_to_pin_page(self) -> None:
        response = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/"))

    def test_tampered_session_cookie_is_rejected(self) -> None:
        self.client.set_cookie("lead_inbox_session", "forged.session.payload")
        response = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/"))

    def test_api_unlock_requires_csrf_token(self) -> None:
        response = self.client.post(
            "/api/auth/unlock",
            json={"pin": self.TEST_PIN},
        )
        self.assertEqual(response.status_code, 403)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "invalid_csrf")

    def test_api_unlock_rejects_empty_pin(self) -> None:
        csrf_token = self._extract_csrf_token(self.client.get("/").get_data(as_text=True))
        response = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": "   "},
        )
        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "pin_required")

    def test_api_unlock_incorrect_pin_gives_uniform_generic_error(self) -> None:
        csrf_token = self._extract_csrf_token(self.client.get("/").get_data(as_text=True))

        near_miss = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": "482911"},
        )
        all_wrong = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": "000000"},
        )

        self.assertEqual(near_miss.status_code, 401)
        self.assertEqual(all_wrong.status_code, 401)
        self.assertEqual(near_miss.get_json(), all_wrong.get_json())
        self.assertEqual(
            near_miss.get_json()["message"],
            "Incorrect PIN. Check your code and try again.",
        )

        inbox_check = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(inbox_check.status_code, 302)

    def test_api_unlock_success_sets_httponly_cookie_and_unlocks_inbox(self) -> None:
        csrf_token = self._extract_csrf_token(self.client.get("/").get_data(as_text=True))
        response = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": self.TEST_PIN},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["redirectTo"], "/inbox")

        set_cookie_headers = response.headers.getlist("Set-Cookie")
        session_cookie_header = next(
            (h for h in set_cookie_headers if h.startswith("lead_inbox_session=")),
            "",
        )
        self.assertIn("HttpOnly", session_cookie_header)
        self.assertIn("SameSite=Lax", session_cookie_header)

        inbox_response = self.client.get("/inbox")
        self.assertEqual(inbox_response.status_code, 200)
        inbox_html = inbox_response.get_data(as_text=True)
        self.assertIn("Incoming Leads", inbox_html)
        self.assertIn("Lock inbox", inbox_html)
        self.assertEqual(
            inbox_response.headers.get("Cache-Control"), "no-store, private"
        )
        self.assertEqual(inbox_response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(
            inbox_response.headers.get("X-Content-Type-Options"), "nosniff"
        )

    def test_form_fallback_unlock_and_logout_flow(self) -> None:
        unlock_html = self.client.get("/").get_data(as_text=True)
        csrf_token = self._extract_csrf_token(unlock_html)

        bad_submit = self.client.post(
            "/unlock",
            data={"csrf_token": csrf_token, "pin": "999999"},
        )
        self.assertEqual(bad_submit.status_code, 401)
        self.assertIn(
            "Incorrect PIN. Check your code and try again.",
            bad_submit.get_data(as_text=True),
        )

        good_submit = self.client.post(
            "/unlock",
            data={"csrf_token": csrf_token, "pin": self.TEST_PIN},
            follow_redirects=False,
        )
        self.assertEqual(good_submit.status_code, 302)
        self.assertTrue(good_submit.headers["Location"].endswith("/inbox"))

        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        inbox_csrf = self._extract_csrf_token(inbox_html)

        logout_response = self.client.post(
            "/logout",
            data={"csrf_token": inbox_csrf},
            follow_redirects=True,
        )
        self.assertEqual(logout_response.status_code, 200)
        self.assertIn("Inbox locked.", logout_response.get_data(as_text=True))

        post_logout_inbox = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(post_logout_inbox.status_code, 302)
        self.assertTrue(post_logout_inbox.headers["Location"].endswith("/"))

    def test_rate_limiting_after_repeated_failures(self) -> None:
        csrf_token = self._extract_csrf_token(self.client.get("/").get_data(as_text=True))
        for _ in range(5):
            res = self.client.post(
                "/api/auth/unlock",
                headers={"X-CSRF-Token": csrf_token},
                json={"pin": "111111"},
            )
            self.assertEqual(res.status_code, 401)

        throttled = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": self.TEST_PIN},
        )
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled.get_json()["code"], "rate_limited")

    def test_missing_pin_env_var_returns_503_and_banner(self) -> None:
        unconfigured_app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": "",
                "LEAD_INBOX_PIN": "",
            }
        )
        client = unconfigured_app.test_client()

        page_html = client.get("/").get_data(as_text=True)
        self.assertIn("INBOX_PIN", page_html)
        csrf_token = self._extract_csrf_token(page_html)

        res = client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": "1234"},
        )
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.get_json()["code"], "pin_not_configured")

    def test_production_requires_secret_key_and_marks_cookie_secure(self) -> None:
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=True):
            with self.assertRaises(RuntimeError):
                create_app()

        with patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "SECRET_KEY": "prod-secret-value-for-test",
                "LEAD_INBOX_PIN": "9876",
            },
            clear=True,
        ):
            prod_app = create_app()
            self.assertTrue(prod_app.config["SESSION_COOKIE_SECURE"])
            self.assertTrue(prod_app.config["SESSION_COOKIE_HTTPONLY"])

    def test_api_logout_clears_session(self) -> None:
        csrf_token = self._extract_csrf_token(self.client.get("/").get_data(as_text=True))
        unlock_res = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": self.TEST_PIN},
        )
        self.assertEqual(unlock_res.status_code, 200)

        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        inbox_csrf = self._extract_csrf_token(inbox_html)

        logout_res = self.client.post(
            "/api/auth/logout",
            headers={"X-CSRF-Token": inbox_csrf},
            json={},
        )
        self.assertEqual(logout_res.status_code, 200)
        self.assertTrue(logout_res.get_json()["ok"])

        post_logout_inbox = self.client.get("/inbox", follow_redirects=False)
        self.assertEqual(post_logout_inbox.status_code, 302)


if __name__ == "__main__":
    unittest.main()
