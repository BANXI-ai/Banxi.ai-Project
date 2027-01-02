"""Application configuration and category definitions."""

import math
import os
from collections.abc import Mapping

MODEL = os.getenv("BANXI_GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def _positive_int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def _positive_float_env(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
        return max(0.1, value) if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


BATCH_SIZE = _positive_int_env("BANXI_GEMINI_BATCH_SIZE", 40)
GEMINI_TIMEOUT_SECONDS = _positive_float_env("BANXI_GEMINI_TIMEOUT_SECONDS", 20.0)
MAX_CLASSIFICATION_CACHE_ENTRIES = 2000
RECOMMENDED_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_CATEGORIZATION_ROWS = 500
MAX_CATEGORIZATION_PAYLOAD_BYTES = 1024 * 1024
GEMINI_COOLDOWN_SECONDS = 10

CATEGORIES = [
    "Ventas",
    "Otros ingresos",
    "Proveedores / Costo de venta",
    "Arriendo",
    "Servicios públicos",
    "Comisiones bancarias",
    "Transporte y mensajería",
    "Gastos de oficina / Papelería",
    "Nómina / Honorarios",
    "Impuestos",
    "Devoluciones / Anulaciones",
    "Otros gastos",
    "Transferencia entre cuentas propias",
    "Aporte de capital / Socio",
]

NON_OPERATIONAL_CATEGORIES = (
    "Transferencia entre cuentas propias",
    "Aporte de capital / Socio",
)

# Broad PUC classes are deterministic reference groups; they are not an
# accounting assignment. Edit this map to match the business's chart of accounts.
PUC_REFERENTIAL_NOTE = "Referencial — validar con el plan de cuentas del negocio o contador"
PUC_REFERENTIAL = {
    "Ventas": "Clase 4 — Ingresos",
    "Otros ingresos": "Clase 4 — Ingresos",
    "Proveedores / Costo de venta": "Clase 6 — Costos de ventas",
    "Arriendo": "Clase 5 — Gastos",
    "Servicios públicos": "Clase 5 — Gastos",
    "Comisiones bancarias": "Clase 5 — Gastos",
    "Transporte y mensajería": "Clase 5 — Gastos",
    "Gastos de oficina / Papelería": "Clase 5 — Gastos",
    "Nómina / Honorarios": "Clase 5 — Gastos",
    "Impuestos": "Clase 5 — Gastos",
    "Devoluciones / Anulaciones": "Clase 4 — Devoluciones en ventas (menor valor del ingreso)",
    "Otros gastos": "Clase 5 — Gastos",
    "Transferencia entre cuentas propias": "Clase 1 — Efectivo / Equivalentes (movimiento interno)",
    "Aporte de capital / Socio": "Clase 3 — Patrimonio (aporte no operativo)",
}

PROMPT = f"""Eres un asistente que ayuda a organizar movimientos bancarios.
Clasifica cada movimiento usando SOLO estas categorías: {", ".join(CATEGORIES)}.
Responde únicamente con un array JSON válido, sin Markdown.
Cada objeto debe tener la forma: {{"id": número, "categoria": "categoría"}}.
Mantén el mismo orden y devuelve un objeto por movimiento.
Si no puedes identificarlo, usa "Otros gastos".
Clasifica transferencias entre cuentas o billeteras propias (incluidos Nequi, Daviplata, bolsillos o cuentas propias) como "Transferencia entre cuentas propias".
Clasifica aportes iniciales de capital o aportes de socios como "Aporte de capital / Socio".
No clasifiques esos movimientos internos o aportes como ventas ni gastos operativos.
"""

_API_KEY_PLACEHOLDERS = {
    "pega_tu_clave_aqui",
    "your_gemini_api_key_here",
    "your_api_key_here",
}


def is_placeholder_api_key(value: object) -> bool:
    """Return whether a configured value is an example placeholder."""
    return isinstance(value, str) and value.strip().casefold() in _API_KEY_PLACEHOLDERS


def get_api_key(secrets: Mapping | None = None) -> str:
    """Read the Gemini key from Streamlit Secrets or the process environment."""
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}
    try:
        configured = secrets.get("GEMINI_API_KEY", "") if secrets else ""
    except Exception:
        configured = ""
    return configured or os.getenv("GEMINI_API_KEY", "")
