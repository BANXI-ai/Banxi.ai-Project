"""Reusable, explicitly manual tax profile presets and JSON validation."""

import copy
import json
import math
from typing import Any

TAX_NAMES = ("IVA", "Retefuente", "ReteICA")
TAX_MODES = ("Incluido", "Adicional")


def _neutral_taxes() -> dict[str, dict[str, Any]]:
    return {
        name: {"active": False, "rate_percent": 0.0, "base_cop": 0.0, "mode": "Adicional"}
        for name in TAX_NAMES
    }


TAX_PROFILE_PRESETS = {
    "Perfil neutral (sin tarifas inferidas)": {
        "nombre": "Perfil neutral",
        "municipio": "Por definir",
        "regimen": "Por confirmar",
        "impuestos": _neutral_taxes(),
    },
    "Bogotá editable (sin tarifas inferidas)": {
        "nombre": "Bogotá editable",
        "municipio": "Bogotá, D.C.",
        "regimen": "Por confirmar",
        "impuestos": _neutral_taxes(),
    },
    "Medellín editable (sin tarifas inferidas)": {
        "nombre": "Medellín editable",
        "municipio": "Medellín",
        "regimen": "Por confirmar",
        "impuestos": _neutral_taxes(),
    },
}


def validate_tax_profile(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("El perfil debe ser un objeto JSON.")
    name = str(raw.get("nombre", "")).strip()
    municipality = str(raw.get("municipio", "")).strip()
    regime = str(raw.get("regimen", "")).strip()
    if not name or len(name) > 100:
        raise ValueError("'nombre' debe tener entre 1 y 100 caracteres.")
    if len(municipality) > 100 or len(regime) > 100:
        raise ValueError("Municipio y régimen admiten hasta 100 caracteres.")
    supplied_taxes = raw.get("impuestos", {})
    if not isinstance(supplied_taxes, dict):
        raise ValueError("'impuestos' debe ser un objeto JSON.")
    taxes = _neutral_taxes()
    for tax_name, config in supplied_taxes.items():
        if tax_name not in TAX_NAMES or not isinstance(config, dict):
            raise ValueError(f"Regla tributaria no reconocida: {tax_name}.")
        try:
            rate = float(config.get("rate_percent", 0))
            base = float(config.get("base_cop", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"La tarifa y base de {tax_name} deben ser numéricas.") from exc
        mode = str(config.get("mode", "Adicional"))
        if not math.isfinite(rate) or not 0 <= rate <= 100:
            raise ValueError(f"La tarifa de {tax_name} debe estar entre 0 y 100 %.")
        if not math.isfinite(base) or base < 0:
            raise ValueError(f"La base de {tax_name} debe ser finita y no negativa.")
        if mode not in TAX_MODES:
            raise ValueError(f"El modo de {tax_name} debe ser Incluido o Adicional.")
        active = config.get("active", False)
        if not isinstance(active, bool):
            raise ValueError(f"'active' de {tax_name} debe ser booleano.")
        taxes[tax_name] = {
            "active": active,
            "rate_percent": rate,
            "base_cop": base,
            "mode": mode,
        }
    return {"nombre": name, "municipio": municipality, "regimen": regime, "impuestos": taxes}


def load_tax_profile_json(content: bytes | str) -> dict[str, Any]:
    if isinstance(content, bytes):
        if len(content) > 1_000_000:
            raise ValueError("El JSON del perfil supera 1 MB.")
        content = content.decode("utf-8-sig")
    if len(content.encode("utf-8")) > 1_000_000:
        raise ValueError("El JSON del perfil supera 1 MB.")
    try:
        raw = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("No se pudo leer el perfil JSON en UTF-8.") from exc
    return validate_tax_profile(raw)


def serialize_tax_profile(profile: dict[str, Any]) -> bytes:
    return json.dumps(validate_tax_profile(profile), ensure_ascii=False, indent=2).encode("utf-8")


def copy_tax_profile(profile: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(validate_tax_profile(profile))
