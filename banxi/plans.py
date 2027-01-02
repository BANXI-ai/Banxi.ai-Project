"""BANXI subscription catalog. Prices are launch references, not tax advice."""

from copy import deepcopy


PLANS = {
    "demo_piloto": {
        "id": "demo_piloto",
        "name": "Demo / Piloto",
        "term": "pilot",
        "days": 7,
        "price_cop": 0,
        "max_rows": 100,
        "puc": False,
        "tax_review": False,
        "large_file_batches": False,
        "description": "Prueba con un máximo de 100 filas.",
    },
    "contador_semanal": {
        "id": "contador_semanal",
        "name": "Contador Independiente · semanal",
        "term": "weekly",
        "days": 7,
        "price_cop": 14900,
        "max_rows": 10000,
        "puc": True,
        "tax_review": True,
        "large_file_batches": True,
        "description": "Hasta 10.000 filas por archivo.",
    },
    "contador_mensual": {
        "id": "contador_mensual",
        "name": "Contador Independiente · mensual",
        "term": "monthly",
        "days": 30,
        "price_cop": 39900,
        "max_rows": 10000,
        "puc": True,
        "tax_review": True,
        "large_file_batches": True,
        "description": "Hasta 10.000 filas por archivo.",
    },
    "pyme_semanal": {
        "id": "pyme_semanal",
        "name": "PyME / Despacho · semanal",
        "term": "weekly",
        "days": 7,
        "price_cop": 34900,
        "max_rows": 50000,
        "puc": True,
        "tax_review": True,
        "large_file_batches": True,
        "description": "Hasta 50.000 filas por archivo.",
    },
    "pyme_mensual": {
        "id": "pyme_mensual",
        "name": "PyME / Despacho · mensual",
        "term": "monthly",
        "days": 30,
        "price_cop": 89900,
        "max_rows": 50000,
        "puc": True,
        "tax_review": True,
        "large_file_batches": True,
        "description": "Hasta 50.000 filas por archivo.",
    },
}

PURCHASABLE_PLANS = {key: value for key, value in PLANS.items() if key != "demo_piloto"}


def get_plan(plan_id: str) -> dict:
    """Return a copy of a configured plan, or raise ValueError."""
    try:
        return deepcopy(PLANS[plan_id])
    except KeyError as exc:
        raise ValueError("Plan BANXI no reconocido.") from exc


def format_cop(amount: int) -> str:
    return f"${int(amount):,}".replace(",", ".") + " COP"
