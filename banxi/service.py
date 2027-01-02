"""Use-case orchestration independent of Streamlit widgets."""

import re
import unicodedata
from collections.abc import MutableMapping
from typing import Any

import pandas as pd

from .categorization import categorize_transactions
from .config import BATCH_SIZE, CATEGORIES, GEMINI_TIMEOUT_SECONDS, MAX_CATEGORIZATION_ROWS, MAX_CLASSIFICATION_CACHE_ENTRIES, NON_OPERATIONAL_CATEGORIES
from .errors import CategorizationError
from .ingestion import read_transaction_file
from .validation import normalize_transactions, validate_transactions


def load_transactions(upload, filename: str) -> pd.DataFrame:
    return read_transaction_file(upload, filename)


def prepare_transactions(frame: pd.DataFrame, date_column, description_column, amount_column) -> pd.DataFrame:
    return normalize_transactions(frame, date_column, description_column, amount_column)


_LOCAL_CLASSIFICATION_RULES = (
    ("Impuestos / DIAN", re.compile(r"\b(?:dian|impuesto(?:s)?|iva|retefuente|reteica|retencion(?:es)?|renta|predial|gmf|4x1000|industria y comercio)\b"), "Impuestos"),
    ("Comisiones bancarias", re.compile(r"\b(?:comision(?:es)?|cuota de manejo|datafono|red(?:e)?ban|bold|adquirencia)\b"), "Comisiones bancarias"),
    ("Servicios públicos", re.compile(r"\b(?:epm|enel|codensa|vanti|gas natural|acueducto|energia|agua|luz|internet|servicio(?:s)? publico(?:s)?)\b"), "Servicios públicos"),
    ("Arriendo", re.compile(r"\b(?:arriendo|arrendamiento|canon de arrendamiento)\b"), "Arriendo"),
    ("Nómina / Honorarios", re.compile(r"\b(?:nomina|salario(?:s)?|payroll|honorario(?:s)?|eps|pension|arl|seguridad social|caja de compensacion)\b"), "Nómina / Honorarios"),
    ("Transporte / combustible", re.compile(r"\b(?:transporte|taxi|uber(?! eats)|cabify|indrive|peaje|parqueadero|combustible|gasolina|terpel|primax|diesel)\b"), "Transporte y mensajería"),
    ("Pauta digital", re.compile(r"\b(?:facebook ads|meta ads|instagram ads|google ads|tiktok ads|publicidad digital)\b"), "Otros gastos"),
    ("Suscripción SaaS/streaming", re.compile(r"\b(?:google workspace|canva|adobe|microsoft 365|zoom|slack|github|aws|dropbox|netflix|spotify|streaming|suscripcion)\b"), "Gastos de oficina / Papelería"),
    ("Comidas", re.compile(r"\b(?:restaurante|comida(?:s)?|almuerzo|cena|rappi|uber eats|domicilio)\b"), "Otros gastos"),
)


def normalize_description_for_cache(description: Any) -> str:
    """Normalize merchant text and remove variable invoice/reference identifiers."""
    text = unicodedata.normalize("NFKD", str(description or ""))
    text = text.encode("ascii", "ignore").decode("ascii").casefold()
    text = re.sub(
        r"\b(factura|referencia|ref|operacion|transaccion|autorizacion|comprobante|consecutivo|radicado|pedido|orden|ticket|guia|recibo|cuenta|nit|cedula|cc|id)\b\s*(?:n(?:o|um)?\.?\s*)?[#:\-]?\s*[a-z0-9.\-/]*\d[a-z0-9.\-/]*",
        r"\1 [ref]",
        text,
    )
    text = re.sub(r"(?<!\w)\d(?:[\d.\-/ ]*\d){2,}(?!\w)", " [ref] ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def classification_cache_key(description: Any, selected_modes: tuple[str, ...] | list[str] | None = None) -> str:
    normalized = normalize_description_for_cache(description)
    mode_scope = ",".join(sorted(set(selected_modes or [])))
    return f"{mode_scope}::{normalized}" if mode_scope else normalized


def classify_by_local_rule(description: Any, amount: float | None = None) -> tuple[str | None, str | None]:
    normalized = normalize_description_for_cache(description)
    if amount is not None and float(amount) > 0 and re.search(r"\bdatafono\b", normalized):
        return "Ventas", "Venta POS / datáfono positiva"
    for rule_name, pattern, category in _LOCAL_CLASSIFICATION_RULES:
        if pattern.search(normalized):
            return category, rule_name
    return None, None


def categorize(
    frame: pd.DataFrame,
    api_key: str | None,
    *,
    cache: MutableMapping[str, str] | None = None,
    client=None,
    batch_size: int = BATCH_SIZE,
    timeout_seconds: float = GEMINI_TIMEOUT_SECONDS,
    progress_callback=None,
    mask_sensitive: bool = True,
    selected_modes: tuple[str, ...] | list[str] | None = None,
    allow_gemini: bool = True,
    fallback_category: str = "Otros gastos",
) -> pd.DataFrame:
    """Resolve rows through local rules, normalized cache, Gemini, then fallback."""
    validate_transactions(frame)
    if fallback_category not in CATEGORIES:
        raise ValueError("La categoría de respaldo debe existir en CATEGORIES.")
    active_cache: MutableMapping[str, str] = cache if cache is not None else {}
    result = frame.copy()
    categories: list[str | None] = [None] * len(result)
    indices_by_key: dict[str, list[int]] = {}
    first_row_by_key: dict[str, int] = {}
    counts = {"Regla": 0, "Caché": 0, "Gemini": 0, "Fallback": 0}
    local_rule_counts: dict[str, int] = {}

    for position, (_, row) in enumerate(result.iterrows()):
        description = row["descripcion"]
        category, rule_name = classify_by_local_rule(description, float(row["monto"]))
        if category is not None:
            categories[position] = category
            counts["Regla"] += 1
            if rule_name:
                local_rule_counts[rule_name] = local_rule_counts.get(rule_name, 0) + 1
            continue
        key = classification_cache_key(description, selected_modes)
        indices_by_key.setdefault(key, []).append(position)
        first_row_by_key.setdefault(key, position)
        cached = active_cache.get(key)
        if cached in CATEGORIES:
            categories[position] = cached
            counts["Caché"] += 1

    unknown_keys = [key for key in first_row_by_key if any(categories[i] is None for i in indices_by_key[key])]
    gemini_categories: dict[str, str] = {}
    fallback_reason = None
    successful_batches = 0

    if unknown_keys and not allow_gemini:
        fallback_reason = "not_requested"

    if unknown_keys and allow_gemini:
        try:
            for group_start in range(0, len(unknown_keys), MAX_CATEGORIZATION_ROWS):
                group_keys = unknown_keys[group_start:group_start + MAX_CATEGORIZATION_ROWS]
                rows = []
                for key in group_keys:
                    position = first_row_by_key[key]
                    row = result.iloc[position]
                    rows.append({"fecha": row["fecha"], "descripcion": row["descripcion"], "monto": row["monto"]})
                unique_pending = pd.DataFrame(rows)

                def record_batch(start: int, batch_categories: list[str]) -> None:
                    nonlocal successful_batches
                    successful_batches += 1
                    for offset, category in enumerate(batch_categories):
                        key = group_keys[start + offset]
                        gemini_categories[key] = category if category in CATEGORIES else fallback_category
                        active_cache[key] = gemini_categories[key]
                        if len(active_cache) > MAX_CLASSIFICATION_CACHE_ENTRIES:
                            try:
                                del active_cache[next(iter(active_cache))]
                            except StopIteration:
                                pass

                def report_group_progress(value: float) -> None:
                    if progress_callback:
                        progress_callback(min((group_start + value * len(group_keys)) / len(unknown_keys), 1.0))

                categorized_unique = categorize_transactions(
                    unique_pending,
                    api_key or "",
                    client=client,
                    batch_size=batch_size,
                    timeout_seconds=timeout_seconds,
                    progress_callback=report_group_progress,
                    mask_sensitive=mask_sensitive,
                    selected_modes=selected_modes,
                    batch_result_callback=record_batch,
                )
                for key, category in zip(group_keys, categorized_unique):
                    gemini_categories.setdefault(key, category if category in CATEGORIES else fallback_category)
        except CategorizationError as exc:
            fallback_reason = exc.kind
        except Exception:
            fallback_reason = "provider"

    for key in unknown_keys:
        category = gemini_categories.get(key)
        if category is None:
            category = fallback_category
            counts["Fallback"] += len(indices_by_key[key])
        else:
            counts["Gemini"] += len(indices_by_key[key])
        for position in indices_by_key[key]:
            if categories[position] is None:
                categories[position] = category

    result["categoria"] = [category or fallback_category for category in categories]
    result.attrs["classification_audit"] = {
        **counts,
        "reglas_locales": local_rule_counts,
        "lotes_gemini_completados": successful_batches,
        "motivo_fallback": fallback_reason,
    }
    if progress_callback:
        progress_callback(1.0)
    return result


def summarize_transactions(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.groupby("categoria", as_index=False)["monto"].sum()


def summarize_financial_flows(frame: pd.DataFrame) -> dict[str, object]:
    """Summarize operational KPIs separately from total bank statement flow."""
    if frame.empty:
        return {
            "operating_income": 0.0, "operating_expenses": 0.0,
            "operating_net": 0.0, "statement_net": 0.0,
            "non_operating": pd.Series(dtype=float), "non_operating_net": 0.0,
        }
    amounts = pd.to_numeric(frame["monto"], errors="coerce").fillna(0.0)
    non_operating_mask = frame["categoria"].isin(NON_OPERATIONAL_CATEGORIES)
    operating_amounts = amounts.loc[~non_operating_mask]
    non_operating = frame.loc[non_operating_mask].assign(_monto=amounts.loc[non_operating_mask]).groupby("categoria")["_monto"].sum()
    operating_income = float(operating_amounts.loc[operating_amounts > 0].sum())
    operating_expenses = float(operating_amounts.loc[operating_amounts < 0].sum())
    return {
        "operating_income": operating_income,
        "operating_expenses": operating_expenses,
        "operating_net": operating_income + operating_expenses,
        "statement_net": float(amounts.sum()),
        "non_operating": non_operating,
        "non_operating_net": float(non_operating.sum()),
    }


def format_cop(value) -> str:
    """Format an exact numeric amount with Colombian grouping and decimal marks."""
    if pd.isna(value):
        return "—"
    number = float(value)
    sign = "-" if number < 0 else ""
    localized = f"{abs(number):,.2f}".replace(",", "\0").replace(".", ",").replace("\0", ".")
    return f"{sign}$ {localized}"


def format_date(value) -> str:
    """Render transaction dates without a midnight time component."""
    if pd.isna(value):
        return "—"
    timestamp = pd.to_datetime(value, errors="coerce")
    return "—" if pd.isna(timestamp) else timestamp.strftime("%Y-%m-%d")


def find_transaction_anomalies(frame: pd.DataFrame) -> list[dict[str, object]]:
    """Flag description/sign combinations that may need manual review."""
    anomalies = []
    for index, row in frame.iterrows():
        description = unicodedata.normalize("NFKD", str(row.get("descripcion", "")))
        description = description.encode("ascii", "ignore").decode("ascii").casefold()
        amount = float(row.get("monto", 0))
        reason = None
        if amount < 0 and re.search(r"\b(?:ventas?|pago de cliente|pago cliente)\b", description):
            reason = "La descripción sugiere un ingreso, pero el monto es negativo."
        elif amount > 0 and re.search(r"\b(?:compra|compras|pago de energia|pago de luz)\b", description):
            reason = "La descripción sugiere un gasto, pero el monto es positivo."
        if reason:
            anomalies.append({
                "fila": int(index) + 1 if isinstance(index, (int, float)) else index,
                "descripcion": str(row.get("descripcion", "")),
                "monto": amount,
                "motivo": reason,
            })
    return anomalies


def find_possible_duplicates(frame: pd.DataFrame) -> list[dict[str, object]]:
    """Return duplicate transaction groups for a soft review warning."""
    required = {"fecha", "descripcion", "monto"}
    if not required.issubset(frame.columns):
        return []
    normalized = frame[["fecha", "descripcion", "monto"]].copy()
    normalized["fecha"] = pd.to_datetime(normalized["fecha"], errors="coerce").dt.normalize()
    normalized["descripcion"] = normalized["descripcion"].fillna("").astype(str).str.strip().str.casefold()
    normalized["monto"] = pd.to_numeric(normalized["monto"], errors="coerce")
    duplicate_mask = normalized.duplicated(["fecha", "descripcion", "monto"], keep=False)
    return [
        {"fila": int(index) + 1, "descripcion": str(frame.at[index, "descripcion"]), "monto": float(frame.at[index, "monto"])}
        for index in frame.index[duplicate_mask]
    ]


def find_special_review_flags(frame: pd.DataFrame) -> list[dict[str, object]]:
    """Flag digital ads, subscriptions and meal descriptions for human review."""
    patterns = (
        ("Pauta digital", r"facebook ads|meta ads|instagram ads|google ads|tiktok ads|publicidad digital"),
        ("Suscripción SaaS/streaming", r"netflix|google workspace|canva|adobe|spotify|streaming|suscripci[oó]n|microsoft 365"),
        ("Comidas", r"restaurante|comidas?|almuerzo|cena|rappi|uber eats|domicilio"),
    )
    flags = []
    for index, row in frame.iterrows():
        description = unicodedata.normalize("NFKD", str(row.get("descripcion", "")))
        description = description.encode("ascii", "ignore").decode("ascii").casefold()
        for rule_name, pattern in patterns:
            if re.search(pattern, description):
                flags.append({
                    "fila": int(index) + 1 if isinstance(index, (int, float)) else index,
                    "descripcion": str(row.get("descripcion", "")),
                    "monto": float(row.get("monto", 0)),
                    "regla": rule_name,
                    "aviso": "Revisión contable requerida; posible no deducible. Validar factura, relación con la actividad y soportes.",
                })
                break
    return flags
