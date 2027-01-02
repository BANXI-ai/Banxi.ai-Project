"""Gemini categorization with response validation and safe errors."""

import json
import math
import re
from collections.abc import Callable

import pandas as pd

from .config import (
    BATCH_SIZE,
    CATEGORIES,
    GEMINI_TIMEOUT_SECONDS,
    MAX_CATEGORIZATION_PAYLOAD_BYTES,
    MAX_CATEGORIZATION_ROWS,
    MODEL,
    PROMPT,
    is_placeholder_api_key,
)
from .errors import CategorizationError
from .privacy import mask_sensitive_identifiers
from .validation import validate_transactions


def _provider_status(exc: Exception) -> int | None:
    for value in (
        getattr(exc, "code", None),
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        try:
            if value is not None:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _provider_error(exc: Exception) -> CategorizationError:
    """Map SDK and transport failures to safe messages without echoing SDK text."""
    status = _provider_status(exc)
    detail = str(getattr(exc, "message", "") or exc).casefold()
    exception_name = type(exc).__name__.casefold()

    if status == 429 or any(term in detail for term in ("quota", "resource_exhausted", "rate limit", "too many requests")):
        return CategorizationError(
            "Gemini rechazó la solicitud por cuota o límite de uso. Revisa la cuota del proyecto.",
            kind="quota",
            status_code=status,
        )
    if status == 404 or any(term in detail for term in ("model not found", "model is unavailable", "unknown model")):
        return CategorizationError(
            "El modelo de Gemini configurado no está disponible para este proyecto o clave.",
            kind="model_unavailable",
            status_code=status,
        )
    if status in (401, 403) or any(term in detail for term in ("api key not valid", "invalid api key", "api_key_invalid", "unauthenticated")):
        return CategorizationError(
            "Gemini rechazó la clave configurada. Revisa la clave en .streamlit/secrets.toml.",
            kind="invalid_key",
            status_code=status,
        )
    if status in (408, 504) or any(term in exception_name for term in ("connect", "timeout", "network")):
        return CategorizationError(
            "No se pudo conectar con Gemini. Comprueba la conexión e inténtalo de nuevo.",
            kind="connection",
            status_code=status,
        )
    suffix = f" (HTTP {status})" if status is not None else ""
    return CategorizationError(
        f"Gemini no pudo completar la solicitud{suffix}. Inténtalo de nuevo.",
        kind="provider",
        status_code=status,
    )


def _parse_response_json(response_text: str | None):
    text = (response_text or "").strip()
    if text.startswith("```"):
        match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
        if not match:
            raise CategorizationError("Gemini devolvió una respuesta JSON inválida.", kind="invalid_response")
        text = match.group(1).strip()
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise CategorizationError("Gemini devolvió una respuesta que no es JSON válido.", kind="invalid_response") from exc


def categorize_transactions(
    transactions: pd.DataFrame,
    api_key: str,
    *,
    client=None,
    batch_size: int = BATCH_SIZE,
    progress_callback: Callable[[float], None] | None = None,
    mask_sensitive: bool = True,
    selected_modes: tuple[str, ...] | list[str] | None = None,
    timeout_seconds: float = GEMINI_TIMEOUT_SECONDS,
    batch_result_callback: Callable[[int, list[str]], None] | None = None,
) -> list[str]:
    """Categorize transactions in batches; an injected client supports offline tests."""
    validate_transactions(transactions)
    if len(transactions) > MAX_CATEGORIZATION_ROWS:
        raise CategorizationError(
            f"El piloto permite categorizar hasta {MAX_CATEGORIZATION_ROWS} movimientos por archivo.",
            kind="request_limit",
        )
    prepared_payload = [
        {
            "id": position,
            "descripcion": mask_sensitive_identifiers(row["descripcion"]) if mask_sensitive else str(row["descripcion"]),
            "monto": float(row["monto"]),
        }
        for position, (_, row) in enumerate(transactions.iterrows())
    ]
    payload_size = len(json.dumps(prepared_payload, ensure_ascii=False).encode("utf-8"))
    if payload_size > MAX_CATEGORIZATION_PAYLOAD_BYTES:
        raise CategorizationError(
            "El texto del archivo supera el tamaño máximo permitido para la categorización.",
            kind="request_limit",
        )
    if not api_key and client is None:
        raise CategorizationError(
            "No se detectó GEMINI_API_KEY. Configúrala en .streamlit/secrets.toml.",
            kind="key_missing",
        )
    if client is None and (not isinstance(api_key, str) or is_placeholder_api_key(api_key)):
        raise CategorizationError(
            "La clave configurada es un texto de ejemplo, no una clave válida de Gemini.",
            kind="invalid_key",
        )
    if batch_size < 1:
        raise CategorizationError("El tamaño del lote debe ser mayor que cero.")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise CategorizationError("El tiempo máximo de Gemini debe ser mayor que cero.")

    if client is None:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
            )
        except Exception as exc:
            raise _provider_error(exc) from exc

    results = ["Otros gastos"] * len(transactions)
    mode_guidance = {
        "Conciliación bancaria": "La conciliación se ejecuta en un módulo separado; clasifica el movimiento sin afirmar que fue conciliado.",
        "Asientos contables (PUC)": "La categoría servirá de referencia para una propuesta contable; no inventes códigos ni cuentas PUC.",
        "Revisión tributaria": "No infieras obligaciones, tarifas ni valores de impuestos a partir de la descripción.",
    }
    active_guidance = [mode_guidance[mode] for mode in (selected_modes or []) if mode in mode_guidance]
    prompt = PROMPT
    if active_guidance:
        prompt += "\nAlcance seleccionado:\n- " + "\n- ".join(active_guidance)
    try:
        for start in range(0, len(transactions), batch_size):
            batch_payload = prepared_payload[start:start + batch_size]
            batch_count = len(batch_payload)
            batch_results = ["Otros gastos"] * batch_count
            response = client.models.generate_content(
                model=MODEL,
                contents=prompt + "\nMovimientos:\n" + json.dumps(batch_payload, ensure_ascii=False),
                config={"response_mime_type": "application/json"},
            )
            items = _parse_response_json(response.text)
            if not isinstance(items, list):
                raise CategorizationError("Gemini devolvió un formato de respuesta inesperado.", kind="invalid_response")
            seen = set()
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("id"), int):
                    raise CategorizationError("Gemini devolvió un movimiento sin identificador válido.", kind="invalid_response")
                position = item["id"]
                if position < start or position >= start + batch_count or position in seen:
                    raise CategorizationError("Gemini devolvió identificadores de movimiento inconsistentes.", kind="invalid_response")
                seen.add(position)
                category = item.get("categoria")
                if category not in CATEGORIES:
                    raise CategorizationError("Gemini devolvió una categoría no permitida; esa fila pasará a respaldo.", kind="invalid_response")
                results[position] = category
                batch_results[position - start] = results[position]
            if len(seen) != batch_count:
                raise CategorizationError("Gemini omitió movimientos del lote; esas filas pasarán a respaldo.", kind="invalid_response")
            if batch_result_callback:
                batch_result_callback(start, batch_results)
            if progress_callback:
                progress_callback(min((start + batch_count) / len(transactions), 1.0))
    except CategorizationError:
        raise
    except Exception as exc:
        raise _provider_error(exc) from exc
    return results
