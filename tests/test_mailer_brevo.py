from banxi.mailer import BREVO_EMAIL_ENDPOINT, send_license_email


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class FakeRequester:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response


def test_brevo_delivery_uses_v3_payload_headers_and_sender_configuration():
    requester = FakeRequester(FakeResponse(201))
    result = send_license_email(
        "cliente@example.com",
        "BANXI-TEST-CODE-123456",
        "2026-05-01T00:00:00+00:00",
        env={},
        secrets={
            "BREVO_API_KEY": "test-brevo-api-key",
            "BANXI_EMAIL_FROM": "accesos@example.com",
            "BANXI_EMAIL_FROM_NAME": "BANXI Accesos",
        },
        requester=requester,
    )

    url, request = requester.calls[0]
    assert url == BREVO_EMAIL_ENDPOINT
    assert request["headers"] == {
        "api-key": "test-brevo-api-key",
        "content-type": "application/json",
        "accept": "application/json",
    }
    assert request["json"]["sender"] == {"name": "BANXI Accesos", "email": "accesos@example.com"}
    assert request["json"]["to"] == [{"email": "cliente@example.com"}]
    assert "BANXI-TEST-CODE-123456" in request["json"]["htmlContent"]
    assert "1 de mayo de 2026" in request["json"]["htmlContent"]
    assert "1 de mayo de 2026" in request["json"]["textContent"]
    default_magic_link = "https://banxiai-project-neaxxfzba3ezruzqufitkt.streamlit.app/?codigo=BANXI-TEST-CODE-123456"
    assert default_magic_link in request["json"]["htmlContent"]
    assert default_magic_link in request["json"]["textContent"]
    assert result["sent"] is True and result["mode"] == "brevo"


def test_brevo_magic_link_uses_configured_app_url_and_url_encodes_code():
    requester = FakeRequester(FakeResponse(201))
    send_license_email(
        "cliente@example.com",
        "BANXI CODE/123",
        "2027-01-09T00:00:00+00:00",
        env={
            "BREVO_API_KEY": "test-key",
            "BANXI_EMAIL_FROM": "accesos@example.com",
            "BANXI_EMAIL_FROM_NAME": "BANXI",
            "BANXI_APP_URL": "https://banxi.example/app/",
        },
        secrets={},
        requester=requester,
    )

    payload = requester.calls[0][1]["json"]
    assert "9 de enero de 2027" in payload["htmlContent"]
    assert "https://banxi.example/app/?codigo=BANXI+CODE%2F123" in payload["textContent"]
    assert "BANXI+CODE%2F123" in payload["htmlContent"]


def test_brevo_configuration_reads_environment_and_missing_values_dry_run():
    requester = FakeRequester(FakeResponse(200))
    result = send_license_email(
        "cliente@example.com",
        "BANXI-CODE-1234567890",
        "2026-05-01",
        env={
            "BREVO_API_KEY": "environment-key",
            "BANXI_EMAIL_FROM": "env@example.com",
            "BANXI_EMAIL_FROM_NAME": "BANXI env",
        },
        secrets={},
        requester=requester,
    )
    assert result["sent"] is True
    assert requester.calls[0][1]["json"]["sender"]["email"] == "env@example.com"

    no_config = send_license_email("cliente@example.com", "CODE-123456789012", "2026-05-01", env={}, secrets={})
    assert no_config["mode"] == "dry_run"
    assert no_config["sent"] is False


def test_brevo_http_failure_logs_status_without_api_key_and_keeps_manual_delivery(caplog):
    requester = FakeRequester(FakeResponse(401))
    result = send_license_email(
        "cliente@example.com",
        "BANXI-SECRET-CODE-123456",
        "2026-05-01",
        env={
            "BREVO_API_KEY": "top-secret-api-key",
            "BANXI_EMAIL_FROM": "env@example.com",
            "BANXI_EMAIL_FROM_NAME": "BANXI",
        },
        secrets={},
        requester=requester,
    )

    assert result["sent"] is False
    assert result["status_code"] == 401
    assert "status_code=401" in caplog.text
    assert "top-secret-api-key" not in caplog.text
    assert "BANXI-SECRET-CODE-123456" not in caplog.text
    assert "manualmente" in result["message"]


def test_brevo_connection_error_does_not_raise_or_log_api_key(caplog):
    requester = FakeRequester(error=OSError("offline"))
    result = send_license_email(
        "cliente@example.com",
        "BANXI-CODE-1234567890",
        "2026-05-01",
        env={
            "BREVO_API_KEY": "top-secret-api-key",
            "BANXI_EMAIL_FROM": "env@example.com",
            "BANXI_EMAIL_FROM_NAME": "BANXI",
        },
        secrets={},
        requester=requester,
    )
    assert result["sent"] is False
    assert result["mode"] == "error"
    assert "top-secret-api-key" not in caplog.text
