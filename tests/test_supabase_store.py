from banxi.billing import MemoryBillingStore
import pytest

from banxi.supabase_store import SupabaseStore, get_store


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.content = b"[]" if payload is not None else b""

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeRequester:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = self.responses.pop(0)
        return response if isinstance(response, FakeResponse) else FakeResponse(response)


def test_store_reads_standard_supabase_names_from_env_or_secrets_and_falls_back():
    fallback = get_store(env={}, secrets={})
    assert isinstance(fallback, MemoryBillingStore)

    from_env = get_store(
        env={"SUPABASE_URL": "https://env.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "env-key"},
        secrets={},
    )
    from_secrets = get_store(
        env={},
        secrets={"SUPABASE_URL": "https://secret.supabase.co", "SUPABASE_SERVICE_ROLE_KEY": "secret-key"},
    )
    assert isinstance(from_env, SupabaseStore)
    assert from_env.base_url == "https://env.supabase.co/rest/v1"
    assert isinstance(from_secrets, SupabaseStore)


def test_store_strips_whitespace_and_trailing_slashes_from_supabase_url():
    store = SupabaseStore("  https://example.supabase.co///  ", "service-key", requester=FakeRequester([]))
    assert store.base_url == "https://example.supabase.co/rest/v1"


def test_payment_request_insert_maps_billing_fields_and_uses_service_headers():
    requester = FakeRequester([[
        {
            "id": "request-1",
            "plan_id": "contador_mensual",
            "email": "ana@example.com",
            "payment_reference": "NEQ-01",
            "amount_cop": 39900,
            "status": "pending_manual_review",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]])
    store = SupabaseStore("https://example.supabase.co", "service-secret", requester=requester)
    created = store.create_payment_request({
        "id": "request-1",
        "plan_id": "contador_mensual",
        "customer_email": "ana@example.com",
        "payment_reference": "NEQ-01",
        "amount_cop": 39900,
        "status": "pending_manual_review",
        "created_at": "2026-01-01T00:00:00+00:00",
    })

    method, url, options = requester.calls[0]
    assert method == "POST" and url.endswith("/payment_requests")
    assert options["json"]["email"] == "ana@example.com"
    assert options["headers"]["Authorization"] == "Bearer service-secret"
    assert created["customer_email"] == "ana@example.com"


def test_pending_requests_rejection_and_license_lookup_are_mapped():
    requester = FakeRequester([
        [{"id": "request-1", "email": "ana@example.com", "status": "pending_manual_review", "payment_reference": "NEQ-01"}],
        [{"id": "request-1", "email": "ana@example.com", "status": "rejected", "payment_reference": "NEQ-01"}],
        [{"id": "license-1", "code": "BANXI-TEST-CODE-123456", "email": "ana@example.com", "active": True, "plan_id": "contador_mensual", "expires_at": "2026-02-01T00:00:00+00:00"}],
    ])
    store = SupabaseStore("https://example.supabase.co", "service-secret", requester=requester)

    pending = store.list_pending_payment_requests()
    rejected = store.reject_payment_request("request-1", reviewer="test admin", now="2026-01-02T00:00:00+00:00")
    license_record = store.find_license("BANXI-TEST-CODE-123456")

    assert pending[0]["customer_email"] == "ana@example.com"
    assert pending[0]["payment_reference"] == "NEQ-01"
    assert rejected["status"] == "rejected"
    assert requester.calls[1][2]["json"]["reviewed_by"] == "test admin"
    assert requester.calls[1][2]["json"]["reviewed_at"] == "2026-01-02T00:00:00+00:00"
    assert requester.calls[1][2]["params"]["status"] == "eq.pending_manual_review"
    assert license_record["status"] == "active"
    assert requester.calls[2][2]["params"]["code"] == "eq.BANXI-TEST-CODE-123456"


def test_license_insert_maps_active_flag_for_requested_schema():
    requester = FakeRequester([[
        {
            "id": "license-1",
            "payment_request_id": "request-1",
            "code": "BANXI-TEST-CODE-123456",
            "email": "ana@example.com",
            "plan_id": "contador_mensual",
            "active": True,
            "expires_at": "2026-02-01T00:00:00+00:00",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]])
    store = SupabaseStore("https://example.supabase.co", "service-secret", requester=requester)
    result = store.insert_license({
        "id": "license-1",
        "payment_request_id": "request-1",
        "code": "BANXI-TEST-CODE-123456",
        "customer_email": "ana@example.com",
        "plan_id": "contador_mensual",
        "status": "active",
        "expires_at": "2026-02-01T00:00:00+00:00",
        "created_at": "2026-01-01T00:00:00+00:00",
    })

    assert requester.calls[0][2]["json"]["active"] is True
    assert result["status"] == "active"
    assert result["customer_email"] == "ana@example.com"


def test_http_errors_log_postgrest_status_and_body_without_service_key(caplog):
    class ErrorResponse(FakeResponse):
        status_code = 400
        text = '{"code":"23502","message":"null value violates constraint; service-key"}'

        def raise_for_status(self):
            raise RuntimeError("HTTP error")

    store = SupabaseStore("https://example.supabase.co", "service-key", requester=FakeRequester([ErrorResponse(None)]))

    with pytest.raises(RuntimeError, match="HTTP 400") as error:
        store.list_pending_payment_requests()

    assert "23502" in str(error.value)
    assert "service-key" not in str(error.value)
    assert "HTTP 400" in caplog.text
    assert "23502" in caplog.text
    assert "service-key" not in caplog.text


def test_user_profile_lookup_and_upsert_use_license_id_conflict_key():
    requester = FakeRequester([
        [{"license_id": "license-1", "display_name": "Ana", "avatar_data": "encoded"}],
        [{"license_id": "license-1", "display_name": "Ana Pérez"}],
    ])
    store = SupabaseStore("https://example.supabase.co", "service-secret", requester=requester)

    profile = store.get_user_profile("license-1")
    updated = store.upsert_user_profile({"license_id": "license-1", "display_name": "Ana Pérez"})

    assert profile["display_name"] == "Ana"
    method, url, options = requester.calls[1]
    assert method == "POST" and url.endswith("/user_profiles")
    assert options["params"] == {"on_conflict": "license_id"}
    assert options["headers"]["Prefer"] == "resolution=merge-duplicates,return=representation"
    assert updated["display_name"] == "Ana Pérez"
