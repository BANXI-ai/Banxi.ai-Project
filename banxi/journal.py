"""Manual, review-first tax calculations and balanced journal construction."""

import math
from typing import Any

import pandas as pd

from .config import PUC_REFERENTIAL
from .errors import ValidationError
from .puc import puc_reference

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
    puc_catalog: dict[str, Any] | None = None,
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
        account_reference = puc_reference(category, puc_catalog)
        if account_reference != PUC_REFERENTIAL.get(category, "Sin referencia"):
            counterpart += f" (PUC: {account_reference})"
        elif account_reference != "Sin referencia":
            counterpart += f" (PUC ref.: {account_reference})"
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


def build_technical_audit(
    entries: list[dict[str, Any]], audit_context: dict[str, Any] | None = None
) -> list[tuple[str, str | float | int]]:
    """Build an additive, human-readable audit block for the support worksheet."""
    context = audit_context or {}
    debit_total = sum(
        float(line["Débito"]) for entry in entries for line in entry["lineas"]
    )
    credit_total = sum(
        float(line["Crédito"]) for entry in entries for line in entry["lineas"]
    )
    balanced_count = sum(
        round(sum(float(line["Débito"]) for line in entry["lineas"]), 2)
        == round(sum(float(line["Crédito"]) for line in entry["lineas"]), 2)
        for entry in entries
    )
    applied_rules = sorted({
        f"{tax['tax_name']} {tax['rate_percent']:g}% {tax['mode']} (base ${tax['base_cop']:,.2f})"
        for entry in entries for tax in entry["impuestos"]
    })
    warnings = [str(item) for item in context.get("warnings", []) if str(item).strip()]
    profile = context.get("tax_profile") or {}
    review_counts = context.get("review_rule_counts") or {}
    review_summary = "; ".join(f"{name}: {count}" for name, count in sorted(review_counts.items()))
    classification = context.get("classification") or {}
    local_rules = classification.get("reglas_locales") or {}
    local_rule_summary = "; ".join(
        f"{name}: {int(count)}" for name, count in sorted(local_rules.items())
    )
    reconciliation = context.get("reconciliation") or {}
    reconciliation_rules = str(reconciliation.get("reglas") or "No se ejecutó conciliación contra auxiliar.")
    return [
        ("AUDITORÍA BANXI", "Trazabilidad y revisión humana"),
        ("Modos seleccionados", ", ".join(context.get("selected_modes", [])) or "Ninguno"),
        ("Archivo demo", "Sí; datos ficticios en memoria" if context.get("is_demo") else "No"),
        ("Tamaño de archivo (MiB)", float(context.get("file_size_mib", 0.0))),
        ("Umbral recomendado (MiB)", float(context.get("recommended_upload_mib", 15.0))),
        ("Lote requerido por tamaño", "Sí" if context.get("batch_required") else "No"),
        ("Aceptación de procesamiento por lotes", "Sí" if context.get("batch_accepted") else "No"),
        ("Catálogo PUC empresa", str(context.get("puc_company", "Referencias BANXI"))),
        ("Reglas tributarias aplicadas", "; ".join(applied_rules) or "Ninguna regla manual activa"),
        ("Reglas locales de clasificación", local_rule_summary or "Sin coincidencias locales registradas."),
        ("Filas resueltas por regla", int(classification.get("Regla", 0))),
        ("Filas resueltas por caché", int(classification.get("Caché", 0))),
        ("Filas resueltas por Gemini", int(classification.get("Gemini", 0))),
        ("Filas de respaldo", int(classification.get("Fallback", 0))),
        ("Filas clasificadas", sum(int(classification.get(name, 0)) for name in ("Regla", "Caché", "Gemini", "Fallback"))),
        ("Lotes Gemini completados", int(classification.get("lotes_gemini_completados", 0))),
        ("Motivo de respaldo", str(classification.get("motivo_fallback") or "N/A")),
        ("Perfil tributario", str(profile.get("nombre", "No seleccionado"))),
        ("Municipio del perfil", str(profile.get("municipio", "Por definir"))),
        ("Régimen del perfil", str(profile.get("regimen", "Por confirmar"))),
        ("Revisión contable / posible no deducible", review_summary or "Sin alertas detectadas por estas reglas descriptivas."),
        ("Asientos propuestos", len(entries)),
        ("Asientos balanceados", balanced_count),
        ("Débitos propuestos COP", round(debit_total, 2)),
        ("Créditos propuestos COP", round(credit_total, 2)),
        ("Diferencia partida doble COP", round(debit_total - credit_total, 2)),
        ("Resumen partida doble", "Cuadra" if round(debit_total, 2) == round(credit_total, 2) else "Diferencia: revisar"),
        ("Reglas de conciliación", reconciliation_rules),
        ("Resultado de conciliación", str(reconciliation.get("resultado") or "No ejecutada")),
        ("Movimientos conciliados", int(reconciliation.get("conciliados", 0))),
        ("Conciliaciones exactas", int(reconciliation.get("exactos", 0))),
        ("Conciliaciones asistidas · requieren revisión", int(reconciliation.get("asistidos", 0))),
        ("Solo en banco", int(reconciliation.get("solo_en_banco", 0))),
        ("Solo en libros", int(reconciliation.get("solo_en_libros", 0))),
        ("Modo de tolerancia de monto", str(reconciliation.get("modo_monto") or "No configurado")),
        ("Tolerancia de monto aplicada", float(reconciliation.get("tolerancia_monto", 0.0))),
        ("Tolerancia de fecha aplicada (días)", int(reconciliation.get("tolerancia_dias", 0))),
        ("Diferencia banco menos libros COP", float(reconciliation.get("diferencia_cop", 0.0))),
        ("Revisión humana", "OBLIGATORIA antes de contabilizar o declarar."),
        ("Advertencias de calidad", " | ".join(warnings) or "Ninguna detectada por los controles disponibles."),
    ]
