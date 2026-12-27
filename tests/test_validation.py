import pandas as pd
import pytest

from banxi.errors import ValidationError
from banxi.validation import _parse_amount, normalize_transactions


def source_frame():
    return pd.DataFrame({
        "Fecha": ["2026-01-02", "03/01/2026"],
        "Detalle": ["Compra", "Venta"],
        "Importe": ["-25.50", "100"],
    })


def test_normalizes_dates_descriptions_and_amounts():
    result = normalize_transactions(source_frame(), "Fecha", "Detalle", "Importe")
    assert list(result.columns) == ["fecha", "descripcion", "monto"]
    assert result.loc[0, "monto"] == -25.5
    assert result.loc[1, "descripcion"] == "Venta"
    assert result.loc[0, "fecha"] == pd.Timestamp("2026-01-02")
    assert result.loc[1, "fecha"] == pd.Timestamp("2026-01-03")


def test_parses_common_cop_amount_formats():
    frame = pd.DataFrame({
        "Fecha": ["31/01/2026", "2026-02-01", "2026-02-02"],
        "Detalle": ["COP formato local", "COP con signo", "Formato internacional"],
        "Importe": ["$ 1.250.000,50", "-$45.000", "1,250,000.00"],
    })
    result = normalize_transactions(frame, "Fecha", "Detalle", "Importe")
    assert result["monto"].tolist() == [1250000.50, -45000.0, 1250000.0]
    assert result["fecha"].tolist() == [
        pd.Timestamp("2026-01-31"),
        pd.Timestamp("2026-02-01"),
        pd.Timestamp("2026-02-02"),
    ]


def test_rejects_invalid_date():
    frame = source_frame()
    frame.loc[0, "Fecha"] = "ayer"
    with pytest.raises(ValidationError, match="fechas no válidas"):
        normalize_transactions(frame, "Fecha", "Detalle", "Importe")


def test_rejects_invalid_amount_instead_of_silently_dropping_it():
    frame = source_frame()
    frame.loc[0, "Importe"] = "12,34,56"
    with pytest.raises(ValidationError, match="montos que no son números"):
        normalize_transactions(frame, "Fecha", "Detalle", "Importe")


def test_rejects_reusing_one_column_for_multiple_fields():
    with pytest.raises(ValidationError, match="columnas distintas"):
        normalize_transactions(source_frame(), "Fecha", "Fecha", "Importe")


@pytest.mark.parametrize("value, expected", [("(45.000)", -45000.0), ("45.000-", -45000.0), ("$ 1.250.000,50", 1250000.5)])
def test_parses_parenthesized_and_trailing_minus_cop_amounts(value, expected):
    assert _parse_amount(value) == expected


@pytest.mark.parametrize("value, expected", [
    ("2026-03-04", "2026-03-04"),
    ("04/03/2026", "2026-03-04"),
    ("04-03-2026", "2026-03-04"),
    ("2026/03/04", "2026-03-04"),
])
def test_parses_supported_colombian_date_formats(value, expected):
    frame = pd.DataFrame({"Fecha": [value], "Detalle": ["Compra"], "Importe": ["10"]})
    assert normalize_transactions(frame, "Fecha", "Detalle", "Importe").loc[0, "fecha"] == pd.Timestamp(expected)
