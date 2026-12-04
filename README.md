# Lead Inbox

Internal sales lead capture and inbox application built with **Python + Flask**, **Supabase (PostgreSQL + RLS)**, **Resend / SMTP** email alerts, **Google Gemini** lead scoring, and **Vercel** deployment configuration.

## Routes

- `GET /apply`, `POST /apply`, `POST /api/leads`: Public, mobile-friendly lead submission form (no login or PIN required). Saves the lead directly to **Supabase PostgreSQL**, runs server-side Gemini AI scoring (`Hot`, `Warm`, `Cold`), and sends email notifications.
- `GET /`, `POST /unlock`, `POST /api/auth/unlock`: Team PIN unlock page verified server-side against `INBOX_PIN` with HTTP-only signed session cookies.
- `GET /inbox`, `GET /api/inbox/leads`, `PATCH /api/inbox/leads/<id>/status`, `DELETE /api/inbox/leads/<id>`, `POST /api/inbox/leads/<id>/retry-notification`, `POST /api/inbox/leads/<id>/score`: PIN-protected live inbox and protected server-side actions backed by Supabase PostgreSQL.
- `POST /logout`, `POST /api/auth/logout`: Clears the HTTP-only session cookie.

## Database Persistence (Supabase PostgreSQL)

All lead creation, listing, follow-up status updates, AI score persistence, notification state updates, and deletions use **Supabase PostgreSQL** via `SUPABASE_URL` and `SUPABASE_SECRET_KEY` on the server. Local SQLite files (`LEAD_INBOX_DB_PATH`) are **never** used by the application runtime or on Vercel serverless deployments. If `SUPABASE_URL` or `SUPABASE_SECRET_KEY` is missing or unreachable, the server returns HTTP `503` with a clear error rather than falling back to local files.

Run the SQL migrations in `supabase/migrations/` in order via `supabase db push` or the Supabase SQL Editor:
1. `20261204000000_create_leads_table.sql`
2. `20261204010000_add_ai_scoring_columns.sql`
3. `20261204020000_update_lead_followup_statuses.sql`
4. `20261204030000_add_follow_up_status_column.sql`
5. `20261204040000_ensure_leads_constraints_and_indexes.sql`

## Project Structure

```text
lead-inbox/
├── api/index.py                                         # Vercel Python entrypoint
├── app.py                                               # Local Flask entrypoint
├── vercel.json                                          # Vercel routing config
├── requirements.txt
├── .env.example                                         # Environment variable names (no values)
├── supabase/migrations/
│   └── 20261204000000_create_leads_table.sql            # leads table + RLS policies
├── lead_inbox/
│   ├── __init__.py                                      # App factory & security headers
│   ├── config.py                                        # Environment config & .env loader
│   ├── auth.py                                          # Server-side PIN verification, sessions, CSRF
│   ├── leads.py                                         # Validation & SupabaseLeadStorage client
│   ├── notifications.py                                 # ResendEmailNotifier server-side client
│   ├── scoring.py                                       # Phase 2 OpenAILeadScorer & schema validation
│   ├── routes.py                                        # Public form, auth, and live inbox routes
│   ├── templates/
│   └── static/
└── tests/
    ├── test_auth_and_routes.py
    ├── test_public_lead_form.py
    ├── test_phase1_supabase_resend_inbox.py
    └── test_phase2_ai_scoring.py
```

## Environment Variables

Copy `.env.example` to `.env` locally (never commit `.env`), and configure the exact same variables in **Vercel -> Project Settings -> Environment Variables**:

| Variable | Scope | Description |
| --- | --- | --- |
| `SUPABASE_URL` | Server | Supabase project URL (`https://<project-ref>.supabase.co`). |
| `SUPABASE_PUBLISHABLE_KEY` | Public (optional) | Supabase publishable key if needed for future browser features. |
| `SUPABASE_SECRET_KEY` | **Server-only** | Supabase secret (`service_role`) key. Never expose to browsers. |
| `INBOX_PIN` | **Server-only** | Team PIN verified server-side before granting `/inbox` access. |
| `SECRET_KEY` | **Server-only** | Long random secret used to sign HTTP-only session cookies (`python -c "import secrets; print(secrets.token_hex(32))"`). Required in production/Vercel. |
| `RESEND_API_KEY` | **Server-only** | Resend API key for sending server-side lead notifications. |
| `MAIL_USERNAME` | **Server-only** (optional) | SMTP username (e.g. Gmail address) when using SMTP instead of Resend. |
| `MAIL_APP_PASSWORD` | **Server-only** (optional) | SMTP app password when using SMTP instead of Resend. |
| `MAIL_SMTP_HOST` | Server (optional) | SMTP host (defaults to `smtp.gmail.com`). |
| `MAIL_SMTP_PORT` | Server (optional) | SMTP port (defaults to `587`). |
| `GEMINI_API_KEY` | **Server-only** | Google Gemini API key for server-side lead scoring (`Hot` / `Warm` / `Cold`). |
| `GEMINI_MODEL` | Server (optional) | Gemini Flash model ID used for scoring (defaults to `gemini-3.5-flash-lite`). |
| `EMAIL_FROM` | Server | Sender address at a verified Resend domain or SMTP account. |
| `EMAIL_TO` | Server | Single recipient email for lead notifications (e.g. `alvylatvia@gmail.com`). |
| `APP_BASE_URL` | Server (optional) | Canonical deployed URL (e.g. `https://your-app.vercel.app`) for inbox links inside emails. |
| `APP_ENV` | Server | Set to `production` on Vercel. |
| `SESSION_COOKIE_SECURE` | Server | Set to `true` on Vercel / HTTPS (`false` for `http://127.0.0.1`). |

## Running Locally

1. Create `.env` from `.env.example` and fill in your Supabase, Resend, `INBOX_PIN`, and `SECRET_KEY` values.
2. Run:
   ```powershell
   python app.py
   ```
3. Open `http://127.0.0.1:5000/apply` (public form) or `http://127.0.0.1:5000/` (team inbox login).

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
