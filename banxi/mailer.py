"""Optional license delivery via Resend or SMTP, with a safe dry-run fallback."""

from __future__ import annotations

import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Any
from urllib.request import Request, urlopen

from .billing import _get_setting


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
) -> dict[str, Any]:
    """Send a license or report dry-run without logging the access code."""
    environment = os.environ if env is None else env
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}
    expiry = expires_at.isoformat() if isinstance(expires_at, datetime) else str(expires_at)
    subject = "Tu código de acceso BANXI"
    body = (
        "Hola,\n\n"
        f"Tu código de acceso BANXI es: {code}\n"
        f"Vence el: {expiry}\n\n"
        "Guarda este código y compártelo solo con las personas autorizadas."
    )
    resend_key = _get_setting("BANXI_RESEND_API_KEY", environment, secrets)
    sender = _get_setting("BANXI_MAIL_FROM", environment, secrets) or "BANXI <onboarding@resend.dev>"
    if resend_key:
        import json

        request = Request(
            "https://api.resend.com/emails",
            data=json.dumps({"from": sender, "to": [email], "subject": subject, "text": body}).encode("utf-8"),
            method="POST",
            headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=timeout) as response:
            response.read()
        return {"sent": True, "mode": "resend", "recipient": _mask_email(email), "expires_at": expiry}

    host = _get_setting("BANXI_SMTP_HOST", environment, secrets)
    username = _get_setting("BANXI_SMTP_USERNAME", environment, secrets)
    password = _get_setting("BANXI_SMTP_PASSWORD", environment, secrets)
    if host and username and password:
        port_text = _get_setting("BANXI_SMTP_PORT", environment, secrets) or "587"
        try:
            port = int(port_text)
        except ValueError as exc:
            raise ValueError("BANXI_SMTP_PORT debe ser un puerto numérico.") from exc
        message = EmailMessage()
        message["From"] = sender
        message["To"] = email
        message["Subject"] = subject
        message.set_content(body)
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            client.starttls()
            client.login(username, password)
            client.send_message(message)
        return {"sent": True, "mode": "smtp", "recipient": _mask_email(email), "expires_at": expiry}

    return {
        "sent": False,
        "mode": "dry_run",
        "recipient": _mask_email(email),
        "expires_at": expiry,
        "message": "Mailer sin credenciales; el código no se envió ni se registró en logs.",
    }
