from io import BytesIO

import pandas as pd
import pytest
from openpyxl import load_workbook

from banxi.errors import ValidationError
from banxi.export import build_excel_report
from banxi.journal import build_journal_entries, build_technical_support, calculate_tax


def sample_transactions():
    return pd.DataFrame({
        "fecha": pd.to_datetime(["2026-08-01", "2026-08-02"]),
        "descripcion": ["Venta cliente", "Compra insumos"],
        "monto": [119000.0, -200000.0],
        "categoria": ["Ventas", "Proveedores / Costo de venta"],
    })


def test_calculates_included_and_additional_tax_with_editable_base_and_rate():
    included = calculate_tax(119000, 19, "Incluido")
    additional = calculate_tax(100000, 2.5, "Adicional")
    assert included["taxable_base_cop"] == 100000
    assert included["tax_amount_cop"] == 19000
    assert additional["taxable_base_cop"] == 100000
    assert additional["tax_amount_cop"] == 2500


def test_builds_balanced_entries_and_technical_support_for_row_and_category_rules():
    transactions = sample_transactions()
    settings = {
        "category:Ventas": {
            "IVA": {"active": True, "rate_percent": 19, "base_cop": 0, "mode": "Incluido"},
        },
        "row:1": {
            "IVA": {"active": False, "rate_percent": 0, "base_cop": 0, "mode": "Adicional"},
            "Retefuente": {"active": True, "rate_percent": 2.5, "base_cop": 200000, "mode": "Adicional"},
            "ReteICA": {"active": False, "rate_percent": 0, "base_cop": 0, "mode": "Adicional"},
        },
    }
    entries = build_journal_entries(transactions, settings)

    assert [entry["asiento_id"] for entry in entries] == ["BANXI-000001", "BANXI-000002"]
    assert entries[0]["impuestos"][0]["tax_name"] == "IVA"
    assert entries[0]["impuestos"][0]["tax_amount_cop"] == pytest.approx(19000)
    assert [tax["tax_name"] for tax in entries[1]["impuestos"]] == ["Retefuente"]
    assert all(
        sum(line["Débito"] for line in entry["lineas"]) == pytest.approx(sum(line["Crédito"] for line in entry["lineas"]))
        for entry in entries
    )
    support = build_technical_support(entries)
    assert support["Impuesto"].tolist() == ["IVA", "Retefuente"]
    assert set(support["Estado_Revision"]) == {"Pendiente de revisión"}


def test_rejects_invalid_manual_tax_rate_and_mode():
    with pytest.raises(ValidationError, match="entre 0 y 100"):
        calculate_tax(1000, 101, "Adicional")
    with pytest.raises(ValidationError, match="modo"):
        calculate_tax(1000, 19, "Desconocido")


def test_excel_adds_clean_journal_and_support_sheets_without_changing_existing_sheets():
    transactions = sample_transactions().iloc[:1].copy()
    settings = {
        "row:0": {
            "IVA": {"active": True, "rate_percent": 19, "base_cop": 119000, "mode": "Incluido"},
        },
    }
    workbook = load_workbook(BytesIO(build_excel_report(transactions, tax_configs=settings)), data_only=False)
    assert workbook.sheetnames[:2] == ["Movimientos", "Resumen"]
    journal = workbook["Asientos_Contables"]
    assert [journal.cell(row=6, column=column).value for column in range(1, 5)] == ["Cuenta", "Descripción", "Débito", "Crédito"]
    assert journal["A1"].value == "Asiento_ID"
    assert journal["A2"].value == "Fecha"
    assert journal["A3"].value == "Tercero"
    assert journal["A4"].value == "Impuestos/tarifas"
    assert journal["A5"].value == "Estado_Revision"
    column_a_values = [
        journal.cell(row=row, column=1).value
        for row in range(7, journal.max_row + 1)
    ]
    assert "SUMAS IGUALES" in column_a_values
    assert any("IVA" in str(v) and "validar cuenta y tratamiento" in str(v) for v in column_a_values)
    total_row = next(
        row for row in range(7, journal.max_row + 1)
        if journal.cell(row=row, column=1).value == "SUMAS IGUALES"
    )
    formula_cell = journal.cell(row=total_row, column=2).value
    assert isinstance(formula_cell, str) and formula_cell.startswith("=IF(")
    assert journal.cell(row=total_row, column=4).value == f"=SUM(D7:D{total_row - 1})"
    support = workbook["Soporte_Tecnico"]
    assert support["F1"].value == "Impuesto"
    assert support["F2"].value == "IVA"
