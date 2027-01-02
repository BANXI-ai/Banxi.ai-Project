"""Company PUC catalog presets and JSON validation."""

from copy import deepcopy
import json
import re
from typing import Any

from .config import CATEGORIES, PUC_REFERENTIAL

_COMMON_ACCOUNTS = {
    "Ventas": ("4135", "Comercio al por mayor y al por menor"),
    "Otros ingresos": ("4210", "Ingresos financieros"),
    "Proveedores / Costo de venta": ("6135", "Costo de ventas comercio"),
    "Arriendo": ("5120", "Arrendamientos"),
    "Servicios públicos": ("5135", "Servicios"),
    "Comisiones bancarias": ("530505", "Gastos bancarios"),
    "Transporte y mensajería": ("513550", "Transporte y fletes"),
    "Gastos de oficina / Papelería": ("5195", "Diversos / Útiles y papelería"),
    "Nómina / Honorarios": ("5105", "Gastos de personal"),
    "Impuestos": ("5115", "Impuestos"),
    "Devoluciones / Anulaciones": ("4175", "Devoluciones en ventas"),
    "Otros gastos": ("5395", "Gastos diversos"),
    "Transferencia entre cuentas propias": ("1110", "Bancos / Traslado interno"),
    "Aporte de capital / Socio": ("3115", "Capital social"),
}


def _account_map(values: dict[str, tuple[str, str]]) -> dict[str, dict[str, str]]:
    return {category: {"codigo": code, "nombre": name} for category, (code, name) in values.items()}


PUC_PRESETS = {
    "Comercio minorista (ejemplo editable)": {
        "empresa": "Preset comercio minorista",
        "cuentas": _account_map(_COMMON_ACCOUNTS),
    },
    "Servicios profesionales (ejemplo editable)": {
        "empresa": "Preset servicios profesionales",
        "cuentas": _account_map({**_COMMON_ACCOUNTS, "Ventas": ("4145", "Servicios")}),
    },
}


def copy_puc_preset(preset_name: str | None = None) -> dict[str, Any]:
    """Return an isolated PUC preset, falling back safely for an unknown name."""
    fallback_name = next(iter(PUC_PRESETS), None)
    selected_name = preset_name if preset_name in PUC_PRESETS else fallback_name
    if selected_name is None:
        return {"empresa": "Referencias BANXI", "cuentas": {}}
    return deepcopy(PUC_PRESETS[selected_name])


def validate_puc_catalog(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("El catálogo debe ser un objeto JSON.")
    company = str(raw.get("empresa", "")).strip()
    accounts = raw.get("cuentas")
    if not company or len(company) > 100:
        raise ValueError("El campo 'empresa' debe tener entre 1 y 100 caracteres.")
    if not isinstance(accounts, dict) or not accounts:
        raise ValueError("El campo 'cuentas' debe incluir al menos una categoría.")
    normalized: dict[str, dict[str, str]] = {}
    for category, item in accounts.items():
        if category not in CATEGORIES:
            raise ValueError(f"Categoría PUC no reconocida: {category}.")
        if isinstance(item, str):
            code, name = item, "Cuenta configurada por empresa"
        elif isinstance(item, dict):
            code = str(item.get("codigo", "")).strip()
            name = str(item.get("nombre", "Cuenta configurada por empresa")).strip()
        else:
            raise ValueError(f"La cuenta de '{category}' debe ser texto u objeto.")
        if not re.fullmatch(r"\d{4,8}", code):
            raise ValueError(f"El código PUC de '{category}' debe contener entre 4 y 8 dígitos.")
        if not name or len(name) > 120:
            raise ValueError(f"El nombre PUC de '{category}' debe tener entre 1 y 120 caracteres.")
        normalized[category] = {"codigo": code, "nombre": name}
    return {"empresa": company, "cuentas": normalized}


def load_puc_catalog_json(content: bytes | str) -> dict[str, Any]:
    if isinstance(content, bytes):
        if len(content) > 1_000_000:
            raise ValueError("El JSON del catálogo supera 1 MB.")
        content = content.decode("utf-8-sig")
    if len(content.encode("utf-8")) > 1_000_000:
        raise ValueError("El JSON del catálogo supera 1 MB.")
    try:
        raw = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("No se pudo leer el catálogo JSON en UTF-8.") from exc
    return validate_puc_catalog(raw)


def serialize_puc_catalog(catalog: dict[str, Any]) -> bytes:
    return json.dumps(validate_puc_catalog(catalog), ensure_ascii=False, indent=2).encode("utf-8")


def puc_reference(category: str, catalog: dict[str, Any] | None = None) -> str:
    account = (catalog or {}).get("cuentas", {}).get(category)
    if account:
        return f"{account['codigo']} — {account['nombre']}"
    return PUC_REFERENTIAL.get(category, "Sin referencia")


def puc_code(category: str, catalog: dict[str, Any] | None = None) -> str:
    account = (catalog or {}).get("cuentas", {}).get(category)
    if account:
        return account["codigo"]
    return ""
