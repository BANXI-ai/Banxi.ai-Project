"""Minimal session access gate for a membership MVP."""

import hmac
import math
import os
import time
from collections.abc import Mapping, MutableMapping, Sequence
from datetime import datetime, timezone

AUTH_SESSION_KEY = "banxi_membership_authenticated"
ACCESS_FAILURES_KEY = "banxi_access_failures"
ACCESS_LOCKED_UNTIL_KEY = "banxi_access_locked_until"
GEMINI_LAST_REQUEST_KEY = "banxi_gemini_last_request_at"
MAX_ACCESS_ATTEMPTS = 5
ACCESS_LOCK_SECONDS = 30
SESSION_DATA_KEYS = (
    "datos_banxi",
    "datos_banxi_fingerprint",
    "datos_banxi_signature",
    "banxi_upload",
    "banxi_privacy_mask",
    "banxi_gemini_consent",
    "banxi_movements_editor",
    "banxi_ledger_upload",
    "banxi_tax_configs",
    "banxi_profile_avatar",
    "banxi_profile_avatar_mime_type",
    "banxi_profile_avatar_upload",
    "banxi_profile_avatar_edit_upload",
    "banxi_user_name",
    "banxi_profile_owner_id",
    "banxi_profile_save_notice",
    "banxi_license_email",
    "banxi_profile_name_edit",
    "banxi_large_file_signature",
    "banxi_large_file_batch_accepted",
    "banxi_active_tax_profile",
    "banxi_active_puc_company",
    "banxi_classification_cache",
    "banxi_membership_code",
    "banxi_access_error",
    "banxi_membership_access_type",
    "banxi_license_id",
    "banxi_license_plan_id",
    "banxi_license_expires_at",
    "banxi_license_access_state",
    "banxi_last_payment_request_id",
    "banxi_magic_link_error",
    "banxi_admin_authenticated",
    ACCESS_FAILURES_KEY,
    ACCESS_LOCKED_UNTIL_KEY,
    GEMINI_LAST_REQUEST_KEY,
)


def parse_access_codes(value: object) -> tuple[str, ...]:
    """Normalize a comma, semicolon, or newline separated access-code value."""
    if isinstance(value, str):
        candidates = value.replace(";", ",").replace("\n", ",").split(",")
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        candidates = value
    else:
        candidates = ()
    return tuple(dict.fromkeys(str(candidate).strip() for candidate in candidates if str(candidate).strip()))


def configured_access_codes(secrets: Mapping | None = None) -> tuple[str, ...]:
    """Read membership codes from BANXI_ACCESS_CODES or Streamlit Secrets."""
    environment_codes = parse_access_codes(os.getenv("BANXI_ACCESS_CODES", ""))
    if environment_codes:
        return environment_codes
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}
    try:
        value = secrets.get("BANXI_ACCESS_CODES", "") if secrets else ""
    except Exception:
        value = ""
    return parse_access_codes(value)


def _parse_expiry(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def is_authenticated(
    session: MutableMapping,
    *,
    license_lookup=None,
    now: datetime | None = None,
) -> bool:
    """Validate active license status and expiry on every app rerun.

    Existing BANXI_ACCESS_CODES sessions keep their legacy no-expiry behavior.
    """
    if session.get(AUTH_SESSION_KEY) is not True:
        return False
    if session.get("banxi_membership_access_type") != "license":
        return True
    license_id = session.get("banxi_license_id")
    current_license = license_lookup(str(license_id)) if license_lookup and license_id else None
    expiry = _parse_expiry((current_license or {}).get("expires_at"))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if not current_license or current_license.get("status") != "active" or expiry is None or current > expiry:
        session["banxi_license_access_state"] = "expired"
        session[AUTH_SESSION_KEY] = False
        return False
    session["banxi_license_plan_id"] = current_license.get("plan_id")
    session["banxi_license_expires_at"] = current_license.get("expires_at")
    session["banxi_license_access_state"] = "active"
    session["banxi_license_email"] = current_license.get("email", current_license.get("customer_email", ""))
    if current_license.get("user_name") and not session.get("banxi_user_name"):
        session["banxi_user_name"] = current_license["user_name"]
    return True


def access_lock_remaining(session: Mapping, *, now: float | None = None) -> int:
    """Return whole seconds remaining in the temporary failed-attempt lock."""
    current_time = time.monotonic() if now is None else now
    locked_until = float(session.get(ACCESS_LOCKED_UNTIL_KEY, 0.0) or 0.0)
    return max(0, math.ceil(locked_until - current_time))


def session_cooldown_remaining(
    session: Mapping,
    *,
    key: str,
    seconds: int,
    now: float | None = None,
) -> int:
    """Return remaining seconds before a session may repeat a guarded action."""
    current_time = time.monotonic() if now is None else now
    last_request = float(session.get(key, 0.0) or 0.0)
    return max(0, math.ceil(last_request + max(0, seconds) - current_time))


def mark_session_request(session: MutableMapping, *, key: str, now: float | None = None) -> None:
    session[key] = time.monotonic() if now is None else now


def authenticate_session(
    session: MutableMapping,
    candidate: str,
    valid_codes: Sequence[str],
    *,
    now: float | None = None,
    max_attempts: int = MAX_ACCESS_ATTEMPTS,
    lock_seconds: int = ACCESS_LOCK_SECONDS,
    license_lookup=None,
    license_now: datetime | None = None,
) -> bool:
    """Set authenticated state only after a constant-time code comparison."""
    current_time = time.monotonic() if now is None else now
    if access_lock_remaining(session, now=current_time):
        return False
    session.pop(ACCESS_LOCKED_UNTIL_KEY, None)
    if session.get(ACCESS_FAILURES_KEY, 0) >= max_attempts:
        session[ACCESS_FAILURES_KEY] = 0

    submitted = str(candidate or "").strip().encode("utf-8")
    matched = False
    for code in valid_codes:
        matched = hmac.compare_digest(submitted, str(code).encode("utf-8")) or matched
    if matched and submitted:
        session[AUTH_SESSION_KEY] = True
        session["banxi_membership_access_type"] = "static_code"
        session.pop("banxi_license_id", None)
        session.pop("banxi_license_plan_id", None)
        session.pop("banxi_license_expires_at", None)
        session.pop("banxi_license_access_state", None)
        session.pop(ACCESS_FAILURES_KEY, None)
        return True
    license_record = license_lookup(candidate) if license_lookup else None
    expiry = _parse_expiry((license_record or {}).get("expires_at"))
    current = license_now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if license_record and license_record.get("status") == "active" and expiry and current <= expiry:
        session[AUTH_SESSION_KEY] = True
        session["banxi_membership_access_type"] = "license"
        session["banxi_license_id"] = license_record.get("id")
        session["banxi_license_plan_id"] = license_record.get("plan_id")
        session["banxi_license_expires_at"] = license_record.get("expires_at")
        session["banxi_license_access_state"] = "active"
        session["banxi_license_email"] = license_record.get("email", license_record.get("customer_email", ""))
        if license_record.get("user_name"):
            session["banxi_user_name"] = license_record["user_name"]
        session.pop(ACCESS_FAILURES_KEY, None)
        return True
    failures = int(session.get(ACCESS_FAILURES_KEY, 0)) + 1
    if failures >= max_attempts:
        session[ACCESS_FAILURES_KEY] = 0
        session[ACCESS_LOCKED_UNTIL_KEY] = current_time + max(1, int(lock_seconds))
    else:
        session[ACCESS_FAILURES_KEY] = failures
    return False


def close_session(session: MutableMapping) -> None:
    """Log out and clear transaction data held by this browser session."""
    session.pop(AUTH_SESSION_KEY, None)
    for key in SESSION_DATA_KEYS:
        session.pop(key, None)
