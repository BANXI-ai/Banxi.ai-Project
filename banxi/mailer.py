"""Deliver BANXI license codes through Brevo HTTP v3 or safely dry-run."""

from __future__ import annotations

import html
import logging
import os
from datetime import datetime
from typing import Any

from .billing import _get_setting

logger = logging.getLogger(__name__)
BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if local and domain else "correo oculto"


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
        safe_code = html.escape(str(code))
        safe_expiry = html.escape(expiry)
        payload = {
            "sender": {"name": sender_name, "email": sender_email},
            "to": [{"email": email}],
            "subject": "Tu código de acceso BANXI",
            "htmlContent": (
                "<html><body><p>Hola,</p>"
                f"<p>Tu código de acceso BANXI es: <strong>{safe_code}</strong></p>"
                f"<p>Vence el: {safe_expiry}</p>"
                "<p>Guarda este código y compártelo solo con personas autorizadas.</p>"
                "</body></html>"
            ),
            "textContent": (
                "Hola,\n\n"
                f"Tu código de acceso BANXI es: {code}\n"
                f"Vence el: {expiry}\n\n"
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
