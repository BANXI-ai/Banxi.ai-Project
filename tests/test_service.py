import pandas as pd

from banxi.service import categorize, classify_by_local_rule, find_possible_duplicates, find_special_review_flags, find_transaction_anomalies, format_cop, format_date, normalize_description_for_cache, prepare_transactions, summarize_transactions
from banxi.service import summarize_financial_flows


def test_service_prepares_and_summarizes_transactions():
    raw = pd.DataFrame({
        "Fecha": ["2026-01-01", "2026-01-02"],
        "Descripción": ["Venta", "Compra"],
        "Monto": [100, -20],
    })
    prepared = prepare_transactions(raw, "Fecha", "Descripción", "Monto")
    prepared["categoria"] = ["Ventas", "Otros gastos"]
    summary = summarize_transactions(prepared)
    assert set(summary["categoria"]) == {"Ventas", "Otros gastos"}
    assert summary["monto"].sum() == 80


def test_formats_cop_and_dates_for_display_without_changing_numbers():
    assert format_cop(7760000.5) == "$ 7.760.000,50"
    assert format_cop(-45000) == "-$ 45.000,00"
    assert format_date(pd.Timestamp("2026-12-27 00:00:00")) == "2026-12-27"


def test_flags_possible_income_and_expense_sign_anomalies():
    frame = pd.DataFrame({
        "descripcion": ["Venta en mostrador", "Pago de energía", "Compra de café", "Pago de cliente"],
        "monto": [-200.0, 300.0, -100.0, 500.0],
    })
    anomalies = find_transaction_anomalies(frame)
    assert [item["fila"] for item in anomalies] == [1, 2]
    assert all(item["motivo"] for item in anomalies)


def test_detects_duplicates_by_date_description_and_amount_without_removing_rows():
    frame = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")] * 3,
        "descripcion": ["Compra café", " compra café ", "Otra compra"],
        "monto": [-1200.0, -1200.0, -1200.0],
    })
    assert [item["fila"] for item in find_possible_duplicates(frame)] == [1, 2]
    assert len(frame) == 3


def test_anomaly_detector_does_not_match_venta_inside_inventario():
    frame = pd.DataFrame({
        "descripcion": ["Compra inventario café", "Devolución/anulación de venta"],
        "monto": [-1250000.5, -45000.0],
    })
    anomalies = find_transaction_anomalies(frame)
    assert [item["fila"] for item in anomalies] == [2]


def test_flags_digital_ads_saas_streaming_and_meals_for_accounting_review():
    frame = pd.DataFrame({
        "descripcion": ["Facebook Ads", "Google Workspace", "Netflix", "Almuerzo con cliente", "Pago de arriendo"],
        "monto": [-100, -20, -15, -80, -500],
    })
    flags = find_special_review_flags(frame)
    assert [item["regla"] for item in flags] == [
        "Pauta digital", "Suscripción SaaS/streaming", "Suscripción SaaS/streaming", "Comidas",
    ]
    assert all("posible no deducible" in item["aviso"] for item in flags)


def test_local_classification_rules_cover_frequent_colombian_movements_without_gemini():
    examples = {
        "Pago Enel energía": "Servicios públicos",
        "Comisión Redeban": "Comisiones bancarias",
        "Arriendo oficina": "Arriendo",
        "Gasolina Terpel": "Transporte y mensajería",
        "Pago nómina": "Nómina / Honorarios",
        "Pago DIAN retefuente": "Impuestos",
        "Facebook Ads": "Otros gastos",
        "Google Workspace": "Gastos de oficina / Papelería",
        "Almuerzo cliente": "Otros gastos",
    }
    for description, expected in examples.items():
        category, rule = classify_by_local_rule(description)
        assert category == expected
        assert rule


def test_datafono_positive_is_sales_and_negative_remains_bank_commission_with_audit_trace():
    from io import BytesIO

    from openpyxl import load_workbook

    from banxi.export import build_excel_report

    frame = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "descripcion": ["VENTA POS DATAFONO", "DATAFONO"],
        "monto": [125000.0, -3500.0],
    })

    result = categorize(frame, None)

    assert result["categoria"].tolist() == ["Ventas", "Comisiones bancarias"]
    assert result.attrs["classification_audit"]["reglas_locales"] == {
        "Venta POS / datáfono positiva": 1,
        "Comisiones bancarias": 1,
    }
    workbook = load_workbook(BytesIO(build_excel_report(
        result,
        include_puc=True,
        puc_catalog={"empresa": "Prueba", "cuentas": {
            "Ventas": {"codigo": "4135", "nombre": "Ventas"},
            "Comisiones bancarias": {"codigo": "530505", "nombre": "Gastos bancarios"},
        }},
        audit_context={"classification": result.attrs["classification_audit"]},
    )), data_only=False)
    support = workbook["Soporte_Tecnico"]
    support_audit = {
        support.cell(row=row, column=1).value: support.cell(row=row, column=2).value
        for row in range(1, support.max_row + 1)
    }
    assert workbook["Movimientos"]["E2"].value.startswith("4135")
    assert workbook["Movimientos"]["E3"].value.startswith("530505")
    assert "Venta POS / datáfono positiva: 1" in support_audit["Reglas locales de clasificación"]


def test_all_local_matches_make_zero_gemini_calls():
    frame = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "descripcion": ["Pago EPM energía", "Comisión Bold"],
        "monto": [-40.0, -10.0],
    })

    class NeverCalled:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                raise AssertionError("Gemini must not be called for local matches")

    result = categorize(frame, "test-key", client=NeverCalled())
    assert result.attrs["classification_audit"]["Regla"] == 2
    assert result.attrs["classification_audit"]["Gemini"] == 0


def test_description_normalization_collapses_accents_and_variable_invoice_references():
    assert normalize_description_for_cache("Pago FACTURA No. 123456, Café Bogotá") == normalize_description_for_cache(
        "pago factura #987654, Cafe Bogota"
    )
    assert normalize_description_for_cache("Pago pedido 123 Café") == normalize_description_for_cache("Pago pedido 987 Cafe")


def test_categorization_cache_deduplicates_unknown_rows_and_reuses_session_results():
    import json

    from banxi.service import categorize

    class FakeModels:
        def __init__(self):
            self.calls = []

        def generate_content(self, **kwargs):
            self.calls.append(kwargs)
            payload = json.loads(kwargs["contents"].split("Movimientos:\n", 1)[1])
            response = json.dumps([{"id": payload[0]["id"], "categoria": "Otros gastos"}])
            return type("Response", (), {"text": response})()

    client = type("Client", (), {"models": FakeModels()})()
    frame = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-01-01"] * 4),
        "descripcion": [
            "Servicio EPM energía", "Pago proveedor ABC factura 123456",
            "Pago proveedor ABC factura 987654", "Pago proveedor XYZ factura 112233",
        ],
        "monto": [-100.0, -20.0, -20.0, -30.0],
    })
    cache = {}
    first = categorize(frame, "test-key", client=client, cache=cache, batch_size=1)
    assert first["categoria"].tolist() == [
        "Servicios públicos", "Otros gastos", "Otros gastos", "Otros gastos",
    ]
    assert first.attrs["classification_audit"] == {
        "Regla": 1, "Caché": 0, "Gemini": 3, "Fallback": 0,
        "reglas_locales": {"Servicios públicos": 1},
        "lotes_gemini_completados": 2,
        "motivo_fallback": None,
    }
    assert len(client.models.calls) == 2
    assert all(len(json.loads(call["contents"].split("Movimientos:\n", 1)[1])) == 1 for call in client.models.calls)

    repeated = frame.iloc[1:3].copy()
    second = categorize(repeated, "", cache=cache)
    assert second.attrs["classification_audit"]["Caché"] == 2
    assert second.attrs["classification_audit"]["Fallback"] == 0


def test_missing_api_key_keeps_local_classifications_and_uses_fallback_for_unmatched_rows():
    frame = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "descripcion": ["Factura Vanti gas natural", "Pago proveedor desconocido"],
        "monto": [-50.0, -20.0],
    })
    result = categorize(frame, None)
    assert result["categoria"].tolist() == ["Servicios públicos", "Otros gastos"]
    assert result.attrs["classification_audit"]["Regla"] == 1
    assert result.attrs["classification_audit"]["Fallback"] == 1
    assert result.attrs["classification_audit"]["motivo_fallback"] == "key_missing"


def test_local_only_resolution_does_not_attempt_gemini_without_consent():
    frame = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["Proveedor sin patrón"],
        "monto": [-25.0],
    })
    result = categorize(frame, "configured-secret-is-not-used", allow_gemini=False)
    assert result["categoria"].tolist() == ["Otros gastos"]
    assert result.attrs["classification_audit"]["motivo_fallback"] == "not_requested"


def test_quota_failure_falls_back_and_export_keeps_all_five_sheets():
    import json
    from io import BytesIO

    from openpyxl import load_workbook

    from banxi.export import build_excel_report
    from banxi.service import categorize

    class QuotaFailure(Exception):
        code = 429

    class FailingModels:
        def generate_content(self, **kwargs):
            raise QuotaFailure("private quota response")

    client = type("Client", (), {"models": FailingModels()})()
    frame = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")],
        "descripcion": ["Pago desconocido proveedor 23456", "Pago Enel energía"],
        "monto": [-100.0, -200.0],
    })
    categorized = categorize(frame, "test-key", client=client)
    audit = categorized.attrs["classification_audit"]
    assert categorized["categoria"].tolist() == ["Otros gastos", "Servicios públicos"]
    assert audit["Fallback"] == 1 and audit["Regla"] == 1 and audit["Gemini"] == 0
    assert audit["motivo_fallback"] == "quota"
    assert audit["reglas_locales"] == {"Servicios públicos": 1}

    report = build_excel_report(
        categorized,
        audit_context={"classification": audit, "warnings": ["Gemini quota; se aplicó respaldo."]},
    )
    workbook = load_workbook(BytesIO(report), data_only=False)
    assert workbook.sheetnames == ["Movimientos", "Resumen", "Asientos_Contables", "Soporte_Tecnico", "Resumen_Valores"]
    support = workbook["Soporte_Tecnico"]
    rows = {support.cell(row=row, column=1).value: support.cell(row=row, column=2).value for row in range(1, support.max_row + 1)}
    assert rows["Filas resueltas por regla"] == 1
    assert rows["Filas de respaldo"] == 1
    assert rows["Motivo de respaldo"] == "quota"
    assert rows["Reglas locales de clasificación"] == "Servicios públicos: 1"
    assert "quota" in rows["Advertencias de calidad"]


def test_operating_kpis_exclude_capital_and_internal_transfers_but_statement_flow_includes_them():
    frame = pd.DataFrame({
        "categoria": ["Ventas", "Arriendo", "Transferencia entre cuentas propias", "Aporte de capital / Socio"],
        "monto": [1000.0, -300.0, 500.0, 2000.0],
    })
    summary = summarize_financial_flows(frame)
    assert summary["operating_income"] == 1000.0
    assert summary["operating_expenses"] == -300.0
    assert summary["operating_net"] == 700.0
    assert summary["statement_net"] == 3200.0
    assert summary["non_operating_net"] == 2500.0
