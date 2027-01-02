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
    amount_tolerance_mode: str = "absolute",
    date_tolerance_days: int = 0,
) -> dict[str, object]:
    """Match rows one to one, preferring exact matches over tolerance-assisted matches."""
    try:
        tolerance = float(amount_tolerance)
    except (TypeError, ValueError) as exc:
        raise ValidationError("La tolerancia de conciliación debe ser numérica.") from exc
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValidationError("La tolerancia de conciliación debe ser finita y no negativa.")
    mode = str(amount_tolerance_mode).strip().casefold()
    if mode not in {"absolute", "percent"}:
        raise ValidationError("El tipo de tolerancia debe ser absoluto o porcentual.")
    if isinstance(date_tolerance_days, bool) or not isinstance(date_tolerance_days, int) or date_tolerance_days < 0:
        raise ValidationError("La tolerancia de días debe ser un entero no negativo.")

    bank_rows = _normalized_rows(bank_transactions, "El extracto bancario")
    ledger_rows = _normalized_rows(ledger_transactions, "El auxiliar contable")
    unmatched_ledger = set(range(len(ledger_rows)))
    matched_rows = []
    bank_only = []

    exact_count = 0
    assisted_count = 0
    for bank in bank_rows:
        candidates = []
        for ledger_position in unmatched_ledger:
            ledger = ledger_rows[ledger_position]
            day_difference = abs((ledger["fecha"] - bank["fecha"]).days)
            amount_difference = abs(ledger["monto"] - bank["monto"])
            if mode == "absolute":
                allowed_difference = tolerance
            else:
                allowed_difference = max(abs(bank["monto"]), abs(ledger["monto"])) * tolerance / 100.0
            if day_difference <= date_tolerance_days and amount_difference <= allowed_difference:
                is_exact = day_difference == 0 and round(amount_difference, 2) == 0
                candidates.append((ledger_position, is_exact, amount_difference, day_difference))
        if not candidates:
            bank_only.append({
                "Fecha": bank["fecha"].date(),
                "Descripción": bank["descripcion"],
                "Monto_COP": bank["monto"],
                "Fila_Banco": bank["index"],
            })
            continue
        ledger_position, is_exact, amount_difference, day_difference = min(
            candidates,
            key=lambda candidate: (
                not candidate[1], candidate[2], candidate[3], candidate[0]
            ),
        )
        unmatched_ledger.remove(ledger_position)
        ledger = ledger_rows[ledger_position]
        method = "Exacta" if is_exact else "Asistida por tolerancia"
        if is_exact:
            exact_count += 1
        else:
            assisted_count += 1
        matched_rows.append({
            "Fecha": bank["fecha"].date(),
            "Descripción_Banco": bank["descripcion"],
            "Monto_Banco_COP": bank["monto"],
            "Descripción_Libros": ledger["descripcion"],
            "Monto_Libros_COP": ledger["monto"],
            "Diferencia_COP": round(bank["monto"] - ledger["monto"], 2),
            "Diferencia_días": day_difference,
            "Método": method,
            "Estado": "Conciliado exacto" if is_exact else "Asistido · requiere revisión",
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
    bridge_tolerance = (
        tolerance if mode == "absolute"
        else max(abs(bank_net), abs(ledger_net)) * tolerance / 100.0
    )
    bridge = {
        "Movimiento_neto_banco_COP": bank_net,
        "Movimiento_neto_libros_COP": ledger_net,
        "Diferencia_banco_menos_libros_COP": difference,
        "Pendiente_solo_banco_COP": bank_only_net,
        "Pendiente_solo_libros_COP": books_only_net,
        "Diferencia_explicada_por_no_conciliados_COP": round(bank_only_net - books_only_net, 2),
        "Cuadra": abs(difference) <= bridge_tolerance,
    }
    return {
        "conciliados": pd.DataFrame(matched_rows),
        "solo_en_banco": pd.DataFrame(bank_only),
        "solo_en_libros": pd.DataFrame(books_only),
        "puente_saldos": bridge,
        "resumen": {
            "conciliados": len(matched_rows),
            "exactos": exact_count,
            "asistidos": assisted_count,
            "solo_en_banco": len(bank_only),
            "solo_en_libros": len(books_only),
            "amount_tolerance": tolerance,
            "amount_tolerance_mode": mode,
            "date_tolerance_days": date_tolerance_days,
        },
    }
