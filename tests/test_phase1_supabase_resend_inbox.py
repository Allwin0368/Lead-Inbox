"""Phase 1 tests: Supabase storage, Resend notifications, live inbox API, and retry flow."""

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
from lead_inbox.leads import LeadRecord, SQLiteLeadStorage, SupabaseLeadStorage
from lead_inbox.notifications import NotificationResult, ResendEmailNotifier


class _MockHTTPResponse:
    def __init__(self, body: object, status: int = 200) -> None:
        self._bytes = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _StubNotifier:
    def __init__(self, results: list[NotificationResult]) -> None:
        self._results = list(results)
        self.calls: list[tuple[LeadRecord, str]] = []

    def is_configured(self) -> bool:
        return True

    def send_new_lead_notification(
        self, lead: LeadRecord, inbox_url: str
    ) -> NotificationResult:
        self.calls.append((lead, inbox_url))
        if self._results:
            return self._results.pop(0)
        return NotificationResult(ok=True, message_id="msg_default")


class Phase1IntegrationTestCase(unittest.TestCase):
    """Verify Phase 1 Supabase, Resend, RLS migration, and live inbox features."""

    PROJECT_ROOT = Path(__file__).resolve().parent.parent

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "phase1_leads.db")
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": "558899",
                "APP_BASE_URL": "https://lead-inbox.example.com",
                "GEMINI_API_KEY": "",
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
        self.assertIsNotNone(match)
        return match.group(1)

    def _unlock_session(self) -> str:
        csrf_token = self._extract_csrf_token(
            self.client.get("/").get_data(as_text=True)
        )
        res = self.client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": csrf_token},
            json={"pin": "558899"},
        )
        self.assertEqual(res.status_code, 200)
        inbox_html = self.client.get("/inbox").get_data(as_text=True)
        return self._extract_csrf_token(inbox_html)

    def _sample_lead(self, name: str = "Elena Rostova") -> dict[str, str]:
        return {
            "name": name,
            "phone": "+1 415 555 0142",
            "email": "elena@apexindustrial.com",
            "company": "Apex Industrial",
            "industry": "Manufacturing & Industrial",
            "monthly_revenue": "$250k - $1M",
            "goals": "Replace spreadsheets with a centralized sales inbox.",
        }

    def test_unconfigured_supabase_returns_503_and_renders_inbox_notice(self) -> None:
        unconfigured = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-only-signing-key-not-used-in-prod",
                "INBOX_PIN": "112233",
                "SUPABASE_URL": "",
                "SUPABASE_SECRET_KEY": "",
                "LEAD_INBOX_DB_PATH": self.db_path,
            }
        )
        self.assertIsInstance(unconfigured.extensions["lead_storage"], SupabaseLeadStorage)
        client = unconfigured.test_client()

        apply_csrf = self._extract_csrf_token(
            client.get("/apply").get_data(as_text=True)
        )
        submit_res = client.post(
            "/api/leads",
            headers={"X-CSRF-Token": apply_csrf},
            json=self._sample_lead(),
        )
        self.assertEqual(submit_res.status_code, 503)
        self.assertEqual(submit_res.get_json()["code"], "storage_unavailable")

        unlock_csrf = self._extract_csrf_token(
            client.get("/").get_data(as_text=True)
        )
        client.post(
            "/api/auth/unlock",
            headers={"X-CSRF-Token": unlock_csrf},
            json={"pin": "112233"},
        )
        inbox_res = client.get("/inbox")
        self.assertEqual(inbox_res.status_code, 200)
        self.assertIn("SUPABASE_URL", inbox_res.get_data(as_text=True))

    def test_supabase_storage_client_inserts_lists_and_updates(self) -> None:
        storage = SupabaseLeadStorage(
            supabase_url="https://demo.supabase.co",
            secret_key="sb_secret_test_only",
        )
        captured_requests = []

        def fake_urlopen(req, timeout=10.0):
            captured_requests.append(
                {
                    "url": req.full_url,
                    "method": req.get_method(),
                    "headers": dict(req.header_items()),
                    "body": json.loads(req.data.decode("utf-8")) if req.data else None,
                }
            )
            if req.get_method() == "POST":
                return _MockHTTPResponse(
                    [
                        {
                            "id": "11111111-2222-3333-4444-555555555555",
                            **self._sample_lead(),
                            "status": "New",
                            "ai_category": None,
                            "ai_explanation": None,
                            "notification_status": "pending",
                            "notification_error": None,
                            "notified_at": None,
                            "created_at": "2026-12-04T10:00:00+00:00",
                        }
                    ]
                )
            return _MockHTTPResponse(
                [
                    {
                        "id": "11111111-2222-3333-4444-555555555555",
                        **self._sample_lead(),
                        "status": "New",
                        "ai_category": None,
                        "ai_explanation": None,
                        "notification_status": "sent",
                        "notification_error": None,
                        "notified_at": "2026-12-04T10:00:01+00:00",
                        "created_at": "2026-12-04T10:00:00+00:00",
                    }
                ]
            )

        with patch("lead_inbox.leads.urlopen", side_effect=fake_urlopen):
            saved = storage.save_lead(self._sample_lead())
            self.assertEqual(saved.status, "New")
            self.assertEqual(saved.reference, "LI-11111111")

            listed = storage.list_leads()
            self.assertEqual(len(listed), 1)

            updated = storage.update_notification_state(
                saved.id, status="sent", notified_at="2026-12-04T10:00:01+00:00"
            )
            self.assertEqual(updated.notification_status, "sent")

        self.assertEqual(
            captured_requests[0]["headers"]["Apikey"], "sb_secret_test_only"
        )
        self.assertEqual(captured_requests[0]["body"]["status"], "New")
        self.assertIn("order=created_at.desc", captured_requests[1]["url"])

    def test_resend_notifier_formats_all_fields_and_handles_http_errors(self) -> None:
        notifier = ResendEmailNotifier(
            api_key="re_test_key",
            email_from="allwinedward4@gmail.com",
            email_to="allwinedward4@gmail.com",
        )
        lead = LeadRecord.from_row(
            {
                "id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                **self._sample_lead(name="Sam <script>alert(1)</script>"),
                "status": "New",
                "notification_status": "pending",
                "created_at": "2026-12-04T10:00:00+00:00",
            }
        )

        sent_payloads = []

        def fake_success(req, timeout=10.0):
            sent_payloads.append(json.loads(req.data.decode("utf-8")))
            return _MockHTTPResponse({"id": "email_123"})

        with patch("lead_inbox.notifications.urlopen", side_effect=fake_success):
            res = notifier.send_new_lead_notification(
                lead, "https://lead-inbox.example.com/inbox"
            )

        self.assertTrue(res.ok)
        self.assertEqual(res.message_id, "email_123")
        self.assertEqual(len(sent_payloads), 2)
        email = sent_payloads[0]
        self.assertEqual(email["from"], "allwinedward4@gmail.com")
        self.assertEqual(email["to"], ["allwinedward4@gmail.com"])
        reply_email = sent_payloads[1]
        self.assertEqual(reply_email["to"], ["elena@apexindustrial.com"])
        self.assertIn("Our sales team will connect with you soon", reply_email["html"])
        self.assertIn("Apex Industrial", email["text"])
        self.assertIn("+1 415 555 0142", email["text"])
        self.assertIn("elena@apexindustrial.com", email["text"])
        self.assertIn("Manufacturing & Industrial", email["text"])
        self.assertIn("$250k - $1M", email["text"])
        self.assertIn("https://lead-inbox.example.com/inbox", email["text"])
        self.assertNotIn("<script>", email["html"])

        def fake_failure(req, timeout=10.0):
            raise HTTPError(
                url=req.full_url,
                code=422,
                msg="Unprocessable",
                hdrs=None,
                fp=BytesIO(b'{"message":"Domain not verified"}'),
            )

        with patch("lead_inbox.notifications.urlopen", side_effect=fake_failure):
            fail_res = notifier.send_new_lead_notification(
                lead, "https://lead-inbox.example.com/inbox"
            )

        self.assertFalse(fail_res.ok)
        self.assertIn("Domain not verified", fail_res.error)

    def test_email_failure_keeps_saved_lead_and_allows_inbox_retry(self) -> None:
        stub = _StubNotifier(
            [
                NotificationResult(ok=False, error="Resend domain not verified"),
                NotificationResult(
                    ok=True,
                    message_id="email_retry_ok",
                    sent_at="2026-12-04T10:05:00+00:00",
                ),
            ]
        )
        self.app.extensions["email_notifier"] = stub

        apply_csrf = self._extract_csrf_token(
            self.client.get("/apply").get_data(as_text=True)
        )
        submit_res = self.client.post(
            "/api/leads",
            headers={"X-CSRF-Token": apply_csrf},
            json=self._sample_lead("First Lead"),
        )
        self.assertEqual(submit_res.status_code, 201)
        lead_id = submit_res.get_json()["lead"]["id"]
        self.assertEqual(len(stub.calls), 1)
        self.assertEqual(stub.calls[0][1], "https://lead-inbox.example.com/inbox")

        # Unauthenticated /api/inbox/leads must be rejected
        self.assertEqual(self.client.get("/api/inbox/leads").status_code, 401)

        # Unlock inbox and verify saved lead is present with failed notification alert
        inbox_csrf = self._unlock_session()
        inbox_res = self.client.get("/inbox")
        inbox_html = inbox_res.get_data(as_text=True)
        self.assertIn("First Lead", inbox_html)
        self.assertIn("Email failed", inbox_html)
        self.assertIn("Resend domain not verified", inbox_html)
        self.assertIn("Retry email", inbox_html)

        # Submit a second lead while unlocked; /api/inbox/leads returns newest first
        submit_res_2 = self.client.post(
            "/api/leads",
            headers={"X-CSRF-Token": inbox_csrf},
            json=self._sample_lead("Second Lead"),
        )
        self.assertEqual(submit_res_2.status_code, 201)

        live_res = self.client.get("/api/inbox/leads")
        self.assertEqual(live_res.status_code, 200)
        leads = live_res.get_json()["leads"]
        self.assertEqual([item["name"] for item in leads], ["Second Lead", "First Lead"])
        self.assertEqual(leads[0]["status"], "New")
        self.assertEqual(leads[0]["notification_status"], "sent")
        self.assertEqual(leads[1]["notification_status"], "failed")

        # Retry email for First Lead using a fresh positive notifier response
        stub._results = [
            NotificationResult(
                ok=True,
                message_id="email_recovered",
                sent_at="2026-12-04T10:10:00+00:00",
            )
        ]
        retry_res = self.client.post(
            f"/api/inbox/leads/{lead_id}/retry-notification",
            headers={"X-CSRF-Token": inbox_csrf},
            json={},
        )
        self.assertEqual(retry_res.status_code, 200)
        retried_lead = retry_res.get_json()["lead"]
        self.assertEqual(retried_lead["notification_status"], "sent")
        self.assertIsNone(retried_lead["notification_error"])

    def test_migration_env_example_and_vercel_entrypoint(self) -> None:
        migration_sql = (
            self.PROJECT_ROOT
            / "supabase"
            / "migrations"
            / "20261204000000_create_leads_table.sql"
        ).read_text(encoding="utf-8")
        self.assertIn("create table if not exists public.leads", migration_sql)
        self.assertIn("status text not null default 'New'", migration_sql)
        self.assertIn("ai_category text null", migration_sql)
        self.assertIn("ai_explanation text null", migration_sql)
        self.assertIn("enable row level security", migration_sql)
        self.assertIn("for insert", migration_sql)
        self.assertIn("to anon", migration_sql)

        env_example = (self.PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        for var_name in (
            "SUPABASE_URL=",
            "SUPABASE_PUBLISHABLE_KEY=",
            "SUPABASE_SECRET_KEY=",
            "INBOX_PIN=",
            "SECRET_KEY=",
            "RESEND_API_KEY=",
            "EMAIL_FROM=",
            "EMAIL_TO=",
        ):
            self.assertIn(var_name, env_example)
            line = next(l for l in env_example.splitlines() if l.startswith(var_name))
            self.assertEqual(line, var_name)

        from api.index import app as vercel_app  # noqa: E402

        self.assertIsNotNone(vercel_app)


if __name__ == "__main__":
    unittest.main()
