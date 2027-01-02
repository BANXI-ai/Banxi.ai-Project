"""Robust CSV and Excel loading for bank transaction statements."""

import csv
import math
import unicodedata
from io import BytesIO, StringIO
from pathlib import Path

import pandas as pd

from .config import MAX_UPLOAD_BYTES
from .errors import FileProcessingError
from .validation import _parse_amount, _parse_date

SUPPORTED_EXTENSIONS = {".csv", ".xlsx"}
DELIMITERS = (",", ";", "\t")
HEADER_SCAN_ROWS = 21  # first row plus at most 20 metadata rows


def _normalized_heading(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.casefold().split())


def _looks_like_transaction_header(values) -> bool:
    headings = [_normalized_heading(value) for value in values if value is not None]
    if len(headings) < 3:
        return False
    has_date = any(any(word in heading for word in ("fecha", "date")) for heading in headings)
    has_description = any(any(word in heading for word in ("descripcion", "detalle", "concepto", "movimiento", "description")) for heading in headings)
    has_amount = any(any(word in heading for word in ("monto", "valor", "importe", "amount", "debito", "credito", "cargo", "abono")) for heading in headings)
    return has_date and has_description and has_amount


def _csv_header(decoded: str) -> tuple[int, str, list[str]]:
    lines = decoded.splitlines()
    for line_number, line in enumerate(lines[:HEADER_SCAN_ROWS]):
        if not line.strip():
            continue
        for delimiter in DELIMITERS:
            try:
                values = next(csv.reader([line], delimiter=delimiter))
            except csv.Error:
                continue
            if _looks_like_transaction_header(values):
                return line_number, delimiter, values
            headings = [_normalized_heading(value) for value in values]
            if len(headings) >= 3 and len(set(headings)) != len(headings) and any("fecha" in h for h in headings) and any(term in h for h in headings for term in ("monto", "valor", "importe")):
                return line_number, delimiter, values
    raise FileProcessingError("No se encontró una fila de encabezados con fecha, descripción y monto, débito o crédito en las primeras 20 filas.")


def read_upload_bytes(upload) -> bytes:
    """Get upload content without depending on Streamlit's UploadedFile type."""
    if isinstance(upload, bytes):
        return upload
    if isinstance(upload, bytearray):
        return bytes(upload)
    if hasattr(upload, "getvalue"):
        return upload.getvalue()
    if hasattr(upload, "read"):
        position = upload.tell() if hasattr(upload, "tell") else None
        content = upload.read()
        if position is not None and hasattr(upload, "seek"):
            upload.seek(position)
        return content
    raise FileProcessingError("No se pudo leer el contenido del archivo.")


def _is_empty_row(row: pd.Series) -> bool:
    return all(pd.isna(value) or str(value).strip() == "" for value in row)


def _is_footer_row(row: pd.Series) -> bool:
    values = [_normalized_heading(value) for value in row if not pd.isna(value) and str(value).strip()]
    footer_labels = ("saldo final", "saldo al cierre", "saldo de cierre", "gran total", "total", "subtotal", "total neto")
    return any(
        any(value == label or value.startswith(label + " ") for label in footer_labels)
        or value in {"totales", "resumen de movimientos"}
        for value in values
    )


def _merge_debit_credit(frame: pd.DataFrame) -> pd.DataFrame:
    debit = next((column for column in frame.columns if any(term in _normalized_heading(column) for term in ("debito", "cargo"))), None)
    credit = next((column for column in frame.columns if any(term in _normalized_heading(column) for term in ("credito", "abono"))), None)
    if debit is None and credit is None:
        return frame
    result = frame.copy()
    debit_values = result[debit].map(_parse_amount) if debit is not None else pd.Series(0.0, index=result.index)
    credit_values = result[credit].map(_parse_amount) if credit is not None else pd.Series(0.0, index=result.index)
    has_amount = debit_values.notna() | credit_values.notna()
    debit_values = debit_values.fillna(0).abs()
    credit_values = credit_values.fillna(0).abs()
    result["Monto"] = (credit_values - debit_values).where(has_amount)
    if debit is not None:
        result = result.drop(columns=[debit])
    if credit is not None and credit in result:
        result = result.drop(columns=[credit])
    return result


def _valid_transaction_rows(frame: pd.DataFrame) -> pd.Series:
    """Keep rows with a recognizable date and one finite amount value."""
    date_column = next(
        (column for column in frame.columns if any(term in _normalized_heading(column) for term in ("fecha", "date"))),
        None,
    )
    amount_column = next(
        (column for column in frame.columns if any(term in _normalized_heading(column) for term in ("monto", "valor", "importe", "amount"))),
        None,
    )
    if date_column is None or amount_column is None:
        return pd.Series(True, index=frame.index)

    def valid_date(value) -> bool:
        return not pd.isna(value) and str(value).strip() != "" and not pd.isna(_parse_date(value))

    def valid_amount(value) -> bool:
        parsed = _parse_amount(value)
        try:
            return not pd.isna(parsed) and math.isfinite(float(parsed))
        except (TypeError, ValueError, OverflowError):
            return False

    return frame[date_column].map(valid_date) & frame[amount_column].map(valid_amount)


def read_transaction_file(upload, filename: str, max_bytes: int = MAX_UPLOAD_BYTES, *, sheet_name: str | None = None) -> pd.DataFrame:
    """Read a CSV or XLSX upload, locate its transaction header and count omitted rows."""
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise FileProcessingError("Formato no admitido. Sube un archivo CSV o XLSX.")
    content = read_upload_bytes(upload)
    if not content:
        raise FileProcessingError("El archivo está vacío.")
    if len(content) > max_bytes:
        limit_mib = max_bytes / (1024 * 1024)
        raise FileProcessingError(f"El archivo supera el límite configurado ({limit_mib:g} MiB).")

    try:
        if extension == ".csv":
            decoded = None
            for encoding in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    decoded = content.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if decoded is None:
                raise FileProcessingError("No se pudo reconocer la codificación del CSV.")
            header_row, delimiter, headers = _csv_header(decoded)
            cleaned_headers = [str(header).strip() for header in headers]
            if len(cleaned_headers) != len(set(cleaned_headers)):
                raise FileProcessingError("El archivo contiene nombres de columna duplicados. Renómbralos y vuelve a subirlo.")
            frame = pd.read_csv(StringIO(decoded), sep=delimiter, skiprows=header_row, engine="python", on_bad_lines="error", dtype=str, skip_blank_lines=False)
        else:
            raw = pd.read_excel(BytesIO(content), engine="openpyxl", header=None, sheet_name=sheet_name or 0)
            header_row = next((int(index) for index, row in raw.head(HEADER_SCAN_ROWS).iterrows() if _looks_like_transaction_header(row.tolist())), None)
            if header_row is None:
                raise FileProcessingError("No se encontró una fila de encabezados de movimientos en las primeras 20 filas.")
            headers = [str(value).strip() if not pd.isna(value) else "" for value in raw.iloc[header_row].tolist()]
            frame = raw.iloc[header_row + 1:].copy()
            frame.columns = headers
    except FileProcessingError:
        raise
    except Exception as exc:
        raise FileProcessingError("No se pudo leer el archivo. Revisa que sea un CSV o XLSX válido y que sus filas tengan el mismo formato.") from exc

    if frame.empty:
        raise FileProcessingError("El archivo no contiene movimientos para procesar.")
    if any(not str(column).strip() or str(column).startswith("Unnamed:") for column in frame.columns):
        raise FileProcessingError("El archivo contiene una columna sin nombre. Asigna un nombre a cada columna y vuelve a subirlo.")
    if frame.columns.duplicated().any():
        raise FileProcessingError("El archivo contiene nombres de columna duplicados. Renómbralos y vuelve a subirlo.")

    before = len(frame)
    keep = [not _is_empty_row(row) and not _is_footer_row(row) for _, row in frame.iterrows()]
    frame = frame.loc[keep].reset_index(drop=True)
    omitted = before - len(frame) + header_row
    frame = _merge_debit_credit(frame)
    valid_rows = _valid_transaction_rows(frame)
    omitted += int((~valid_rows).sum())
    frame = frame.loc[valid_rows].reset_index(drop=True)
    frame.attrs["rows_omitted"] = omitted
    if frame.empty:
        raise FileProcessingError("El archivo no contiene movimientos para procesar.")
    if len(frame.columns) < 3:
        raise FileProcessingError("El archivo debe incluir al menos tres columnas.")
    return frame
