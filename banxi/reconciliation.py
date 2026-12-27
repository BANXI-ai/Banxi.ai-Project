"""In-memory one-to-one bank-to-ledger transaction reconciliation."""

import math

import pandas as pd

from .errors import ValidationError

REQUIRED_COLUMNS = {"fecha", "descripcion", "monto"}


def _normalized_rows(frame: pd.DataFrame, label: str) -> list[dict]:
    if not isinstance(frame, pd.DataFrame) or not REQUIRED_COLUMNS.issubset(frame.columns):
        raise ValidationError(f"{label} debe incluir fecha, descripcion y monto.")
    rows = []
    for index, row in frame.iterrows():
        date_value = pd.to_datetime(row["fecha"], errors="coerce")
        try:
            amount = float(row["monto"])
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"{label} contiene un monto no válido.") from exc
        if pd.isna(date_value) or not math.isfinite(amount):
            raise ValidationError(f"{label} contiene una fecha o monto no válido.")
        rows.append({
            "index": index,
            "fecha": date_value.normalize(),
            "descripcion": "" if pd.isna(row["descripcion"]) else str(row["descripcion"]),
            "monto": amount,
        })
    return rows


def reconcile_transactions(
    bank_transactions: pd.DataFrame,
    ledger_transactions: pd.DataFrame,
    *,
    amount_tolerance: float = 0.01,
) -> dict[str, object]:
    """Match by same calendar date and amount within tolerance, consuming each row once."""
    try:
        tolerance = float(amount_tolerance)
    except (TypeError, ValueError) as exc:
        raise ValidationError("La tolerancia de conciliación debe ser numérica.") from exc
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValidationError("La tolerancia de conciliación debe ser finita y no negativa.")

    bank_rows = _normalized_rows(bank_transactions, "El extracto bancario")
    ledger_rows = _normalized_rows(ledger_transactions, "El auxiliar contable")
    unmatched_ledger = set(range(len(ledger_rows)))
    matched_rows = []
    bank_only = []

    for bank in bank_rows:
        candidates = [
            ledger_position for ledger_position in unmatched_ledger
            if ledger_rows[ledger_position]["fecha"] == bank["fecha"]
            and abs(ledger_rows[ledger_position]["monto"] - bank["monto"]) <= tolerance
        ]
        if not candidates:
            bank_only.append({
                "Fecha": bank["fecha"].date(),
                "Descripción": bank["descripcion"],
                "Monto_COP": bank["monto"],
                "Fila_Banco": bank["index"],
            })
            continue
        ledger_position = min(
            candidates,
            key=lambda position: (abs(ledger_rows[position]["monto"] - bank["monto"]), position),
        )
        unmatched_ledger.remove(ledger_position)
        ledger = ledger_rows[ledger_position]
        matched_rows.append({
            "Fecha": bank["fecha"].date(),
            "Descripción_Banco": bank["descripcion"],
            "Monto_Banco_COP": bank["monto"],
            "Descripción_Libros": ledger["descripcion"],
            "Monto_Libros_COP": ledger["monto"],
            "Diferencia_COP": round(bank["monto"] - ledger["monto"], 2),
            "Fila_Banco": bank["index"],
            "Fila_Libros": ledger["index"],
        })

    books_only = [
        {
            "Fecha": ledger_rows[position]["fecha"].date(),
            "Descripción": ledger_rows[position]["descripcion"],
            "Monto_COP": ledger_rows[position]["monto"],
            "Fila_Libros": ledger_rows[position]["index"],
        }
        for position in sorted(unmatched_ledger)
    ]
    bank_net = round(sum(row["monto"] for row in bank_rows), 2)
    ledger_net = round(sum(row["monto"] for row in ledger_rows), 2)
    difference = round(bank_net - ledger_net, 2)
    bank_only_net = round(sum(row["Monto_COP"] for row in bank_only), 2)
    books_only_net = round(sum(row["Monto_COP"] for row in books_only), 2)
    bridge = {
        "Movimiento_neto_banco_COP": bank_net,
        "Movimiento_neto_libros_COP": ledger_net,
        "Diferencia_banco_menos_libros_COP": difference,
        "Pendiente_solo_banco_COP": bank_only_net,
        "Pendiente_solo_libros_COP": books_only_net,
        "Diferencia_explicada_por_no_conciliados_COP": round(bank_only_net - books_only_net, 2),
        "Cuadra": abs(difference) <= tolerance,
    }
    return {
        "conciliados": pd.DataFrame(matched_rows),
        "solo_en_banco": pd.DataFrame(bank_only),
        "solo_en_libros": pd.DataFrame(books_only),
        "puente_saldos": bridge,
    }
