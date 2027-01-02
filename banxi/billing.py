"""Manual payment requests and short-lived BANXI licenses."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .plans import get_plan

PAYMENT_PENDING = "pending_manual_review"
PAYMENT_APPROVED = "approved"
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_DEFAULT_MEMORY_STORE: "MemoryBillingStore | None" = None
_STORE_LOCK = threading.Lock()


def _get_setting(name: str, env: dict[str, str], secrets: Any) -> str:
    value = str(env.get(name, "") or "").strip()
    if value:
        return value
    try:
        candidate = secrets.get(name, "") if secrets else ""
    except Exception:
        candidate = ""
    return str(candidate or "").strip()


def get_nequi_payment_details(
    *, env: dict[str, str] | None = None, secrets: Any = None
) -> dict[str, str]:
    """Read Nequi details from configuration, using neutral placeholders."""
    environment = os.environ if env is None else env
    if secrets is None:
        try:
            import streamlit as st

            secrets = st.secrets
        except Exception:
            secrets = {}
    return {
        "number": _get_setting("BANXI_NEQUI_NUMBER", environment, secrets)
        or "Número Nequi pendiente de configuración",
        "holder_name": _get_setting("BANXI_NEQUI_HOLDER_NAME", environment, secrets)
        or "Titular BANXI por confirmar",
    }


class BillingStore(Protocol):
    def create_payment_request(self, request: dict[str, Any]) -> dict[str, Any]: ...
    def get_payment_request(self, request_id: str) -> dict[str, Any] | None: ...
    def list_pending_payment_requests(self) -> list[dict[str, Any]]: ...
    def update_payment_request(self, request_id: str, changes: dict[str, Any], expected_status: str | None = None) -> dict[str, Any] | None: ...
    def reject_payment_request(self, request_id: str, *, reviewer: str = "BANXI admin", now: str | None = None) -> dict[str, Any] | None: ...
    def insert_license(self, license_record: dict[str, Any]) -> dict[str, Any]: ...
    def get_license_by_code(self, code: str) -> dict[str, Any] | None: ...
    def get_license(self, license_id: str) -> dict[str, Any] | None: ...
    def find_license(self, identifier: str) -> dict[str, Any] | None: ...


class MemoryBillingStore:
    """Process-local fallback used when Supabase is not configured."""

    def __init__(self) -> None:
        self.payment_requests: dict[str, dict[str, Any]] = {}
        self.licenses: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def create_payment_request(self, request: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.payment_requests[request["id"]] = dict(request)
            return dict(request)

    def get_payment_request(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self.payment_requests.get(str(request_id))
            return dict(item) if item else None

    def list_pending_payment_requests(self) -> list[dict[str, Any]]:
        with self._lock:
            pending = [dict(item) for item in self.payment_requests.values() if item.get("status") == PAYMENT_PENDING]
        return sorted(pending, key=lambda item: str(item.get("created_at", "")))

    def reject_payment_request(self, request_id: str, *, reviewer: str = "BANXI admin", now: str | None = None) -> dict[str, Any] | None:
        return self.update_payment_request(
            request_id,
            {"status": "rejected", "reviewed_by": reviewer, "reviewed_at": now or datetime.now(timezone.utc).isoformat()},
            expected_status=PAYMENT_PENDING,
        )

    def update_payment_request(self, request_id: str, changes: dict[str, Any], expected_status: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            item = self.payment_requests.get(str(request_id))
            if item is None or (expected_status and item.get("status") != expected_status):
                return None
            item.update(changes)
            return dict(item)

    def insert_license(self, license_record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if any(item.get("code") == license_record["code"] for item in self.licenses.values()):
                raise ValueError("El código de licencia ya existe.")
            if any(item.get("payment_request_id") == license_record.get("payment_request_id") for item in self.licenses.values()):
                existing = next(item for item in self.licenses.values() if item.get("payment_request_id") == license_record.get("payment_request_id"))
                return dict(existing)
            self.licenses[license_record["id"]] = dict(license_record)
            return dict(license_record)

    def get_license_by_code(self, code: str) -> dict[str, Any] | None:
        with self._lock:
            item = next((row for row in self.licenses.values() if row.get("code") == code), None)
            return dict(item) if item else None

    def get_license(self, license_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self.licenses.get(str(license_id))
            return dict(item) if item else None

    def find_license(self, identifier: str) -> dict[str, Any] | None:
        return self.get_license(identifier) or self.get_license_by_code(identifier)


class SupabaseBillingStore:
    """Small Supabase REST adapter; use a server-side service role secret."""

    def __init__(self, url: str, service_key: str, *, timeout: float = 8.0) -> None:
        self.base_url = url.rstrip("/") + "/rest/v1"
        self.service_key = service_key
        self.timeout = timeout

    def _call(self, method: str, table: str, *, query: dict[str, str] | None = None, body: dict | None = None, prefer: str = "return=representation") -> list[dict[str, Any]]:
        url = f"{self.base_url}/{table}"
        if query:
            url += "?" + urlencode(query)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(
            url,
            data=payload,
            method=method,
            headers={
                "apikey": self.service_key,
                "Authorization": f"Bearer {self.service_key}",
                "Content-Type": "application/json",
                "Prefer": prefer,
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = response.read()
        except (HTTPError, URLError, TimeoutError) as exc:
            raise RuntimeError("No se pudo completar la operación de facturación en Supabase.") from exc
        if not result:
            return []
        parsed = json.loads(result.decode("utf-8"))
        return parsed if isinstance(parsed, list) else [parsed]

    def create_payment_request(self, request: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", "payment_requests", body=request)[0]

    def get_payment_request(self, request_id: str) -> dict[str, Any] | None:
        rows = self._call("GET", "payment_requests", query={"id": f"eq.{request_id}", "select": "*", "limit": "1"})
        return rows[0] if rows else None

    def update_payment_request(self, request_id: str, changes: dict[str, Any], expected_status: str | None = None) -> dict[str, Any] | None:
        query = {"id": f"eq.{request_id}", "select": "*"}
        if expected_status:
            query["status"] = f"eq.{expected_status}"
        rows = self._call("PATCH", "payment_requests", query=query, body=changes)
        return rows[0] if rows else None

    def insert_license(self, license_record: dict[str, Any]) -> dict[str, Any]:
        rows = self._call("POST", "licenses", body=license_record)
        if rows:
            return rows[0]
        existing = self.get_license_by_code(str(license_record["code"]))
        if existing:
            return existing
        raise RuntimeError("Supabase no devolvió la licencia creada.")

    def get_license_by_code(self, code: str) -> dict[str, Any] | None:
        rows = self._call("GET", "licenses", query={"code": f"eq.{code}", "select": "*", "limit": "1"})
        return rows[0] if rows else None

    def get_license(self, license_id: str) -> dict[str, Any] | None:
        rows = self._call("GET", "licenses", query={"id": f"eq.{license_id}", "select": "*", "limit": "1"})
        return rows[0] if rows else None

    def find_license(self, identifier: str) -> dict[str, Any] | None:
        return self.get_license(identifier) or self.get_license_by_code(identifier)


def get_billing_store(*, env: dict[str, str] | None = None, secrets: Any = None) -> BillingStore:
    """Select the requests adapter or preserve the shared in-memory fallback."""
    from .supabase_store import get_store

    return get_store(env=os.environ if env is None else env, secrets=secrets)


def submit_payment_request(email: str, plan_id: str, reference: str, store: BillingStore) -> dict[str, Any]:
    """Create an auditable request without activating access automatically."""
    normalized_email = str(email or "").strip().lower()
    clean_reference = " ".join(str(reference or "").split())
    plan = get_plan(plan_id)
    if not _EMAIL_RE.fullmatch(normalized_email) or len(normalized_email) > 254:
        raise ValueError("Ingresa un correo válido.")
    if plan_id == "demo_piloto":
        clean_reference = clean_reference or "Solicitud de piloto sin pago"
    elif not clean_reference or len(clean_reference) > 120:
        raise ValueError("Ingresa una referencia de comprobante de hasta 120 caracteres.")
    if len(clean_reference) > 120:
        raise ValueError("La referencia admite hasta 120 caracteres.")
    request = {
        "id": str(uuid.uuid4()),
        "customer_email": normalized_email,
        "plan_id": plan["id"],
        "payment_reference": clean_reference,
        "amount_cop": plan["price_cop"],
        "status": PAYMENT_PENDING,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    return store.create_payment_request(request)


def approve_payment_request(
    request_id: str,
    store: BillingStore,
    *,
    now: datetime | None = None,
    code_factory=None,
    reviewer: str = "revisión manual",
) -> dict[str, Any]:
    """Approve a pending payment and issue a unique, expiring license."""
    request = store.get_payment_request(request_id)
    if request is None:
        raise ValueError("Solicitud de pago no encontrada.")
    if request.get("status") != PAYMENT_PENDING:
        raise ValueError("Solo se pueden aprobar solicitudes pendientes de revisión manual.")
    plan = get_plan(str(request.get("plan_id", "")))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    expires_at = current + timedelta(days=int(plan["days"]))
    create_code = code_factory or (lambda: "BANXI-" + uuid.uuid4().hex.upper())
    code = str(create_code()).strip()
    if len(code) < 16:
        raise ValueError("El generador debe entregar un código de licencia largo y único.")
    license_record = {
        "id": str(uuid.uuid4()),
        "payment_request_id": request["id"],
        "code": code,
        "customer_email": request["customer_email"],
        "plan_id": plan["id"],
        "status": "active",
        "created_at": current.isoformat(),
        "expires_at": expires_at.isoformat(),
    }
    license_record = store.insert_license(license_record)
    updated = store.update_payment_request(
        request["id"],
        {"status": PAYMENT_APPROVED, "reviewed_by": reviewer, "reviewed_at": current.isoformat(), "license_id": license_record["id"]},
        expected_status=PAYMENT_PENDING,
    )
    if updated is None:
        raise ValueError("La solicitud cambió de estado durante la aprobación; verifica la licencia asociada.")
    return {"payment_request": updated, "license": license_record, "expires_at": expires_at}
