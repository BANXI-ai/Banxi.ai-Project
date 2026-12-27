import pandas as pd

from banxi.service import find_possible_duplicates, find_transaction_anomalies, format_cop, format_date, prepare_transactions, summarize_transactions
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
