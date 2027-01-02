import json

import pandas as pd
import pytest

from banxi.categorization import categorize_transactions
from banxi.errors import CategorizationError


class FakeModels:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return type("Response", (), {"text": next(self.responses)})()


class FakeClient:
    def __init__(self, responses):
        self.models = FakeModels(responses)


def transactions(count=3):
    return pd.DataFrame({
        "fecha": pd.date_range("2026-01-01", periods=count),
        "descripcion": [f"Movimiento {i}" for i in range(count)],
        "monto": [float(i + 1) for i in range(count)],
    })


def test_categorizes_in_batches_and_reports_progress():
    client = FakeClient([
        json.dumps([{"id": 0, "categoria": "Ventas"}, {"id": 1, "categoria": "Nómina / Honorarios"}]),
        json.dumps([{"id": 2, "categoria": "Otros gastos"}]),
    ])
    progress = []
    result = categorize_transactions(transactions(), "test-key", client=client, batch_size=2, progress_callback=progress.append)
    assert result == ["Ventas", "Nómina / Honorarios", "Otros gastos"]
    assert len(client.models.calls) == 2
    assert progress == [2 / 3, 1.0]


def test_rejects_malformed_json_without_leaking_provider_details():
    with pytest.raises(CategorizationError, match="JSON válido"):
        categorize_transactions(transactions(1), "test-key", client=FakeClient(["not json"]))


def test_parses_json_wrapped_in_markdown_json_fence():
    response = "```json\n[{\"id\":0,\"categoria\":\"Ventas\"}]\n```"
    result = categorize_transactions(transactions(1), "test-key", client=FakeClient([response]))
    assert result == ["Ventas"]


def test_rejects_inconsistent_ids():
    response = json.dumps([{"id": 10, "categoria": "Ventas"}])
    with pytest.raises(CategorizationError, match="identificadores"):
        categorize_transactions(transactions(1), "test-key", client=FakeClient([response]))


def test_rejects_incomplete_batch_response():
    with pytest.raises(CategorizationError, match="omitió movimientos") as error:
        categorize_transactions(transactions(2), "test-key", client=FakeClient([json.dumps([{"id": 0, "categoria": "Ventas"}])]))
    assert error.value.kind == "invalid_response"


def test_rejects_unknown_categories_for_service_fallback():
    with pytest.raises(CategorizationError, match="categoría no permitida") as error:
        categorize_transactions(transactions(1), "test-key", client=FakeClient([json.dumps([{"id": 0, "categoria": "Cuenta PUC"}])]))
    assert error.value.kind == "invalid_response"


def test_provider_exception_has_safe_message():
    class BrokenModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("private provider detail")

    client = type("Client", (), {"models": BrokenModels()})()
    with pytest.raises(CategorizationError, match="Inténtalo de nuevo") as error:
        categorize_transactions(transactions(1), "test-key", client=client)
    assert "private provider detail" not in str(error.value)


def test_invalid_key_error_is_specific_and_keeps_http_status():
    class RejectedKey(Exception):
        code = 400
        message = "API key not valid. Do not display this detail."

    class BrokenModels:
        def generate_content(self, **kwargs):
            raise RejectedKey("API key not valid. Do not display this detail.")

    client = type("Client", (), {"models": BrokenModels()})()
    with pytest.raises(CategorizationError, match="clave configurada") as error:
        categorize_transactions(transactions(1), "test-key", client=client)
    assert error.value.kind == "invalid_key"
    assert error.value.status_code == 400
    assert "Do not display" not in str(error.value)


def test_quota_error_is_specific():
    class QuotaFailure(Exception):
        code = 429

    class BrokenModels:
        def generate_content(self, **kwargs):
            raise QuotaFailure("resource exhausted")

    client = type("Client", (), {"models": BrokenModels()})()
    with pytest.raises(CategorizationError, match="cuota o límite") as error:
        categorize_transactions(transactions(1), "test-key", client=client)
    assert error.value.kind == "quota"
    assert error.value.status_code == 429


def test_model_unavailable_error_is_specific():
    class MissingModel(Exception):
        code = 404

    class BrokenModels:
        def generate_content(self, **kwargs):
            raise MissingModel("model not found")

    client = type("Client", (), {"models": BrokenModels()})()
    with pytest.raises(CategorizationError, match="modelo de Gemini") as error:
        categorize_transactions(transactions(1), "test-key", client=client)
    assert error.value.kind == "model_unavailable"
    assert error.value.status_code == 404


def test_placeholder_key_is_rejected_before_network_use():
    with pytest.raises(CategorizationError, match="texto de ejemplo") as error:
        categorize_transactions(transactions(1), "PEGA_TU_CLAVE_AQUI")
    assert error.value.kind == "invalid_key"


def test_masks_sensitive_ids_in_payload_without_mutating_local_transactions():
    frame = transactions(1)
    frame.loc[0, "descripcion"] = "Pago proveedor NIT 900.123.456-7 cuenta 1234-5678 CC 10203040"
    original = frame.copy(deep=True)
    client = FakeClient([json.dumps([{"id": 0, "categoria": "Otros gastos"}])])
    categorize_transactions(frame, "test-key", client=client)
    sent = client.models.calls[0]["contents"]
    assert "[ID_OCULTO]" in sent
    assert "900.123.456-7" not in sent
    assert "1234-5678" not in sent
    pd.testing.assert_frame_equal(frame, original)


def test_rejects_row_limit_before_any_provider_call(monkeypatch):
    import banxi.categorization as categorization

    monkeypatch.setattr(categorization, "MAX_CATEGORIZATION_ROWS", 1)
    client = FakeClient([json.dumps([{"id": 0, "categoria": "Ventas"}])])
    with pytest.raises(CategorizationError, match="hasta 1 movimientos") as error:
        categorize_transactions(transactions(2), "test-key", client=client)
    assert error.value.kind == "request_limit"
    assert client.models.calls == []


def test_rejects_oversized_payload_before_any_provider_call(monkeypatch):
    import banxi.categorization as categorization

    monkeypatch.setattr(categorization, "MAX_CATEGORIZATION_PAYLOAD_BYTES", 10)
    client = FakeClient([json.dumps([{"id": 0, "categoria": "Ventas"}])])
    with pytest.raises(CategorizationError, match="supera el tamaño máximo") as error:
        categorize_transactions(transactions(1), "test-key", client=client)
    assert error.value.kind == "request_limit"
    assert client.models.calls == []
