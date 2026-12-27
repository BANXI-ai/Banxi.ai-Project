"""Input validation and conversion to BANXI's transaction schema."""

import pandas as pd
import re

from .errors import ValidationError

TRANSACTION_COLUMNS = ("fecha", "descripcion", "monto")


def _parse_date(value):
    """Parse ISO dates as year-first and other human-entered dates day-first."""
    text = str(value).strip()
    iso_year_first = bool(re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:$|[T\s])", text))
    if re.match(r"^\d{1,2}-\d{1,2}-\d{4}$", text):
        return pd.to_datetime(text, format="%d-%m-%Y", errors="coerce")
    if re.match(r"^\d{4}/\d{1,2}/\d{1,2}$", text):
        return pd.to_datetime(text, format="%Y/%m/%d", errors="coerce")
    if re.match(r"^\d{1,2}/\d{1,2}/\d{4}$", text):
        return pd.to_datetime(text, format="%d/%m/%Y", errors="coerce")
    return pd.to_datetime(value, errors="coerce", dayfirst=not iso_year_first)


def _parse_amount(value):
    """Parse numeric values and common COP/US-style grouped amounts."""
    if not isinstance(value, str):
        return pd.to_numeric(value, errors="coerce")
    text = value.strip().replace("\u00a0", "").replace("\u202f", "")
    text = re.sub(r"(?i)cop", "", text).replace("$", "")
    text = re.sub(r"\s+", "", text)
    if not text:
        return float("nan")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    if text.endswith("-"):
        negative = True
        text = text[:-1]
    if text.startswith("-"):
        negative = True
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]
    if not re.fullmatch(r"[+-]?[\d.,]+", text):
        return float("nan")

    def valid_grouping(integer_part: str, separator: str) -> bool:
        unsigned = integer_part.lstrip("+-")
        groups = unsigned.split(separator)
        return (
            len(groups) > 1
            and 1 <= len(groups[0]) <= 3
            and groups[0].isdigit()
            and all(group.isdigit() and len(group) == 3 for group in groups[1:])
        )

    if "." in text and "," in text:
        if text.rfind(",") > text.rfind("."):
            integer, fraction = text.rsplit(",", 1)
            if not fraction.isdigit() or not valid_grouping(integer, "."):
                return float("nan")
            text = integer.replace(".", "") + "." + fraction
        else:
            integer, fraction = text.rsplit(".", 1)
            if not fraction.isdigit() or not valid_grouping(integer, ","):
                return float("nan")
            text = integer.replace(",", "") + "." + fraction
    elif "," in text:
        whole, fraction = text.rsplit(",", 1)
        if text.count(",") > 1:
            if not valid_grouping(text, ","):
                return float("nan")
            text = text.replace(",", "")
        elif len(fraction) == 3 and 1 <= len(whole.lstrip("+-")) <= 3:
            text = whole + fraction
        else:
            text = whole + "." + fraction
    elif "." in text:
        whole, fraction = text.rsplit(".", 1)
        if text.count(".") > 1:
            if not valid_grouping(text, "."):
                return float("nan")
            text = text.replace(".", "")
        elif len(fraction) == 3 and 1 <= len(whole.lstrip("+-")) <= 3:
            text = text.replace(".", "")
        else:
            text = whole + "." + fraction

    try:
        parsed = float(text)
        return -abs(parsed) if negative else parsed
    except ValueError:
        return float("nan")


def normalize_transactions(frame: pd.DataFrame, date_column, description_column, amount_column) -> pd.DataFrame:
    """Validate selected source columns and return fecha/descripcion/monto."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValidationError("No hay movimientos para procesar.")
    selected = (date_column, description_column, amount_column)
    if len(set(selected)) != 3:
        raise ValidationError("Selecciona columnas distintas para fecha, descripción y monto.")
    missing = [column for column in selected if column not in frame.columns]
    if missing:
        raise ValidationError("Una de las columnas seleccionadas ya no está disponible. Vuelve a elegir las columnas.")

    source_dates = frame[date_column]
    # Parse scalar values so mixed but valid date formats in one file remain
    # supported across older and newer pandas releases.
    date_values = source_dates.map(
        lambda value: pd.NaT if pd.isna(value) or str(value).strip() == "" else _parse_date(value)
    )
    invalid_dates = source_dates.notna() & source_dates.astype(str).str.strip().ne("") & date_values.isna()
    if invalid_dates.any():
        rows = ", ".join(str(int(index) + 2) for index in invalid_dates[invalid_dates].index[:5] if isinstance(index, (int, float)))
        suffix = f" Filas aproximadas: {rows}." if rows else ""
        raise ValidationError("Hay fechas no válidas. Usa fechas reconocibles, por ejemplo 2026-03-18." + suffix)

    source_amounts = frame[amount_column]
    amounts = source_amounts.map(_parse_amount)
    invalid_amounts = source_amounts.notna() & source_amounts.astype(str).str.strip().ne("") & amounts.isna()
    if invalid_amounts.any():
        rows = ", ".join(str(int(index) + 2) for index in invalid_amounts[invalid_amounts].index[:5] if isinstance(index, (int, float)))
        suffix = f" Filas aproximadas: {rows}." if rows else ""
        raise ValidationError("Hay montos que no son números válidos. Revisa los separadores decimales." + suffix)

    valid_amounts = amounts.notna()
    if not valid_amounts.any():
        raise ValidationError("No se encontraron montos numéricos en la columna seleccionada.")
    amounts = amounts[valid_amounts].astype(float)
    if not amounts.map(lambda value: pd.notna(value) and abs(value) != float("inf")).all():
        raise ValidationError("Los montos deben ser números finitos.")

    normalized = pd.DataFrame({
        "fecha": date_values[valid_amounts].reset_index(drop=True),
        "descripcion": frame.loc[valid_amounts, description_column].fillna("").astype(str).str.strip().reset_index(drop=True),
        "monto": amounts.reset_index(drop=True),
    })
    if normalized.empty:
        raise ValidationError("No quedaron movimientos válidos después de revisar los montos.")
    return normalized


def validate_transactions(frame: pd.DataFrame) -> None:
    """Validate a normalized transaction table before categorization/export."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValidationError("No hay movimientos para procesar.")
    if any(column not in frame.columns for column in TRANSACTION_COLUMNS):
        raise ValidationError("Los movimientos deben incluir fecha, descripcion y monto.")
    amounts = pd.to_numeric(frame["monto"], errors="coerce")
    if amounts.isna().any() or not amounts.map(lambda value: abs(value) != float("inf")).all():
        raise ValidationError("Todos los movimientos deben tener un monto numérico válido.")
