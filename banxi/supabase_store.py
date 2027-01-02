"""Optional Supabase REST persistence for BANXI billing records.

The requests dependency is loaded only when Supabase credentials exist. If
configuration is absent, callers receive the same process-local store used by
the current billing flow.
"""

from __future__ import annotations

import os
import logging
import threading
import uuid
from typing import Any

from .billing import MemoryBillingStore, SupabaseBillingStore

logger = logging.getLogger(__name__)


def _setting(name: str, aliases: tuple[str, ...], env: Any, secrets: Any) -> str:
    for key in (name, *aliases):
        value = str(env.get(key, "") or "").strip()
        if value:
            return value
    try:
        for key in (name, *aliases):
            value = str((secrets.get(key, "") if secrets else "") or "").strip()
            if value:
                return value
    except Exception:
        pass
    return ""


class SupabaseStore(SupabaseBillingStore):
    """REST adapter that maps Supabase rows to the billing service contract."""

    def __init__(self, url: str, service_role_key: str, *, requester=None, timeout: float = 8.0) -> None:
        normalized_url = str(url or "").strip().rstrip("/")
        super().__init__(normalized_url, service_role_key, timeout=timeout)
        try:
            import requests
        except ImportError as exc:
            raise RuntimeError("El adaptador Supabase requiere el paquete requests.") from exc
        self.base_url = normalized_url + "/rest/v1"
        self.service_role_key = service_role_key
        self.timeout = timeout
        self.requester = requester or requests

    def _request(self, method: str, table: str, *, params: dict[str, str] | None = None, payload: dict[str, Any] | None = None, prefer: str = "return=representation") -> list[dict[str, Any]]:
        response = None
        try:
            response = self.requester.request(
                method,
                f"{self.base_url}/{table}",
                params=params,
                json=payload,
                timeout=self.timeout,
                headers={
                    "apikey": self.service_role_key,
                    "Authorization": f"Bearer {self.service_role_key}",
                    "Content-Type": "application/json",
                    "Prefer": prefer,
                },
            )
            response.raise_for_status()
            data = response.json() if response.content else []
        except Exception as exc:
            status_code = getattr(response, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
            response_body = getattr(response, "text", "") or getattr(getattr(exc, "response", None), "text", "")
            safe_body = str(response_body).replace(self.service_role_key, "[REDACTED]")[:2000] if self.service_role_key else str(response_body)[:2000]
            if status_code is not None:
                logger.error("Supabase %s %s HTTP %s PostgREST body=%s", method, table, status_code, safe_body or "<vacío>")
                detail = safe_body.strip() or "PostgREST no devolvió detalles del error."
                raise RuntimeError(f"Supabase rechazó {method} {table} con HTTP {status_code}: {detail}") from exc
            logger.error("Supabase %s %s falló sin respuesta HTTP (%s)", method, table, type(exc).__name__)
            raise RuntimeError(f"No se pudo conectar con Supabase para {table}; revisa SUPABASE_URL y la conectividad.") from exc
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []

    @staticmethod
    def _payment_row(row: dict[str, Any]) -> dict[str, Any]:
        return {
            **row,
            "customer_email": row.get("email", row.get("customer_email", "")),
            "payment_reference": row.get("payment_reference", ""),
        }

    @staticmethod
    def _license_row(row: dict[str, Any]) -> dict[str, Any]:
        return {
            **row,
            "customer_email": row.get("email", row.get("customer_email", "")),
            "status": "active" if row.get("active") is True else "revoked",
        }

    def create_payment_request(self, request: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "id": request["id"],
            "plan_id": request["plan_id"],
            "email": request.get("customer_email", request.get("email", "")),
            "user_name": request.get("user_name"),
            "payment_reference": request.get("payment_reference", ""),
            "amount_cop": int(request["amount_cop"]),
            "status": request.get("status", "pending_manual_review"),
            "created_at": request["created_at"],
        }
        rows = self._request("POST", "payment_requests", payload=payload)
        if not rows:
            raise RuntimeError("Supabase no devolvió la solicitud de pago creada.")
        return self._payment_row(rows[0])

    def get_payment_request(self, request_id: str) -> dict[str, Any] | None:
        rows = self._request("GET", "payment_requests", params={"id": f"eq.{request_id}", "select": "*", "limit": "1"})
        return self._payment_row(rows[0]) if rows else None

    def list_pending_payment_requests(self) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "payment_requests",
            params={"status": "eq.pending_manual_review", "select": "*", "order": "created_at.asc"},
        )
        return [self._payment_row(row) for row in rows]

    def update_payment_request(self, request_id: str, changes: dict[str, Any], expected_status: str | None = None) -> dict[str, Any] | None:
        params = {"id": f"eq.{request_id}", "select": "*"}
        if expected_status:
            params["status"] = f"eq.{expected_status}"
        rows = self._request("PATCH", "payment_requests", params=params, payload=changes)
        return self._payment_row(rows[0]) if rows else None

    def reject_payment_request(self, request_id: str, *, reviewer: str = "BANXI admin", now: str | None = None) -> dict[str, Any] | None:
        from datetime import datetime, timezone

        return self.update_payment_request(
            request_id,
            {"status": "rejected", "reviewed_by": reviewer, "reviewed_at": now or datetime.now(timezone.utc).isoformat()},
            expected_status="pending_manual_review",
        )

    def insert_license(self, license_record: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "id": license_record["id"],
            "payment_request_id": license_record["payment_request_id"],
            "code": license_record["code"],
            "plan_id": license_record["plan_id"],
            "email": license_record.get("customer_email", license_record.get("email", "")),
            "user_name": license_record.get("user_name"),
            "expires_at": license_record["expires_at"],
            "active": license_record.get("status") == "active",
            "created_at": license_record["created_at"],
        }
        rows = self._request("POST", "licenses", payload=payload)
        if not rows:
            existing = self.get_license_by_code(str(payload["code"]))
            if existing:
                return existing
            raise RuntimeError("Supabase no devolvió la licencia creada.")
        return self._license_row(rows[0])

    def get_license_by_code(self, code: str) -> dict[str, Any] | None:
        rows = self._request("GET", "licenses", params={"code": f"eq.{code}", "select": "*", "limit": "1"})
        return self._license_row(rows[0]) if rows else None

    def get_license(self, license_id: str) -> dict[str, Any] | None:
        rows = self._request("GET", "licenses", params={"id": f"eq.{license_id}", "select": "*", "limit": "1"})
        return self._license_row(rows[0]) if rows else None

    def find_license(self, identifier: str) -> dict[str, Any] | None:
        try:
            uuid.UUID(str(identifier))
        except (TypeError, ValueError, AttributeError):
            return self.get_license_by_code(identifier)
        return self.get_license(identifier)

    def get_user_profile(self, license_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "user_profiles",
            params={"license_id": f"eq.{license_id}", "select": "*", "limit": "1"},
        )
        return rows[0] if rows else None

    def upsert_user_profile(self, profile: dict[str, Any]) -> dict[str, Any] | None:
        rows = self._request(
            "POST",
            "user_profiles",
            params={"on_conflict": "license_id"},
            payload=profile,
            prefer="resolution=merge-duplicates,return=representation",
        )
        return rows[0] if rows else None


def get_store(*, env: Any = None, secrets: Any = None):
    """Choose Supabase from env/secrets; preserve the in-memory fallback."""
    environment = os.environ if env is None else env
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}
    url = _setting("SUPABASE_URL", ("BANXI_SUPABASE_URL",), environment, secrets)
    key = _setting("SUPABASE_SERVICE_ROLE_KEY", ("BANXI_SUPABASE_SERVICE_ROLE_KEY",), environment, secrets)
    if url and key:
        try:
            return SupabaseStore(url, key)
        except RuntimeError:
            pass
    global _FALLBACK_STORE
    if "_FALLBACK_STORE" not in globals():
        with _FALLBACK_LOCK:
            if "_FALLBACK_STORE" not in globals():
                _FALLBACK_STORE = MemoryBillingStore()
    return _FALLBACK_STORE


_FALLBACK_LOCK = threading.Lock()
