from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from banxi.config import CATEGORIES, NON_OPERATIONAL_CATEGORIES
from banxi.export import build_excel_report, build_export_filename


def test_exports_both_sheets_and_neutralizes_formula_like_text():
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["=HYPERLINK(\"https://example.invalid\",\"x\")"],
        "monto": [-12.0],
        "categoria": ["Otros gastos"],
    })
    summary = pd.DataFrame({"categoria": ["Otros gastos"], "monto": [-12.0]})
    data = build_excel_report(transactions, summary)
    workbook = load_workbook(BytesIO(data), data_only=False)
    assert workbook.sheetnames == ["Movimientos", "Resumen", "Asientos_Contables", "Soporte_Tecnico", "Resumen_Valores"]
    cell = workbook["Movimientos"]["B2"]
    assert cell.data_type == "s"
    assert cell.value.startswith("'=HYPERLINK")


def test_support_sheet_appends_audit_trail_without_changing_base_columns():
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["Venta de prueba"],
        "monto": [119000.0],
        "categoria": ["Ventas"],
    })
    tax_configs = {
        "row:0": {
            "IVA": {"active": True, "rate_percent": 19, "base_cop": 119000, "mode": "Incluido"},
        },
    }
    workbook = load_workbook(BytesIO(build_excel_report(
        transactions,
        tax_configs=tax_configs,
        audit_context={
            "selected_modes": ["Revisión tributaria"],
            "warnings": ["1 fila omitida"],
            "tax_profile": {"nombre": "Perfil revisado", "municipio": "Bogotá", "regimen": "Por confirmar"},
            "puc_company": "Comercio demo",
            "classification": {"reglas_locales": {"Servicios públicos": 2, "Arriendo": 1}},
            "reconciliation": {
                "reglas": "Coincidencia uno a uno por fecha y monto; tolerancia COP 0,01.",
                "resultado": "Diferencia pendiente de explicar",
                "conciliados": 3,
                "exactos": 2,
                "asistidos": 1,
                "solo_en_banco": 1,
                "solo_en_libros": 2,
                "diferencia_cop": 125.5,
                "modo_monto": "Porcentual (%)",
                "tolerancia_monto": 1.0,
                "tolerancia_dias": 2,
            },
        },
    )), data_only=False)
    support = workbook["Soporte_Tecnico"]
    assert [support.cell(row=1, column=column).value for column in range(1, 12)] == [
        "Asiento_ID", "Movimiento_ID", "Fecha", "Categoría", "Monto_Banco_COP",
        "Impuesto", "Tarifa_pct", "Base_COP", "Modo", "Valor_Impuesto_COP", "Estado_Revision",
    ]
    audit = {
        support.cell(row=row, column=1).value: support.cell(row=row, column=2).value
        for row in range(1, support.max_row + 1)
    }
    assert audit["Reglas tributarias aplicadas"].startswith("IVA 19% Incluido")
    assert audit["Resumen partida doble"] == "Cuadra"
    assert audit["Débitos propuestos COP"] == audit["Créditos propuestos COP"]
    assert audit["Diferencia partida doble COP"] == 0
    assert audit["Revisión humana"].startswith("OBLIGATORIA")
    assert "1 fila omitida" in audit["Advertencias de calidad"]
    assert audit["Perfil tributario"] == "Perfil revisado"
    assert audit["Municipio del perfil"] == "Bogotá"
    assert audit["Catálogo PUC empresa"] == "Comercio demo"
    assert audit["Reglas locales de clasificación"] == "Arriendo: 1; Servicios públicos: 2"
    assert audit["Reglas de conciliación"].startswith("Coincidencia uno a uno")
    assert audit["Resultado de conciliación"] == "Diferencia pendiente de explicar"
    assert audit["Movimientos conciliados"] == 3
    assert audit["Conciliaciones exactas"] == 2
    assert audit["Conciliaciones asistidas · requieren revisión"] == 1
    assert audit["Solo en banco"] == 1
    assert audit["Solo en libros"] == 2
    assert audit["Modo de tolerancia de monto"] == "Porcentual (%)"
    assert audit["Tolerancia de monto aplicada"] == 1.0
    assert audit["Tolerancia de fecha aplicada (días)"] == 2
    assert audit["Diferencia banco menos libros COP"] == 125.5


def test_keeps_decimal_precision_and_formats_movement_cells():
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-12-01")] * 7,
        "descripcion": ["Venta de productos"] * 6 + ["Venta ficticia de café de especialidad"],
        "monto": [1000000.0, 1000000.0, 1000000.0, 1000000.0, 1000000.0, 1510000.0, 1250000.5],
        "categoria": ["Ventas"] * 7,
    })
    workbook = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)
    sheet = workbook["Movimientos"]

    assert sheet["C8"].value == 1250000.5
    assert "0.00" in sheet["C8"].number_format
    assert sheet["A2"].number_format == "yyyy-mm-dd"
    assert str(sheet["A2"].value).startswith("2026-12-01")
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:D8"
    assert sheet["A1"].font.bold
    assert sheet["A1"].font.color.rgb.endswith("FFFFFF")
    assert sheet.column_dimensions["B"].width > len("Venta ficticia de café de especialidad")


def test_summary_contains_live_formulas_for_categories_percent_and_totals():
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-02")],
        "descripcion": ["Venta", "Arriendo"],
        "monto": [1250000.5, -500000.0],
        "categoria": ["Ventas", "Arriendo"],
    })
    workbook = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)
    summary = workbook["Resumen"]

    assert summary["B2"].value.startswith("=SUMIF(")
    assert summary["C2"].value.startswith("=IF(")
    income_row = len(CATEGORIES) + 3
    expense_row = income_row + 1
    operating_net_row = expense_row + 1
    statement_net_row = operating_net_row + 1
    assert summary[f"B{len(CATEGORIES) + 1}"].value.startswith("=SUMIF(")
    assert summary[f"B{income_row}"].value.startswith('=SUMIF(')
    assert summary[f"B{expense_row}"].value.startswith('=SUMIF(')
    assert summary[f"B{operating_net_row}"].value == f"=B{income_row}+B{expense_row}"
    assert summary[f"B{statement_net_row}"].value.startswith("=SUM(")
    assert summary[f"C{income_row}"].value.startswith("=IF(")
    assert "SUMIF" in summary[f"B{len(CATEGORIES) + 9}"].value
    assert "0.00" in summary["B2"].number_format
    assert summary["C2"].number_format == "0.0%"
    assert summary.column_dimensions["A"].width > len("Proveedores / Costo de venta")
    assert summary.column_dimensions["B"].width >= 20
    assert workbook.calculation.fullCalcOnLoad is True
    assert workbook.calculation.calcMode == "auto"


def test_all_formula_prefixes_remain_safe_as_user_text():
    descriptions = ["=1+1", "+SUM(A1:A2)", "-texto iniciado con guion", "@SUM(A1:A2)"]
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")] * len(descriptions),
        "descripcion": descriptions,
        "monto": [1.0, 2.0, -3.0, 4.0],
        "categoria": ["Ventas"] * len(descriptions),
    })
    workbook = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)
    sheet = workbook["Movimientos"]
    for row_number, description in enumerate(descriptions, start=2):
        cell = sheet.cell(row=row_number, column=2)
        assert cell.data_type == "s"
        assert cell.value == "'" + description


def test_puc_column_is_optional_and_includes_reference_note():
    from banxi.config import PUC_REFERENTIAL_NOTE

    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["Pago local"],
        "monto": [-100.0],
        "categoria": ["Arriendo"],
    })
    ordinary = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)
    assert ordinary["Movimientos"]["E1"].value is None
    with_puc = load_workbook(BytesIO(build_excel_report(transactions, include_puc=True)), data_only=False)
    assert with_puc["Movimientos"]["E1"].value == "Cuenta PUC referencial"
    assert with_puc["Movimientos"]["E2"].value == "Clase 5 — Gastos"
    assert PUC_REFERENTIAL_NOTE in with_puc["Resumen"][f"A{len(CATEGORIES) + 13}"].value


def test_custom_company_puc_catalog_flows_to_movements_and_resumen_valores_without_sign_inversion():
    from banxi.puc import load_puc_catalog_json

    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["Devolución a cliente"],
        "monto": [-45000.0],
        "categoria": ["Devoluciones / Anulaciones"],
    })
    catalog = load_puc_catalog_json(
        '{"empresa":"Comercio demo","cuentas":{"Devoluciones / Anulaciones":{"codigo":"4175","nombre":"Devoluciones en ventas"}}}'
    )
    workbook = load_workbook(BytesIO(build_excel_report(transactions, include_puc=True, puc_catalog=catalog)), data_only=False)
    assert workbook.sheetnames == ["Movimientos", "Resumen", "Asientos_Contables", "Soporte_Tecnico", "Resumen_Valores"]
    assert workbook["Movimientos"]["E2"].value == "4175 — Devoluciones en ventas"
    assert workbook["Movimientos"]["C2"].value == -45000
    assert workbook["Resumen_Valores"]["B2"].value == "4175"
    assert workbook["Resumen_Valores"]["C2"].value == 45000
    assert workbook["Resumen"][f"B{len(CATEGORIES) + 6}"].value.startswith("=SUM(")


def test_operating_formulas_exclude_non_operating_categories_and_flow_formula_includes_all():
    transactions = pd.DataFrame({
        "fecha": pd.to_datetime(["2026-04-01"] * 4),
        "descripcion": ["Venta", "Arriendo", "Traslado propio", "Aporte socio"],
        "monto": [1000.0, -300.0, 500.0, 2000.0],
        "categoria": ["Ventas", "Arriendo", NON_OPERATIONAL_CATEGORIES[0], NON_OPERATIONAL_CATEGORIES[1]],
    })
    sheet = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)["Resumen"]
    income_row = len(CATEGORIES) + 3
    expense_row = income_row + 1
    net_row = income_row + 2
    flow_row = income_row + 3
    assert all(category in sheet[f"B{income_row}"].value for category in NON_OPERATIONAL_CATEGORIES)
    assert all(category in sheet[f"B{expense_row}"].value for category in NON_OPERATIONAL_CATEGORIES)
    assert sheet[f"B{net_row}"].value == f"=B{income_row}+B{expense_row}"
    assert sheet[f"B{flow_row}"].value.startswith("=SUM(")
    nonop_start = len(CATEGORIES) + 9
    assert sheet[f"B{nonop_start}"].value.startswith("=SUMIF(")
    assert sheet[f"B{nonop_start + 1}"].value.startswith("=SUMIF(")


def test_monetary_widths_header_alignment_and_operational_total_percent_formulas():
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-06-01"), pd.Timestamp("2026-06-02")],
        "descripcion": ["Venta grande", "Aporte"],
        "monto": [125000000.0, 900000000.0],
        "categoria": ["Ventas", "Aporte de capital / Socio"],
    })
    workbook = load_workbook(BytesIO(build_excel_report(transactions)), data_only=False)
    movements = workbook["Movimientos"]
    summary = workbook["Resumen"]
    assert movements.column_dimensions["C"].width >= 18
    assert summary.column_dimensions["B"].width >= 18
    assert movements["C1"].alignment.horizontal == "center"
    assert summary["B1"].alignment.horizontal == "right"
    assert summary["C1"].alignment.horizontal == "right"
    assert movements.row_dimensions[1].height == summary.row_dimensions[1].height
    income_row = len(CATEGORIES) + 3
    for row in (income_row, income_row + 1, income_row + 2, income_row + 3):
        assert summary[f"C{row}"].value.startswith("=IF(")
        assert summary[f"C{row}"].fill.fgColor.rgb == summary[f"A{row}"].fill.fgColor.rgb


def test_build_export_filename_sanitizes_label_fallback_and_period_range():
    one_month = pd.DataFrame({"fecha": pd.to_datetime(["2026-02-01", "2026-02-28"])})
    name = build_export_filename(one_month, "extracto.csv", "  Café / Norte: 1. ")
    assert name == "BANXI_Café_Norte_1_2026-02.xlsx"

    multi_month = pd.DataFrame({"fecha": pd.to_datetime(["2026-02-28", "2026-04-01"])})
    fallback = build_export_filename(multi_month, "Movimientos bancarios.final.csv")
    assert fallback == "BANXI_Movimientos_bancarios_final_2026-02_a_2026-04.xlsx"

    timestamped = build_export_filename(one_month, "extracto.csv", include_timestamp=True)
    assert timestamped.startswith("BANXI_extracto_2026-02_")
    assert timestamped.endswith(".xlsx") and len(timestamped.split("_")[-1].split(".")[0]) == 4
    assert len(build_export_filename(one_month, "extracto.csv", "x" * 100).split("_")[1]) == 40
