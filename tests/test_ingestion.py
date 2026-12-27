from io import BytesIO

import pandas as pd
import pytest

from banxi.errors import FileProcessingError
from banxi.ingestion import read_transaction_file


def test_reads_semicolon_csv_with_utf8_bom():
    content = "\ufeffFecha;Descripción;Monto\n2026-01-01;Café;-10.5\n".encode("utf-8")
    frame = read_transaction_file(BytesIO(content), "movimientos.csv")
    assert list(frame.columns) == ["Fecha", "Descripción", "Monto"]
    assert frame.loc[0, "Descripción"] == "Café"


def test_reads_latin1_csv():
    content = "Fecha;Descripción;Monto\n2026-01-01;Café;1250\n".encode("latin-1")
    frame = read_transaction_file(BytesIO(content), "movimientos.csv")
    assert frame.loc[0, "Descripción"] == "Café"


def test_skips_blank_and_institutional_preamble_rows_in_csv():
    content = (
        "BANCO DE COLOMBIA\r\nExtracto de cuenta\r\n\r\n"
        "Fecha;Descripción;Monto\r\n31/01/2026;Compra;1250\r\n"
    ).encode("utf-8-sig")
    frame = read_transaction_file(BytesIO(content), "extracto.csv")
    assert list(frame.columns) == ["Fecha", "Descripción", "Monto"]
    assert len(frame) == 1
    assert frame.loc[0, "Descripción"] == "Compra"


def test_reads_xlsx():
    source = pd.DataFrame({"Fecha": ["2026-01-01"], "Descripción": ["Venta"], "Monto": [10]})
    buffer = BytesIO()
    source.to_excel(buffer, index=False, engine="openpyxl")
    frame = read_transaction_file(BytesIO(buffer.getvalue()), "movimientos.xlsx")
    assert frame.loc[0, "Monto"] == 10


def test_skips_institutional_preamble_rows_in_xlsx():
    buffer = BytesIO()
    pd.DataFrame([
        ["BANCO DE COLOMBIA", None, None],
        [None, None, None],
        ["Fecha", "Descripción", "Monto"],
        ["31/01/2026", "Compra", 1250],
    ]).to_excel(buffer, index=False, header=False, engine="openpyxl")
    frame = read_transaction_file(BytesIO(buffer.getvalue()), "extracto.xlsx")
    assert list(frame.columns) == ["Fecha", "Descripción", "Monto"]
    assert len(frame) == 1


def test_rejects_unsupported_extension():
    with pytest.raises(FileProcessingError, match="Formato no admitido"):
        read_transaction_file(b"data", "movimientos.xls")


def test_rejects_oversized_file():
    with pytest.raises(FileProcessingError, match="15 MB"):
        read_transaction_file(b"12345", "movimientos.csv", max_bytes=4)


def test_rejects_duplicate_headers():
    content = b"Fecha,Fecha,Monto\n2026-01-01,2026-01-02,10\n"
    with pytest.raises(FileProcessingError, match="duplicados"):
        read_transaction_file(content, "movimientos.csv")


def test_reads_dirty_colombian_csv_with_split_debit_credit_and_footer():
    rows = [
        "BANCO DE PRUEBA",
        "Extracto empresarial",
        "Titular;Tienda del Barrio",
        "Cuenta;***1234",
        "Periodo;enero",
        "Generado;hoy",
        "Fecha;Descripción;Débito/Cargo;Crédito/Abono",
        "31/01/2026;Compra inventario;1.250.000,50;",
        "01/02/2026;Abono cliente;;45.000",
        ";Saldo final;1.205.000,50;",
    ]
    frame = read_transaction_file("\r\n".join(rows).encode("latin-1"), "sucio.csv")
    assert list(frame.columns) == ["Fecha", "Descripción", "Monto"]
    assert len(frame) == 2
    assert frame["Monto"].tolist() == [-1250000.5, 45000.0]
    assert frame.attrs["rows_omitted"] == 7


def test_detects_tab_delimiter_and_metadata_limit():
    content = ("\n".join(["metadata"] * 20) + "\nFecha\tDetalle\tValor\n2026-01-02\tVenta\t100\n").encode()
    frame = read_transaction_file(content, "tabulado.csv")
    assert frame.iloc[0]["Detalle"] == "Venta"
    assert frame.attrs["rows_omitted"] == 20
