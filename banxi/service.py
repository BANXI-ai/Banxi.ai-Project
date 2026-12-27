"""Use-case orchestration independent of Streamlit widgets."""

import unicodedata
import re

import pandas as pd

from .categorization import categorize_transactions
from .config import NON_OPERATIONAL_CATEGORIES
from .ingestion import read_transaction_file
from .validation import normalize_transactions


def load_transactions(upload, filename: str) -> pd.DataFrame:
    return read_transaction_file(upload, filename)


def prepare_transactions(frame: pd.DataFrame, date_column, description_column, amount_column) -> pd.DataFrame:
    return normalize_transactions(frame, date_column, description_column, amount_column)


def categorize(frame: pd.DataFrame, api_key: str, **kwargs) -> pd.DataFrame:
    result = frame.copy()
    result["categoria"] = categorize_transactions(result, api_key, **kwargs)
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
