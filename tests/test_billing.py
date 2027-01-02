from datetime import datetime, timedelta, timezone

import pytest

from banxi.access import authenticate_session, is_authenticated
from banxi.billing import (
    MemoryBillingStore,
    SupabaseBillingStore,
    get_billing_store,
    get_nequi_payment_details,
    submit_payment_request,
    approve_payment_request,
)
from banxi.mailer import send_license_email
from banxi.plans import get_plan


def test_nequi_configuration_uses_env_then_secrets_then_neutral_defaults():
    details = get_nequi_payment_details(
        env={"BANXI_NEQUI_NUMBER": "3000001111"},
        secrets={"BANXI_NEQUI_NUMBER": "3000002222", "BANXI_NEQUI_HOLDER_NAME": "Cuenta BANXI"},
    )
    assert details == {"number": "3000001111", "holder_name": "Cuenta BANXI"}

    defaults = get_nequi_payment_details(env={}, secrets={})
    assert defaults["number"] == "Número Nequi pendiente de configuración"
    assert defaults["holder_name"] == "Titular BANXI por confirmar"
    assert not any(char.isdigit() for char in defaults["number"])


def test_store_uses_memory_fallback_when_supabase_is_not_configured():
    assert isinstance(get_billing_store(env={}, secrets={}), MemoryBillingStore)


def test_store_selects_supabase_only_when_server_credentials_are_configured():
    store = get_billing_store(
        env={
            "BANXI_SUPABASE_URL": "https://example.supabase.co",
            "BANXI_SUPABASE_SERVICE_ROLE_KEY": "server-test-key",
        },
        secrets={},
    )
    assert isinstance(store, SupabaseBillingStore)


@pytest.mark.parametrize(("plan_id", "days"), [("contador_semanal", 7), ("contador_mensual", 30), ("pyme_mensual", 30)])
def test_payment_request_approval_creates_license_with_plan_expiration(plan_id, days):
    store = MemoryBillingStore()
    request = submit_payment_request("cliente@example.com", plan_id, "NEQ-12345", store)
    now = datetime(2026, 4, 1, 12, tzinfo=timezone.utc)

    assert request["status"] == "pending_manual_review"
    approved = approve_payment_request(request["id"], store, now=now, code_factory=lambda: "BANXI-TEST-CODE-123456")
    license_record = approved["license"]

    assert approved["payment_request"]["status"] == "approved"
    assert license_record["status"] == "active"
    assert license_record["plan_id"] == plan_id
    assert datetime.fromisoformat(license_record["expires_at"]) == now + timedelta(days=days)
    assert store.get_license_by_code(license_record["code"])["id"] == license_record["id"]


def test_demo_pilot_request_is_still_pending_and_gets_a_seven_day_license_only_after_approval():
    store = MemoryBillingStore()
    request = submit_payment_request("piloto@example.com", "demo_piloto", "", store)
    assert request["status"] == "pending_manual_review"
    assert not store.licenses

    now = datetime(2026, 4, 1, tzinfo=timezone.utc)
    result = approve_payment_request(request["id"], store, now=now, code_factory=lambda: "BANXI-PILOT-CODE-123456")
    assert datetime.fromisoformat(result["license"]["expires_at"]) == now + timedelta(days=7)


def test_license_authentication_blocks_expired_or_non_active_license_in_real_time():
    store = MemoryBillingStore()
    request = submit_payment_request("cliente@example.com", "contador_semanal", "ref-1", store)
    now = datetime(2026, 4, 1, tzinfo=timezone.utc)
    approved = approve_payment_request(request["id"], store, now=now, code_factory=lambda: "BANXI-TEST-CODE-123456")
    record = approved["license"]
    session = {}

    assert authenticate_session(session, record["code"], (), license_lookup=store.find_license, license_now=now)
    assert is_authenticated(session, license_lookup=store.find_license, now=now + timedelta(days=6))
    assert not is_authenticated(session, license_lookup=store.find_license, now=now + timedelta(days=8))
    assert session["banxi_license_access_state"] == "expired"

    request2 = submit_payment_request("cliente@example.com", "contador_mensual", "ref-2", store)
    approved2 = approve_payment_request(request2["id"], store, now=now, code_factory=lambda: "BANXI-TEST-CODE-654321")
    session2 = {}
    assert authenticate_session(session2, approved2["license"]["code"], (), license_lookup=store.find_license, license_now=now)
    store.licenses[approved2["license"]["id"]]["status"] = "revoked"
    assert not is_authenticated(session2, license_lookup=store.find_license, now=now)
    assert session2["banxi_license_access_state"] == "expired"


def test_existing_banxi_access_codes_keep_legacy_compatibility():
    session = {}
    assert authenticate_session(session, "legacy-code", ("legacy-code",))
    assert is_authenticated(session)
    assert session["banxi_membership_access_type"] == "static_code"


def test_mailer_dry_run_does_not_return_or_log_the_license_code():
    result = send_license_email(
        "cliente@example.com",
        "BANXI-VERY-SECRET-CODE",
        "2026-05-01T00:00:00+00:00",
        env={},
        secrets={},
    )

    assert result["mode"] == "dry_run"
    assert result["sent"] is False
    assert result["recipient"] == "c***@example.com"
    assert "BANXI-VERY-SECRET-CODE" not in str(result)


def test_plan_catalog_has_documented_limits_and_manual_tax_access():
    demo = get_plan("demo_piloto")
    contador = get_plan("contador_mensual")
    pyme = get_plan("pyme_mensual")

    assert demo["max_rows"] == 100 and not demo["puc"] and not demo["large_file_batches"]
    assert contador["days"] == 30 and contador["puc"] and contador["tax_review"]
    assert pyme["max_rows"] > contador["max_rows"]
