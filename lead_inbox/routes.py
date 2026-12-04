"""HTTP routes for Lead Inbox authentication and protected inbox view."""

from __future__ import annotations

from datetime import datetime, timezone

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from .auth import (
    clear_authentication,
    get_client_key,
    get_csrf_token,
    get_expected_pin,
    is_authenticated,
    mark_authenticated,
    require_inbox_api_session,
    require_inbox_session,
    validate_csrf_token,
    verify_pin,
)
from .leads import (
    FOLLOWUP_STATUS_OPTIONS,
    INDUSTRY_OPTIONS,
    MONTHLY_REVENUE_OPTIONS,
    LeadRecord,
    LeadStorageError,
    LeadStorageNotConfiguredError,
    empty_lead_values,
    validate_lead_payload,
)

main_bp = Blueprint("main", __name__)


def _rate_limiter():
    return current_app.extensions["pin_rate_limiter"]


def _verify_pin_attempt(raw_pin: object) -> tuple[bool, int, str, str]:
    """
    Validate and verify a submitted PIN.

    Returns (ok, status_code, error_code, message).
    """
    expected_pin = get_expected_pin()
    if not expected_pin:
        return (
            False,
            503,
            "pin_not_configured",
            "Inbox access is not configured yet. Set INBOX_PIN on the server to enable sign-in.",
        )

    client_key = get_client_key()
    max_attempts = current_app.config["PIN_MAX_ATTEMPTS"]
    window_seconds = current_app.config["PIN_WINDOW_SECONDS"]
    limiter = _rate_limiter()

    limited, retry_after = limiter.is_limited(client_key, max_attempts, window_seconds)
    if limited:
        return (
            False,
            429,
            "rate_limited",
            f"Too many incorrect attempts. Please wait {retry_after} seconds and try again.",
        )

    submitted_pin = raw_pin.strip() if isinstance(raw_pin, str) else ""
    if not submitted_pin:
        return (
            False,
            400,
            "pin_required",
            "Enter your team PIN to unlock the inbox.",
        )

    if len(submitted_pin) > current_app.config["MAX_PIN_LENGTH"]:
        limiter.record_failure(client_key, window_seconds)
        return (
            False,
            401,
            "invalid_pin",
            "Incorrect PIN. Check your code and try again.",
        )

    if not verify_pin(submitted_pin, expected_pin):
        limiter.record_failure(client_key, window_seconds)
        return (
            False,
            401,
            "invalid_pin",
            "Incorrect PIN. Check your code and try again.",
        )

    limiter.reset(client_key)
    mark_authenticated()
    return (True, 200, "unlocked", "PIN verified. Opening Lead Inbox…")


@main_bp.get("/")
def unlock_page():
    """Render the Lead Inbox PIN entry page, or redirect if already unlocked."""
    if is_authenticated():
        return redirect(url_for("main.inbox_page"))

    notice = None
    if request.args.get("locked") == "1":
        notice = "Inbox locked. Enter your team PIN to sign back in."

    pin_configured = bool(get_expected_pin())
    return render_template(
        "unlock.html",
        csrf_token=get_csrf_token(),
        notice=notice,
        pin_configured=pin_configured,
    )


@main_bp.post("/unlock")
def unlock_form():
    """Progressive-enhancement HTML form handler for unlocking without client JS."""
    if is_authenticated():
        return redirect(url_for("main.inbox_page"))

    csrf_token = request.form.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            render_template(
                "unlock.html",
                csrf_token=get_csrf_token(),
                error="Your session expired. Please submit your PIN again.",
                pin_configured=bool(get_expected_pin()),
            ),
            400,
        )

    ok, status_code, _, message = _verify_pin_attempt(request.form.get("pin"))
    if not ok:
        return (
            render_template(
                "unlock.html",
                csrf_token=get_csrf_token(),
                error=message,
                pin_configured=bool(get_expected_pin()),
            ),
            status_code,
        )

    return redirect(url_for("main.inbox_page"))


@main_bp.post("/api/auth/unlock")
def api_unlock():
    """JSON endpoint for server-side PIN verification and HTTP-only session creation."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}

    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    ok, status_code, code, message = _verify_pin_attempt(payload.get("pin"))
    if not ok:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": code,
                    "message": message,
                }
            ),
            status_code,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": code,
                "message": message,
                "redirectTo": url_for("main.inbox_page"),
            }
        ),
        200,
    )


@main_bp.get("/inbox")
@require_inbox_session
def inbox_page():
    """Protected live inbox route for authenticated team members."""
    storage = current_app.extensions["lead_storage"]
    notifier = current_app.extensions["email_notifier"]

    leads: list[LeadRecord] = []
    storage_error: str | None = None
    try:
        leads = storage.list_leads(limit=100)
    except LeadStorageNotConfiguredError:
        storage_error = (
            "Supabase storage is not configured yet. Set SUPABASE_URL and "
            "SUPABASE_SECRET_KEY in your environment variables."
        )
    except LeadStorageError:
        current_app.logger.exception("Failed to load leads for inbox")
        storage_error = "Unable to load leads from storage right now. Try refreshing."

    return render_template(
        "inbox.html",
        csrf_token=get_csrf_token(),
        leads=leads,
        followup_statuses=FOLLOWUP_STATUS_OPTIONS,
        storage_error=storage_error,
        email_configured=notifier.is_configured(),
        api_leads_url=url_for("main.api_inbox_leads"),
    )


@main_bp.get("/api/inbox/leads")
@require_inbox_api_session
def api_inbox_leads():
    """Protected JSON endpoint returning leads newest-first for live inbox refresh."""
    storage = current_app.extensions["lead_storage"]
    try:
        leads = storage.list_leads(limit=100)
    except LeadStorageNotConfiguredError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_not_configured",
                    "message": str(exc),
                }
            ),
            503,
        )
    except LeadStorageError:
        current_app.logger.exception("Failed to refresh leads for inbox")
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Unable to refresh leads from storage right now.",
                }
            ),
            503,
        )

    return (
        jsonify(
            {
                "ok": True,
                "leads": [lead.to_dict() for lead in leads],
                "fetchedAt": datetime.now(timezone.utc).isoformat(),
            }
        ),
        200,
    )


@main_bp.post("/api/inbox/leads/<lead_id>/retry-notification")
@require_inbox_api_session
def api_retry_lead_notification(lead_id: str):
    """Retry sending the Resend email alert for a previously saved lead."""
    payload = request.get_json(silent=True) or {}
    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    storage = current_app.extensions["lead_storage"]
    notifier = current_app.extensions["email_notifier"]

    try:
        lead = storage.get_lead(lead_id)
    except LeadStorageError:
        current_app.logger.exception("Failed to fetch lead %s for notification retry", lead_id)
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Unable to load that lead record right now.",
                }
            ),
            503,
        )

    if lead is None:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "not_found",
                    "message": "Lead record not found.",
                }
            ),
            404,
        )

    # Idempotent: return existing persisted score without re-calling OpenAI.
    if (
        lead.ai_status == "scored"
        and lead.ai_category
        and lead.ai_explanation
        and not payload.get("force")
    ):
        return (
            jsonify(
                {
                    "ok": True,
                    "code": "lead_already_scored",
                    "score": {
                        "status": "scored",
                        "category": lead.ai_category,
                        "explanation": lead.ai_explanation,
                        "scoredAt": lead.ai_scored_at,
                        "persisted": True,
                    },
                    "lead": lead.to_dict(),
                    "persisted": True,
                    "idempotent": True,
                }
            ),
            200,
        )

    result = notifier.send_new_lead_notification(lead, _inbox_absolute_url())
    updated = _record_notification_outcome(storage, lead, result)
    if not result.ok:
        current_app.logger.error(
            "Retry email notification failed for lead %s: %s",
            lead.id,
            result.error,
        )
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "notification_failed",
                    "message": result.error or "Email notification failed.",
                    "lead": updated.to_dict(),
                }
            ),
            502,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": "notification_sent",
                "message": "Email notification sent.",
                "lead": updated.to_dict(),
            }
        ),
        200,
    )


@main_bp.post("/api/inbox/leads/<lead_id>/score")
@require_inbox_api_session
def api_score_lead(lead_id: str):
    """Protected Phase 2 endpoint to evaluate a lead via OpenAI (not persisted until Phase 3)."""
    payload = request.get_json(silent=True) or {}
    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    storage = current_app.extensions["lead_storage"]
    try:
        lead = storage.get_lead(lead_id)
    except LeadStorageError:
        current_app.logger.exception("Failed to fetch lead %s for scoring", lead_id)
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Unable to load that lead record right now.",
                }
            ),
            503,
        )

    if lead is None:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "not_found",
                    "message": "Lead record not found.",
                }
            ),
            404,
        )

    # Idempotent: return existing persisted score without re-calling OpenAI.
    if (
        lead.ai_status == "scored"
        and lead.ai_category
        and lead.ai_explanation
        and not payload.get("force")
    ):
        return (
            jsonify(
                {
                    "ok": True,
                    "code": "lead_already_scored",
                    "score": {
                        "status": "scored",
                        "category": lead.ai_category,
                        "explanation": lead.ai_explanation,
                        "scoredAt": lead.ai_scored_at,
                        "persisted": True,
                    },
                    "lead": lead.to_dict(),
                    "persisted": True,
                    "idempotent": True,
                }
            ),
            200,
        )

    score_result, updated_lead, persist_error = _score_and_persist_lead(lead)
    if persist_error:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Score was evaluated but could not be saved right now. The lead record is intact.",
                    "score": score_result.to_dict(),
                    "lead": lead.to_dict(),
                    "persisted": False,
                }
            ),
            503,
        )

    if updated_lead is None:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "not_found",
                    "message": "Lead record no longer exists.",
                }
            ),
            404,
        )

    if score_result.status == "pending":
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "scoring_pending",
                    "message": score_result.error or "AI scoring is pending configuration.",
                    "score": score_result.to_dict(),
                    "lead": updated_lead.to_dict(),
                    "persisted": True,
                }
            ),
            202,
        )

    if score_result.status == "failed":
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "scoring_failed",
                    "message": score_result.error or "AI scoring failed.",
                    "score": score_result.to_dict(),
                    "lead": updated_lead.to_dict(),
                    "persisted": True,
                }
            ),
            502,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": "lead_scored",
                "score": score_result.to_dict(),
                "lead": updated_lead.to_dict(),
                "persisted": True,
                "idempotent": False,
            }
        ),
        200,
    )


@main_bp.route("/api/inbox/leads/<lead_id>/status", methods=["PATCH", "POST"])
@require_inbox_api_session
def api_update_followup_status(lead_id: str):
    """Protected endpoint for sales team to update a lead's follow-up status."""
    payload = request.get_json(silent=True) or {}
    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    new_status = payload.get("status")
    if not isinstance(new_status, str) or new_status not in FOLLOWUP_STATUS_OPTIONS:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_status",
                    "message": (
                        "Follow-up status must be one of: "
                        + ", ".join(FOLLOWUP_STATUS_OPTIONS)
                        + "."
                    ),
                }
            ),
            422,
        )

    storage = current_app.extensions["lead_storage"]
    try:
        updated = storage.update_followup_status(lead_id, new_status)
    except LeadStorageError:
        current_app.logger.exception(
            "Failed to update follow-up status for lead %s", lead_id
        )
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Unable to save follow-up status right now. Please try again.",
                }
            ),
            503,
        )

    if updated is None:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "not_found",
                    "message": "Lead record not found.",
                }
            ),
            404,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": "status_updated",
                "message": f"Follow-up status updated to {updated.status}.",
                "lead": updated.to_dict(),
            }
        ),
        200,
    )


@main_bp.delete("/api/inbox/leads/<lead_id>")
@require_inbox_api_session
def api_delete_lead(lead_id: str):
    """Protected endpoint to permanently delete a single lead by ID."""
    payload = request.get_json(silent=True) or {}
    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    clean_id = lead_id.strip()
    if not clean_id or len(clean_id) > 64:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_id",
                    "message": "Invalid lead ID.",
                }
            ),
            400,
        )

    storage = current_app.extensions["lead_storage"]
    try:
        deleted = storage.delete_lead(clean_id)
    except LeadStorageError:
        current_app.logger.error("Failed to delete lead record %s", clean_id)
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": "Unable to delete this lead right now. Please try again.",
                }
            ),
            503,
        )

    if not deleted:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "not_found",
                    "message": "Lead record not found.",
                }
            ),
            404,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": "lead_deleted",
                "id": clean_id,
                "message": "Lead permanently deleted.",
            }
        ),
        200,
    )


@main_bp.post("/logout")
def logout_form():
    """Lock the inbox by clearing the HTTP-only session cookie."""
    csrf_token = request.form.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        if is_authenticated():
            return redirect(url_for("main.inbox_page"))
        return redirect(url_for("main.unlock_page"))

    clear_authentication()
    return redirect(url_for("main.unlock_page", locked="1"))


@main_bp.post("/api/auth/logout")
def api_logout():
    """JSON endpoint to lock the inbox and clear the session cookie."""
    payload = request.get_json(silent=True) or {}
    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your session expired. Refresh the page and try again.",
                }
            ),
            403,
        )

    clear_authentication()
    return jsonify({"ok": True, "redirectTo": url_for("main.unlock_page", locked="1")}), 200


def _inbox_absolute_url() -> str:
    """Build the protected /inbox link included in sales alert emails."""
    base_url = str(current_app.config.get("APP_BASE_URL") or "").strip().rstrip("/")
    inbox_path = url_for("main.inbox_page")
    if base_url:
        return f"{base_url}{inbox_path}"
    return url_for("main.inbox_page", _external=True)


def _record_notification_outcome(storage, lead: LeadRecord, result) -> LeadRecord:
    """Persist Resend delivery status on the saved lead without ever losing the lead."""
    try:
        updated = storage.update_notification_state(
            lead.id,
            status="sent" if result.ok else "failed",
            error=None if result.ok else (result.error or "Email notification failed."),
            notified_at=result.sent_at if result.ok else None,
        )
        return updated or lead
    except LeadStorageError:
        current_app.logger.exception(
            "Unable to record notification state on lead %s", lead.id
        )
        return lead


def _score_and_persist_lead(lead: LeadRecord):
    """Evaluate lead via OpenAI and persist score onto the same lead record.

    Returns (score_result, updated_lead_or_none, persist_error_str_or_none).
    Never raises on AI or DB failure so the original lead is never lost.
    """
    storage = current_app.extensions["lead_storage"]
    scorer = current_app.extensions["lead_scorer"]

    score_result = scorer.score_lead(lead)
    if score_result.status == "failed":
        current_app.logger.warning(
            "Lead %s AI scoring failed (status=failed for retry): %s",
            lead.id,
            score_result.error,
        )
    elif score_result.status == "pending":
        current_app.logger.info(
            "Lead %s AI scoring deferred (status=pending): %s",
            lead.id,
            score_result.error,
        )

    try:
        updated = storage.update_ai_score_state(
            lead.id,
            status=score_result.status,
            category=score_result.category,
            explanation=score_result.explanation,
            error=score_result.error,
            scored_at=score_result.scored_at,
        )
        return score_result, updated, None
    except LeadStorageError as exc:
        current_app.logger.exception(
            "Unable to persist AI score on lead %s; original lead preserved",
            lead.id,
        )
        return score_result, lead, str(exc)


def _save_lead_and_notify(cleaned: dict[str, str]):
    """Save the lead first, run & persist Phase 3 AI scoring, then send Resend alert."""
    storage = current_app.extensions["lead_storage"]
    notifier = current_app.extensions["email_notifier"]

    saved = storage.save_lead(cleaned)
    score_result, scored_lead, _ = _score_and_persist_lead(saved)
    active_lead = scored_lead or saved
    result = notifier.send_new_lead_notification(active_lead, _inbox_absolute_url())
    updated = _record_notification_outcome(storage, active_lead, result)
    if not result.ok:
        current_app.logger.error(
            "Lead %s saved, but email notification failed: %s",
            saved.id,
            result.error,
        )
    return updated, result, score_result


def _render_apply_page(
    *,
    values: dict[str, str],
    errors: dict[str, str] | None = None,
    banner_kind: str | None = None,
    banner_message: str | None = None,
    submitted=None,
    status_code: int = 200,
):
    return (
        render_template(
            "apply.html",
            csrf_token=get_csrf_token(),
            industries=INDUSTRY_OPTIONS,
            revenue_ranges=MONTHLY_REVENUE_OPTIONS,
            values=values,
            errors=errors or {},
            banner_kind=banner_kind,
            banner_message=banner_message,
            submitted=submitted,
        ),
        status_code,
    )


@main_bp.get("/apply")
def apply_page():
    """Public lead submission form (no login or PIN required)."""
    return _render_apply_page(values=empty_lead_values())


@main_bp.post("/apply")
def apply_form():
    """Progressive-enhancement HTML form handler for public lead submissions."""
    submitted_values = {
        key: (request.form.get(key) or "").strip()
        for key in empty_lead_values()
    }

    if not validate_csrf_token(request.form.get("csrf_token")):
        return _render_apply_page(
            values=submitted_values,
            banner_kind="error",
            banner_message="Your form session expired. Please review your details and submit again.",
            status_code=400,
        )

    cleaned, field_errors = validate_lead_payload(request.form)
    if field_errors:
        return _render_apply_page(
            values=cleaned,
            errors=field_errors,
            banner_kind="error",
            banner_message="Please check the highlighted fields and try again.",
            status_code=422,
        )

    try:
        saved, _, _ = _save_lead_and_notify(cleaned)
    except LeadStorageError:
        current_app.logger.exception("Failed to persist lead submission")
        return _render_apply_page(
            values=cleaned,
            banner_kind="error",
            banner_message=(
                "We couldn't save your inquiry right now. Your details are still filled in—"
                "please try submitting again."
            ),
            status_code=503,
        )

    return _render_apply_page(
        values=empty_lead_values(),
        submitted=saved,
        status_code=201,
    )


@main_bp.post("/api/leads")
def api_create_lead():
    """Public JSON endpoint for validating and persisting an incoming lead."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}

    csrf_token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
    if not validate_csrf_token(csrf_token):
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_csrf",
                    "message": "Your form session expired. Please submit again.",
                    "csrfToken": get_csrf_token(),
                }
            ),
            403,
        )

    cleaned, field_errors = validate_lead_payload(payload)
    if field_errors:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "validation_error",
                    "message": "Please check the highlighted fields and try again.",
                    "errors": field_errors,
                }
            ),
            422,
        )

    try:
        saved, _, _ = _save_lead_and_notify(cleaned)
    except LeadStorageError:
        current_app.logger.exception("Failed to persist lead submission")
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "storage_unavailable",
                    "message": (
                        "We couldn't save your inquiry right now. Your details are still "
                        "filled in—please try submitting again."
                    ),
                }
            ),
            503,
        )

    return (
        jsonify(
            {
                "ok": True,
                "code": "lead_saved",
                "message": (
                    "Thank you—your inquiry has been received. Our sales team will review "
                    "your details and follow up within one business day."
                ),
                "lead": {
                    "id": saved.id,
                    "reference": saved.reference,
                    "createdAt": saved.created_at,
                },
            }
        ),
        201,
    )
