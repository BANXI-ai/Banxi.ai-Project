"""Small, session-scoped presentation helpers for the BANXI user panel."""

import base64
import binascii
from datetime import datetime, timezone
from typing import Any

MAX_PROFILE_AVATAR_BYTES = 1024 * 1024


def validate_profile_avatar(data: bytes, content_type: str | None = None) -> tuple[bytes, str]:
    """Validate a small PNG, JPEG, or WEBP avatar by its file signature."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("La foto de perfil está vacía o no es válida.")
    image = bytes(data)
    if len(image) > MAX_PROFILE_AVATAR_BYTES:
        raise ValueError("La foto de perfil no puede superar 1 MiB.")
    if image.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_type = "image/png"
    elif image.startswith(b"\xff\xd8\xff"):
        detected_type = "image/jpeg"
    elif len(image) >= 12 and image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        detected_type = "image/webp"
    else:
        raise ValueError("La foto debe ser un archivo PNG, JPG o WEBP válido.")
    supplied_type = str(content_type or "").strip().casefold()
    aliases = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}
    supplied_type = aliases.get(supplied_type, supplied_type)
    if supplied_type and supplied_type != detected_type:
        raise ValueError("El formato indicado no coincide con la foto seleccionada.")
    return image, detected_type


def load_persisted_profile(store: Any, user_id: str | None, fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read a profile by authenticated license ID, safely falling back to session data."""
    profile = dict(fallback or {})
    profile.setdefault("name", "")
    profile.setdefault("avatar_bytes", None)
    profile.setdefault("avatar_mime_type", None)
    if not user_id or not callable(getattr(store, "get_user_profile", None)):
        return profile
    try:
        row = store.get_user_profile(str(user_id))
    except Exception:
        return profile
    if not row:
        return profile
    profile["name"] = str(row.get("display_name") or profile["name"] or "").strip()
    encoded_avatar = row.get("avatar_data")
    mime_type = row.get("avatar_mime_type")
    if encoded_avatar:
        try:
            raw_avatar = base64.b64decode(str(encoded_avatar), validate=True)
            avatar, detected_type = validate_profile_avatar(raw_avatar, mime_type)
            profile["avatar_bytes"] = avatar
            profile["avatar_mime_type"] = detected_type
        except (ValueError, binascii.Error):
            pass
    return profile


def save_user_profile(
    store: Any,
    user_id: str | None,
    name: object,
    *,
    avatar_bytes: bytes | None = None,
    avatar_mime_type: str | None = None,
    fallback: dict[str, Any] | None = None,
    email: str | None = None,
) -> dict[str, Any]:
    """Prepare a profile update and persist it when a licensed identity is available."""
    previous = dict(fallback or {})
    normalized_name = " ".join(str(name or "").split())[:100]
    if not normalized_name:
        normalized_name = " ".join(str(previous.get("name", "") or "").split())[:100]
    current_avatar = previous.get("avatar_bytes")
    current_mime_type = previous.get("avatar_mime_type")
    if avatar_bytes is not None:
        current_avatar, current_mime_type = validate_profile_avatar(avatar_bytes, avatar_mime_type)
    result = {
        "name": normalized_name,
        "avatar_bytes": current_avatar,
        "avatar_mime_type": current_mime_type,
        "persisted": False,
    }
    upsert = getattr(store, "upsert_user_profile", None)
    if not user_id or not callable(upsert):
        return result
    payload = {
        "license_id": str(user_id),
        "email": str(email or "").strip().casefold(),
        "display_name": normalized_name,
        "avatar_data": base64.b64encode(current_avatar).decode("ascii") if current_avatar else None,
        "avatar_mime_type": current_mime_type,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        upsert(payload)
        result["persisted"] = True
    except Exception:
        pass
    return result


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
