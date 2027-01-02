"""Small, session-scoped presentation helpers for the BANXI user panel."""

from datetime import datetime
from typing import Any


def _format_expiry(value: object) -> str:
    if not value:
        return "Sin vencimiento registrado"
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%d/%m/%Y")
    except ValueError:
        return str(value)


def build_user_profile(
    name: object = "",
    tax_profile: dict[str, Any] | None = None,
    *,
    session_active: bool = False,
    has_avatar: bool = False,
    plan: dict[str, Any] | None = None,
    license_status: str | None = None,
    expires_at: str | None = None,
) -> dict[str, str | bool]:
    """Return safe display values without exposing membership credentials."""
    profile = tax_profile if isinstance(tax_profile, dict) else {}
    normalized_name = " ".join(str(name or "").split())
    display_name = normalized_name or "Tu perfil BANXI"
    initials = "".join(part[0] for part in normalized_name.split()[:2]).upper() or "B"
    return {
        "name": display_name,
        "initials": initials,
        "company": str(profile.get("empresa") or "Empresa por definir").strip(),
        "regime": str(profile.get("regimen") or "Régimen por confirmar").strip(),
        "tax_profile": str(profile.get("nombre") or "Sin perfil tributario activo").strip(),
        "session": "Sesión activa · código validado" if session_active else "Sesión inactiva",
        "has_avatar": bool(has_avatar),
        "plan": str((plan or {}).get("name") or "Acceso BANXI (código)"),
        "plan_status": str(license_status or ("active" if session_active else "inactive")),
        "expires_at": _format_expiry(expires_at),
    }
