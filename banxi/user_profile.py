"""Small, session-scoped presentation helpers for the BANXI user panel."""

from typing import Any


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
    display_name = " ".join(str(name or "").split()) or "Tu perfil BANXI"
    initials = "".join(part[0] for part in display_name.split()[:2]).upper()
    return {
        "name": display_name,
        "initials": initials or "B",
        "company": str(profile.get("empresa") or "Empresa por definir").strip(),
        "regime": str(profile.get("regimen") or "Régimen por confirmar").strip(),
        "tax_profile": str(profile.get("nombre") or "Sin perfil tributario activo").strip(),
        "session": "Sesión activa · código validado" if session_active else "Sesión inactiva",
        "has_avatar": bool(has_avatar),
        "plan": str((plan or {}).get("name") or "Acceso BANXI (código)"),
        "plan_status": str(license_status or ("active" if session_active else "inactive")),
        "expires_at": str(expires_at or "Sin vencimiento registrado"),
    }
