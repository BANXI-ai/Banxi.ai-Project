"""Fictitious data and lightweight productivity estimate for the BANXI demo."""

from dataclasses import dataclass

DEMO_FILENAME = "BANXI_demo_movimientos.csv"
DEMO_CSV = (
    "Fecha,Descripción,Monto\n"
    "2026-01-05,Venta ficticia cliente A,850000\n"
    "2026-01-06,Compra ficticia de insumos,-215000\n"
    "2026-01-07,Comisión ficticia de datáfono,-12500\n"
    "2026-01-08,Pago ficticio de arriendo,-380000\n"
    "2026-01-09,Venta ficticia cliente B,430000\n"
)
DEMO_SAVED_MINUTES_PER_ROW = 1.0


@dataclass(frozen=True)
class DemoUpload:
    """UploadedFile-compatible in-memory CSV, isolated from user files."""

    content: bytes
    name: str = DEMO_FILENAME

    @property
    def size(self) -> int:
        return len(self.content)

    def getvalue(self) -> bytes:
        return self.content


def make_demo_upload() -> DemoUpload:
    return DemoUpload(DEMO_CSV.encode("utf-8"))


def estimate_hours_saved(row_count: int) -> float:
    """Estimate saved time using one assumed manual minute per processed row."""
    rows = max(0, int(row_count))
    return round(rows * DEMO_SAVED_MINUTES_PER_ROW / 60, 2)


def categorize_demo_transactions(transactions):
    """Add deterministic example categories without calling Gemini."""
    result = transactions.copy()
    categories = []
    for description in result["descripcion"].astype(str):
        text = description.casefold()
        if "venta" in text:
            category = "Ventas"
        elif "compra" in text or "insumos" in text:
            category = "Proveedores / Costo de venta"
        elif "comisión" in text or "comision" in text:
            category = "Comisiones bancarias"
        elif "arriendo" in text:
            category = "Arriendo"
        else:
            category = "Otros gastos"
        categories.append(category)
    result["categoria"] = categories
    result.attrs["classification_audit"] = {
        "Regla": len(result),
        "Caché": 0,
        "Gemini": 0,
        "Fallback": 0,
        "lotes_gemini_completados": 0,
        "motivo_fallback": None,
    }
    return result
