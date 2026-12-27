"""Manual, review-first tax calculations and balanced journal construction."""

import math
from typing import Any

import pandas as pd

from .config import PUC_REFERENTIAL
from .errors import ValidationError

TAX_TYPES = ("IVA", "Retefuente", "ReteICA")
TAX_MODES = ("Incluido", "Adicional")
REVIEW_STATUS = "Pendiente de revisión"


def calculate_tax(base_cop: float, rate_percent: float, mode: str) -> dict[str, float | str]:
    """Calculate a manually configured tax without inferring rates or tax rules."""
    try:
        base = float(base_cop)
        rate = float(rate_percent)
    except (TypeError, ValueError) as exc:
        raise ValidationError("La base y la tarifa del impuesto deben ser numéricas.") from exc
    if not math.isfinite(base) or base < 0:
        raise ValidationError("La base del impuesto debe ser finita y no negativa.")
    if not math.isfinite(rate) or not 0 <= rate <= 100:
        raise ValidationError("La tarifa del impuesto debe estar entre 0 y 100 %.")
    normalized_mode = str(mode).strip().casefold()
    if normalized_mode == "incluido":
        tax_amount = base * rate / (100 + rate) if rate else 0.0
        taxable_base = base - tax_amount
        mode_label = "Incluido"
    elif normalized_mode == "adicional":
        tax_amount = base * rate / 100
        taxable_base = base
        mode_label = "Adicional"
    else:
        raise ValidationError("El modo del impuesto debe ser Incluido o Adicional.")
    return {
        "base_cop": round(base, 2),
        "rate_percent": rate,
        "taxable_base_cop": round(taxable_base, 2),
        "tax_amount_cop": round(tax_amount, 2),
        "mode": mode_label,
    }


def _active_tax_settings(settings: dict[str, Any], amount: float) -> list[dict[str, Any]]:
    taxes: list[dict[str, Any]] = []
    for tax_name in TAX_TYPES:
        config = settings.get(tax_name, {})
        if not isinstance(config, dict) or not config.get("active", False):
            continue
        configured_base = float(config.get("base_cop", 0) or 0)
        base = configured_base if configured_base > 0 else abs(amount)
        calculated = calculate_tax(base, config.get("rate_percent", 0), config.get("mode", "Adicional"))
        taxes.append({"tax_name": tax_name, **calculated})
    return taxes


def build_journal_entries(
    transactions: pd.DataFrame,
    tax_configs: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Create balanced, manually reviewable entries for normalized BANXI movements.

    Tax configuration keys are ``category:<category>`` or ``row:<zero-based index>``.
    A row configuration takes precedence over the category configuration.
    A zero configured base means use the absolute transaction amount.
    """
    required = {"fecha", "descripcion", "monto", "categoria"}
    if not required.issubset(transactions.columns):
        raise ValidationError("Los asientos requieren fecha, descripción, monto y categoría.")
    settings_by_scope = tax_configs or {}
    entries: list[dict[str, Any]] = []
    for position, (index, row) in enumerate(transactions.iterrows(), start=1):
        amount = float(row["monto"])
        if not math.isfinite(amount):
            raise ValidationError("Los montos del diario deben ser finitos.")
        category = str(row["categoria"])
        configured = settings_by_scope.get(f"row:{index}")
        if configured is None:
            configured = settings_by_scope.get(f"category:{category}", {})
        if not isinstance(configured, dict):
            configured = {}

        counterpart = f"Contrapartida — {category}"
        puc_reference = PUC_REFERENTIAL.get(category)
        if puc_reference:
            counterpart += f" (PUC ref.: {puc_reference})"
        bank_account = "Banco — validar cuenta contable"
        lines: list[dict[str, Any]] = []
        magnitude = abs(amount)
        if amount > 0:
            lines.extend((
                {"Cuenta": bank_account, "Descripción": str(row["descripcion"]), "Débito": magnitude, "Crédito": 0.0},
                {"Cuenta": counterpart, "Descripción": str(row["descripcion"]), "Débito": 0.0, "Crédito": magnitude},
            ))
        elif amount < 0:
            lines.extend((
                {"Cuenta": counterpart, "Descripción": str(row["descripcion"]), "Débito": magnitude, "Crédito": 0.0},
                {"Cuenta": bank_account, "Descripción": str(row["descripcion"]), "Débito": 0.0, "Crédito": magnitude},
            ))

        taxes = _active_tax_settings(configured, amount)
        for tax in taxes:
            tax_name = tax["tax_name"]
            tax_amount = float(tax["tax_amount_cop"])
            if tax_amount <= 0:
                continue
            tax_account = f"{tax_name} — validar cuenta y tratamiento"
            if tax["mode"] == "Incluido":
                if amount >= 0:
                    lines.extend((
                        {"Cuenta": counterpart, "Descripción": f"Reclasificación {tax_name} incluido", "Débito": tax_amount, "Crédito": 0.0},
                        {"Cuenta": tax_account, "Descripción": f"{tax_name} incluido", "Débito": 0.0, "Crédito": tax_amount},
                    ))
                else:
                    lines.extend((
                        {"Cuenta": tax_account, "Descripción": f"{tax_name} incluido", "Débito": tax_amount, "Crédito": 0.0},
                        {"Cuenta": counterpart, "Descripción": f"Reclasificación {tax_name} incluido", "Débito": 0.0, "Crédito": tax_amount},
                    ))
            elif amount >= 0:
                lines.extend((
                    {"Cuenta": f"Impuesto adicional por cobrar — {tax_name}", "Descripción": f"{tax_name} adicional", "Débito": tax_amount, "Crédito": 0.0},
                    {"Cuenta": tax_account, "Descripción": f"{tax_name} adicional", "Débito": 0.0, "Crédito": tax_amount},
                ))
            else:
                lines.extend((
                    {"Cuenta": f"Impuesto descontable — {tax_name}", "Descripción": f"{tax_name} adicional", "Débito": tax_amount, "Crédito": 0.0},
                    {"Cuenta": f"Impuesto por pagar — {tax_name}", "Descripción": f"{tax_name} adicional", "Débito": 0.0, "Crédito": tax_amount},
                ))

        try:
            movement_date = pd.to_datetime(row["fecha"], errors="raise").date()
        except (TypeError, ValueError) as exc:
            raise ValidationError("Hay una fecha no válida para generar el diario.") from exc
        tax_summary = " · ".join(
            f"{tax['tax_name']} {tax['rate_percent']:g}% ({tax['mode']}; base ${tax['base_cop']:,.2f})"
            for tax in taxes
        ) or "Sin impuesto activado"
        entries.append({
            "asiento_id": f"BANXI-{position:06d}",
            "fecha": movement_date,
            "tercero": str(row["descripcion"]),
            "impuestos_tarifas": tax_summary,
            "estado_revision": REVIEW_STATUS,
            "movimiento_id": str(index),
            "categoria": category,
            "monto_banco": amount,
            "impuestos": taxes,
            "lineas": lines,
        })
    return entries


def build_technical_support(entries: list[dict[str, Any]]) -> pd.DataFrame:
    """Return a transparent row-level support table for manual tax decisions."""
    rows = []
    for entry in entries:
        taxes = entry["impuestos"] or [None]
        for tax in taxes:
            rows.append({
                "Asiento_ID": entry["asiento_id"],
                "Movimiento_ID": entry["movimiento_id"],
                "Fecha": entry["fecha"],
                "Categoría": entry["categoria"],
                "Monto_Banco_COP": entry["monto_banco"],
                "Impuesto": tax["tax_name"] if tax else "Sin impuesto activado",
                "Tarifa_pct": tax["rate_percent"] if tax else None,
                "Base_COP": tax["base_cop"] if tax else None,
                "Modo": tax["mode"] if tax else "—",
                "Valor_Impuesto_COP": tax["tax_amount_cop"] if tax else 0.0,
                "Estado_Revision": entry["estado_revision"],
            })
    columns = (
        "Asiento_ID", "Movimiento_ID", "Fecha", "Categoría", "Monto_Banco_COP",
        "Impuesto", "Tarifa_pct", "Base_COP", "Modo", "Valor_Impuesto_COP", "Estado_Revision",
    )
    return pd.DataFrame(rows, columns=columns)
