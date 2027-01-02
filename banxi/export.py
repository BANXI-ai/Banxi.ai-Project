"""Excel report generation with exact numeric cells and recalculating formulas."""

from datetime import date, datetime
from io import BytesIO
import math
import re

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import CATEGORIES, NON_OPERATIONAL_CATEGORIES, PUC_REFERENTIAL, PUC_REFERENTIAL_NOTE
from .errors import ExportError
from .journal import build_journal_entries, build_technical_audit, build_technical_support
from .puc import puc_code, puc_reference

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
BRAND_INDIGO = "5B5CE2"
WHITE = "FFFFFF"
MONEY_FORMAT = "$ #,##0.00"
PERCENT_FORMAT = "0.0%"
DATE_FORMAT = "yyyy-mm-dd"


def _safe_excel_text(value):
    """Store user-provided strings as text, never as executable formulas."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def _as_excel_date(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return _safe_excel_text(str(value))


def _set_header(ws, headers):
    fill = PatternFill("solid", fgColor=BRAND_INDIGO)
    for column, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=column, value=title)
        cell.fill = fill
        cell.font = Font(color=WHITE, bold=True)
        numeric_headers = {"monto", "total", "% sobre ingresos"}
        cell.alignment = Alignment(vertical="center", horizontal="right" if str(title).casefold() in numeric_headers else "left")
    ws.row_dimensions[1].height = 24


def _auto_width(ws, minimum=10, maximum=60, margin=3):
    for column_cells in ws.columns:
        column = column_cells[0].column
        longest = 0
        for cell in column_cells:
            if cell.data_type == "f":
                continue
            if cell.value is not None:
                longest = max(longest, len(str(cell.value)))
        ws.column_dimensions[get_column_letter(column)].width = min(max(longest + margin, minimum), maximum)


def _bogota_now():
    from datetime import datetime, timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo('America/Bogota'))
    except Exception:
        return datetime.now(timezone(timedelta(hours=-5)))

def build_export_filename(
    transactions: pd.DataFrame,
    source_filename: str,
    client_name: str | None = None,
    *,
    include_timestamp: bool = False,
) -> str:
    """Build a Windows-safe download name using the transaction date range."""
    raw_label = str(client_name or "").strip()
    if not raw_label:
        raw_label = str(source_filename).replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    label = re.sub(r'[\\/:*?"<>|]', "_", raw_label)
    label = re.sub(r"\s+", "_", label)
    label = re.sub(r"[._-]+", "_", label).strip("._-")[:40].strip("._-") or "extracto"

    dates = pd.to_datetime(transactions.get("fecha", pd.Series(dtype=object)), errors="coerce").dropna()
    if dates.empty:
        period = date.today().strftime("%Y-%m-%d")
    else:
        months = sorted(dates.dt.to_period("M").astype(str).unique())
        period = months[0] if len(months) == 1 else f"{months[0]}_a_{months[-1]}"
    timestamp = f"_{_bogota_now().strftime("%H%M")}" if include_timestamp else ""
    return f"BANXI_{label}_{period}{timestamp}.xlsx"


def _excel_money_width(values) -> int:
    lengths = [len(f"{'-' if float(value) < 0 else ''}$ {abs(float(value)):,.2f}") for value in values if value is not None and math.isfinite(float(value))]
    return max(20, (max(lengths) + 2) if lengths else 20)



def _add_journal_worksheets(
    workbook: Workbook,
    transactions: pd.DataFrame,
    tax_configs: dict | None,
    audit_context: dict | None = None,
    puc_catalog: dict | None = None,
) -> None:
    entries = build_journal_entries(transactions, tax_configs, puc_catalog)
    journal = workbook.create_sheet("Asientos_Contables")
    support = workbook.create_sheet("Soporte_Tecnico")
    current_row = 1
    metadata_labels = (
        ("Asiento_ID", "asiento_id"),
        ("Fecha", "fecha"),
        ("Tercero", "tercero"),
        ("Impuestos/tarifas", "impuestos_tarifas"),
        ("Estado_Revision", "estado_revision"),
    )
    for entry in entries:
        for label, key in metadata_labels:
            journal.cell(row=current_row, column=1, value=label).font = Font(bold=True, color=BRAND_INDIGO)
            value = entry[key]
            if key == "fecha":
                value = _as_excel_date(value)
            cell = journal.cell(row=current_row, column=2, value=_safe_excel_text(value))
            journal.merge_cells(start_row=current_row, start_column=2, end_row=current_row, end_column=4)
            if key == "fecha" and value is not None:
                cell.number_format = DATE_FORMAT
            cell.alignment = Alignment(vertical="top", wrap_text=key in {"tercero", "impuestos_tarifas"})
            current_row += 1

        header_row = current_row
        header_fill = PatternFill("solid", fgColor=BRAND_INDIGO)
        for column, title in enumerate(("Cuenta", "Descripción", "Débito", "Crédito"), start=1):
            cell = journal.cell(row=header_row, column=column, value=title)
            cell.fill = header_fill
            cell.font = Font(color=WHITE, bold=True)
            cell.alignment = Alignment(vertical="center", horizontal="right" if title in {"Débito", "Crédito"} else "left")
        journal.row_dimensions[header_row].height = 22
        first_line_row = header_row + 1
        for line_offset, line in enumerate(entry["lineas"]):
            row_number = first_line_row + line_offset
            journal.cell(row=row_number, column=1, value=_safe_excel_text(line["Cuenta"]))
            journal.cell(row=row_number, column=2, value=_safe_excel_text(line["Descripción"]))
            for column, key in ((3, "Débito"), (4, "Crédito")):
                cell = journal.cell(row=row_number, column=column, value=float(line[key]))
                cell.number_format = MONEY_FORMAT
                cell.alignment = Alignment(horizontal="right", vertical="top")
        last_line_row = first_line_row + len(entry["lineas"]) - 1
        total_row = max(first_line_row, last_line_row + 1)
        journal.cell(row=total_row, column=1, value="SUMAS IGUALES").font = Font(bold=True, color=BRAND_INDIGO)
        if entry["lineas"]:
            debit_formula = f"=SUM(C{first_line_row}:C{last_line_row})"
            credit_formula = f"=SUM(D{first_line_row}:D{last_line_row})"
        else:
            debit_formula = "=0"
            credit_formula = "=0"
        status_cell = journal.cell(
            row=total_row,
            column=2,
            value=f'=IF(ROUND(C{total_row},2)=ROUND(D{total_row},2),"OK","REVISAR")',
        )
        status_cell.font = Font(bold=True, color="176B3A")
        for column, formula in ((3, debit_formula), (4, credit_formula)):
            cell = journal.cell(row=total_row, column=column, value=formula)
            cell.number_format = MONEY_FORMAT
            cell.font = Font(bold=True, color=BRAND_INDIGO)
        current_row = total_row + 2

    journal.freeze_panes = "A1"
    journal.column_dimensions["A"].width = 34
    journal.column_dimensions["B"].width = 62
    journal.column_dimensions["C"].width = 22
    journal.column_dimensions["D"].width = 22

    support_data = build_technical_support(entries)
    _set_header(support, tuple(support_data.columns))
    for row_number, values in enumerate(support_data.itertuples(index=False, name=None), start=2):
        for column_number, (header, value) in enumerate(zip(support_data.columns, values), start=1):
            if header == "Fecha":
                value = _as_excel_date(value)
            cell = support.cell(row=row_number, column=column_number, value=_safe_excel_text(value))
            if header in {"Monto_Banco_COP", "Base_COP", "Valor_Impuesto_COP"} and value is not None:
                cell.number_format = MONEY_FORMAT
            elif header == "Fecha" and value is not None:
                cell.number_format = DATE_FORMAT
    audit_rows = build_technical_audit(entries, audit_context)
    audit_start = support.max_row + 3
    support.cell(row=audit_start, column=1, value="Campo").font = Font(bold=True, color=WHITE)
    support.cell(row=audit_start, column=2, value="Valor").font = Font(bold=True, color=WHITE)
    for cell in support[audit_start][:2]:
        cell.fill = PatternFill("solid", fgColor=BRAND_INDIGO)
    for row_number, (label, value) in enumerate(audit_rows, start=audit_start + 1):
        support.cell(row=row_number, column=1, value=_safe_excel_text(label)).font = Font(bold=label == "Revisión humana")
        value_cell = support.cell(row=row_number, column=2, value=_safe_excel_text(value))
        if label in {"Débitos propuestos COP", "Créditos propuestos COP", "Diferencia partida doble COP", "Diferencia banco menos libros COP"}:
            value_cell.number_format = MONEY_FORMAT
        if label == "Revisión humana":
            value_cell.font = Font(bold=True, color="A83D38")
    support.freeze_panes = "A2"
    support.auto_filter.ref = f"A1:{get_column_letter(len(support_data.columns))}{len(support_data) + 1}"
    _auto_width(support, minimum=13, maximum=52, margin=3)


def build_excel_report(
    transactions: pd.DataFrame,
    summary: pd.DataFrame | None = None,
    *,
    include_puc: bool = False,
    tax_configs: dict | None = None,
    audit_context: dict | None = None,
    puc_catalog: dict | None = None,
) -> bytes:
    """Build Movimientos and formula-driven Resumen workbook sheets."""
    try:
        required = ("fecha", "descripcion", "monto", "categoria")
        if any(column not in transactions.columns for column in required):
            raise ExportError("Los movimientos deben incluir fecha, descripcion, monto y categoria.")

        categories = list(CATEGORIES)
        if summary is not None and "categoria" in summary.columns:
            categories.extend(str(value) for value in summary["categoria"].dropna() if str(value) not in categories)
        categories.extend(str(value) for value in transactions["categoria"].dropna() if str(value) not in categories)

        workbook = Workbook()
        movements = workbook.active
        movements.title = "Movimientos"
        summary_sheet = workbook.create_sheet("Resumen")
        movement_headers = ("Fecha", "Descripción", "Monto", "Categoría", "Cuenta PUC referencial") if include_puc else ("Fecha", "Descripción", "Monto", "Categoría")
        _set_header(movements, movement_headers)
        movements["C1"].alignment = Alignment(horizontal="center", vertical="center")

        for row_number, row in enumerate(transactions.itertuples(index=False), start=2):
            values = row._asdict()
            movement_date = _as_excel_date(values.get("fecha"))
            date_cell = movements.cell(row=row_number, column=1, value=movement_date)
            if movement_date is not None and isinstance(movement_date, date):
                date_cell.number_format = DATE_FORMAT

            description_cell = movements.cell(row=row_number, column=2, value=_safe_excel_text(values.get("descripcion")))
            description_cell.alignment = Alignment(vertical="top")

            amount_value = float(values.get("monto"))
            if not math.isfinite(amount_value):
                raise ExportError("Los montos del informe deben ser números finitos.")
            movements.cell(row=row_number, column=3, value=amount_value).number_format = MONEY_FORMAT
            movements.cell(row=row_number, column=4, value=_safe_excel_text(values.get("categoria"))).alignment = Alignment(vertical="top")
            if include_puc:
                puc_value = puc_reference(str(values.get("categoria")), puc_catalog)
                movements.cell(row=row_number, column=5, value=puc_value).alignment = Alignment(vertical="top", wrap_text=True)

        last_movement_row = max(2, len(transactions) + 1)
        movements.auto_filter.ref = f"A1:{'E' if include_puc else 'D'}{last_movement_row}"
        movements.freeze_panes = "A2"

        _set_header(summary_sheet, ("Categoría", "Total", "% sobre ingresos"))
        first_category_row = 2
        last_category_row = first_category_row + len(categories) - 1
        income_row = last_category_row + 2
        expenses_row = income_row + 1
        operating_net_row = expenses_row + 1
        statement_net_row = operating_net_row + 1
        non_operating_header_row = statement_net_row + 2
        non_operating_start_row = non_operating_header_row + 1
        non_operating_end_row = non_operating_start_row + len(NON_OPERATIONAL_CATEGORIES) - 1
        non_operating_total_row = non_operating_end_row + 1
        amount_range = f"Movimientos!$C$2:$C${last_movement_row}"
        category_range = f"Movimientos!$D$2:$D${last_movement_row}"

        def sum_category_formula(category: str) -> str:
            return f'=SUMIF({category_range},"{category}",{amount_range})'

        nonop_income_exclusions = "-".join(
            f'SUMIFS({amount_range},{category_range},"{category}",{amount_range},">0")'
            for category in NON_OPERATIONAL_CATEGORIES
        )
        nonop_expense_exclusions = "-".join(
            f'SUMIFS({amount_range},{category_range},"{category}",{amount_range},"<0")'
            for category in NON_OPERATIONAL_CATEGORIES
        )

        for offset, category in enumerate(categories):
            row_number = first_category_row + offset
            summary_sheet.cell(row=row_number, column=1, value=_safe_excel_text(category))
            summary_sheet.cell(
                row=row_number, column=2,
                value=f"=SUMIF({category_range},A{row_number},{amount_range})",
            ).number_format = MONEY_FORMAT
            summary_sheet.cell(row=row_number, column=3, value=f"=IF(B${income_row}=0,0,B{row_number}/B${income_row})").number_format = PERCENT_FORMAT

        totals = (
            (income_row, "Ingresos operativos", f'=SUMIF({amount_range},">0")-{nonop_income_exclusions}', "DFF3E5", "176B3A"),
            (expenses_row, "Gastos operativos", f'=SUMIF({amount_range},"<0")-{nonop_expense_exclusions}', "FCE7E5", "A83D38"),
            (operating_net_row, "Resultado operativo neto", f"=B{income_row}+B{expenses_row}", "E8E8FF", "3939A5"),
            (statement_net_row, "Flujo neto del extracto", f"=SUM({amount_range})", "DCEAF7", "1D4E89"),
        )
        for row_number, label, formula, fill_color, font_color in totals:
            label_cell = summary_sheet.cell(row=row_number, column=1, value=label)
            value_cell = summary_sheet.cell(row=row_number, column=2, value=formula)
            value_cell.number_format = MONEY_FORMAT
            percent_cell = summary_sheet.cell(
                row=row_number,
                column=3,
                value=f"=IF(B${income_row}=0,0,B{row_number}/B${income_row})",
            )
            percent_cell.number_format = PERCENT_FORMAT
            for cell in (label_cell, value_cell, percent_cell):
                cell.fill = PatternFill("solid", fgColor=fill_color)
                cell.font = Font(color=font_color, bold=True)

        summary_sheet.cell(row=non_operating_header_row, column=1, value="Movimientos no operativos (aportes y traslados internos)").font = Font(bold=True, color=BRAND_INDIGO)
        for row_number, category in enumerate(NON_OPERATIONAL_CATEGORIES, start=non_operating_start_row):
            summary_sheet.cell(row=row_number, column=1, value=category)
            summary_sheet.cell(row=row_number, column=2, value=sum_category_formula(category)).number_format = MONEY_FORMAT
        summary_sheet.cell(row=non_operating_total_row, column=1, value="Total movimientos no operativos").font = Font(bold=True)
        summary_sheet.cell(row=non_operating_total_row, column=2, value=f"=SUM(B{non_operating_start_row}:B{non_operating_end_row})").number_format = MONEY_FORMAT

        if include_puc:
            note_row = non_operating_total_row + 2
            summary_sheet.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=3)
            note = summary_sheet.cell(row=note_row, column=1, value=PUC_REFERENTIAL_NOTE)
            note.font = Font(italic=True, color="7C2D12")
            note.alignment = Alignment(wrap_text=True, vertical="top")
            summary_sheet.row_dimensions[note_row].height = 30

        _add_journal_worksheets(workbook, transactions, tax_configs, audit_context, puc_catalog)

        summary_sheet.freeze_panes = "A2"
        _auto_width(movements, minimum=12, maximum=60, margin=3)
        _auto_width(summary_sheet, minimum=14, maximum=60, margin=4)
        movements.column_dimensions["C"].width = _excel_money_width(transactions["monto"].tolist()) + 2
        numeric_amounts = pd.to_numeric(transactions["monto"], errors="coerce").fillna(0)
        summary_values = numeric_amounts.tolist() + [float(numeric_amounts.sum())]
        if "categoria" in transactions.columns:
            summary_values.extend(transactions.assign(_amount=numeric_amounts).groupby("categoria")["_amount"].sum().tolist())
        summary_values.extend([float(numeric_amounts.loc[numeric_amounts > 0].sum()), float(numeric_amounts.loc[numeric_amounts < 0].sum())])
        summary_sheet.column_dimensions["B"].width = max(summary_sheet.column_dimensions["B"].width, _excel_money_width(summary_values), 20)
        summary_sheet.column_dimensions["C"].width = max(summary_sheet.column_dimensions["C"].width, 20)
        workbook.calculation.fullCalcOnLoad = True
        workbook.calculation.forceFullCalc = True
        workbook.calculation.calcMode = "auto"

        buffer = BytesIO()
        poblar_resumen_referencia_banxi(workbook, transactions, puc_catalog)
        workbook.save(buffer)
        return buffer.getvalue()
    except ExportError:
        raise
    except Exception as exc:
        raise ExportError("No se pudo generar el informe Excel.") from exc

PUC_BANXI_REF = {
    "Ventas": ("4135", "Comercio al por mayor y al por menor"),
    "Otros ingresos": ("4210", "Ingresos financieros"),
    "Proveedores / Costo de venta": ("6135", "Costo de ventas comercio"),
    "Arriendo": ("5120", "Arrendamientos"),
    "Servicios públicos": ("5135", "Servicios"),
    "Gastos de oficina / Papelería": ("5195", "Diversos / Útiles y papelería"),
    "Nómina / Honorarios": ("5105", "Gastos de personal"),
    "Comisiones bancarias": ("530505", "Gastos bancarios"),
    "Impuestos": ("5115", "Impuestos"),
    "Transporte y mensajería": ("513550", "Transporte y fletes"),
    "Devoluciones / Anulaciones": ("4175", "Devoluciones en ventas"),
    "Otros gastos": ("5395", "Gastos diversos"),
    "Transferencia entre cuentas propias": ("1110", "Bancos / Traslado interno"),
    "Aporte de capital / Socio": ("3115", "Capital social"),
}

def puc_summary_amount(category: str, bank_amount: float) -> float:
    """Represent contra-revenue returns as a positive debit balance in the PUC view."""
    amount = float(bank_amount)
    return -amount if category == "Devoluciones / Anulaciones" else amount


def poblar_resumen_referencia_banxi(wb, df_mov, puc_catalog: dict | None = None):
    """Agrega una hoja Resumen_Valores con totales calculados para visores sin recálculo."""
    if df_mov is None or df_mov.empty:
        return
    df_mov = df_mov.rename(columns={"categoria": "Categoría", "monto": "Monto"})
    if "Categoría" not in df_mov.columns or "Monto" not in df_mov.columns:
        return
    if "Resumen_Valores" in wb.sheetnames:
        del wb["Resumen_Valores"]
    ws = wb.create_sheet(title="Resumen_Valores")
    ws.append(["Categoría", "PUC_Ref", "Total_COP", "Porcentaje_Ingresos"])
    ingresos = float(df_mov[df_mov["Monto"] > 0]["Monto"].sum())
    grp = df_mov.groupby("Categoría", as_index=False)["Monto"].sum()
    for _, row in grp.iterrows():
        cat = str(row["Categoría"])
        total = puc_summary_amount(cat, float(row["Monto"]))
        puc = puc_code(cat, puc_catalog) or PUC_BANXI_REF.get(cat, ("", ""))[0]
        pct = (total / ingresos) if ingresos else 0.0
        ws.append([cat, puc, total, pct])
