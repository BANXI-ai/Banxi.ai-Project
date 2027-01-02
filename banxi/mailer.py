"""Deliver BANXI license codes through Brevo HTTP v3 or safely dry-run."""

from __future__ import annotations

import html
import logging
import os
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .billing import _get_setting

logger = logging.getLogger(__name__)
BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"
DEFAULT_APP_URL = "https://banxiai-project-neaxxfzba3ezruzqufitkt.streamlit.app"
_SPANISH_MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if local and domain else "correo oculto"


def _format_spanish_expiry(value: datetime | str) -> str:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return f"{parsed.day} de {_SPANISH_MONTHS[parsed.month - 1]} de {parsed.year}"
    except (TypeError, ValueError, IndexError):
        return str(value)


def _magic_link(base_url: str, code: str) -> str:
    parts = urlsplit(base_url.strip() or DEFAULT_APP_URL)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "codigo"]
    query.append(("codigo", str(code)))
    return urlunsplit(parts._replace(path=parts.path or "/", query=urlencode(query)))


def send_license_email(
    email: str,
    code: str,
    expires_at: datetime | str,
    *,
    env: dict[str, str] | None = None,
    secrets: Any = None,
    timeout: float = 8.0,
    requester=None,
) -> dict[str, Any]:
    """Send a license using Brevo; failures never invalidate activation."""
    environment = os.environ if env is None else env
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}

    api_key = _get_setting("BREVO_API_KEY", environment, secrets)
    sender_email = _get_setting("BANXI_EMAIL_FROM", environment, secrets)
    sender_name = _get_setting("BANXI_EMAIL_FROM_NAME", environment, secrets)
    expiry = expires_at.isoformat() if isinstance(expires_at, datetime) else str(expires_at)
    readable_expiry = _format_spanish_expiry(expires_at)
    masked_recipient = _mask_email(email)
    if not api_key or not sender_email or not sender_name:
        return {
            "sent": False,
            "mode": "dry_run",
            "recipient": masked_recipient,
            "expires_at": expiry,
            "message": "Brevo no está configurado; el código requiere entrega manual.",
        }

    try:
        if requester is None:
            import requests

            requester = requests
        app_url = _get_setting("BANXI_APP_URL", environment, secrets) or DEFAULT_APP_URL
        magic_link = _magic_link(app_url, code)
        safe_code = html.escape(str(code))
        safe_expiry = html.escape(readable_expiry)
        safe_magic_link = html.escape(magic_link, quote=True)
        payload = {
            "sender": {"name": sender_name, "email": sender_email},
            "to": [{"email": email}],
            "subject": "Tu código de acceso BANXI",
            "htmlContent": (
                "<html><body><p>Hola,</p>"
                f"<p>Tu código de acceso BANXI es: <strong>{safe_code}</strong></p>"
                f"<p>Vence el: {safe_expiry}</p>"
                f'<p><a href="{safe_magic_link}">Abrir BANXI e iniciar sesión</a></p>'
                f"<p>Enlace directo: {safe_magic_link}</p>"
                "<p>Guarda este código y compártelo solo con personas autorizadas.</p>"
                "</body></html>"
            ),
            "textContent": (
                "Hola,\n\n"
                f"Tu código de acceso BANXI es: {code}\n"
                f"Vence el: {readable_expiry}\n"
                f"Enlace directo para iniciar sesión: {magic_link}\n\n"
                "Guarda este código y compártelo solo con personas autorizadas."
            ),
        }
        response = requester.post(
            BREVO_EMAIL_ENDPOINT,
            headers={
                "api-key": api_key,
                "content-type": "application/json",
                "accept": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
    except Exception as exc:
        logger.error("Brevo email request failed without HTTP response (%s)", type(exc).__name__)
        return {
            "sent": False,
            "mode": "error",
            "recipient": masked_recipient,
            "expires_at": expiry,
            "message": "No se pudo conectar con Brevo; entrega el código manualmente.",
        }

    try:
        status_code = int(getattr(response, "status_code", 0) or 0)
    except (TypeError, ValueError):
        status_code = 0
    if not 200 <= status_code < 300:
        logger.error("Brevo email request failed: status_code=%s", status_code)
        return {
            "sent": False,
            "mode": "error",
            "recipient": masked_recipient,
            "expires_at": expiry,
            "status_code": status_code,
            "message": f"Brevo respondió HTTP {status_code}; entrega el código manualmente.",
        }
    return {"sent": True, "mode": "brevo", "recipient": masked_recipient, "expires_at": expiry}
