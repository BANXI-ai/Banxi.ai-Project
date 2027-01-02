from io import BytesIO

from banxi.demo import DEMO_CSV, categorize_demo_transactions, estimate_hours_saved, make_demo_upload
from banxi.ingestion import read_transaction_file


def test_demo_upload_is_fictitious_in_memory_csv_and_respects_upload_limit():
    demo = make_demo_upload()
    assert demo.name == "BANXI_demo_movimientos.csv"
    assert demo.size == len(DEMO_CSV.encode("utf-8"))
    assert b"ficticia" in demo.getvalue()

    movements = read_transaction_file(BytesIO(demo.getvalue()), demo.name)
    assert len(movements) == 5
    assert movements.attrs["rows_omitted"] == 0
    categorized = categorize_demo_transactions(movements.rename(columns={"Descripción": "descripcion", "Monto": "monto", "Fecha": "fecha"}))
    assert categorized["categoria"].tolist() == [
        "Ventas", "Proveedores / Costo de venta", "Comisiones bancarias", "Arriendo", "Ventas",
    ]


def test_estimates_one_manual_minute_saved_per_processed_row():
    assert estimate_hours_saved(120) == 2.0
    assert estimate_hours_saved(0) == 0.0
    assert estimate_hours_saved(-10) == 0.0
