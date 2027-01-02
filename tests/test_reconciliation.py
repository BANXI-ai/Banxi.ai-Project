import pandas as pd

from banxi.reconciliation import reconcile_transactions


def transactions(rows):
    return pd.DataFrame(rows, columns=["fecha", "descripcion", "monto"])


def test_reconciliation_prefers_exact_match_over_an_earlier_tolerance_candidate():
    bank = transactions([("2026-01-10", "Banco", 100.0)])
    ledger = transactions([
        ("2026-01-10", "Auxiliar dentro de monto", 101.0),
        ("2026-01-10", "Auxiliar exacto", 100.0),
    ])

    result = reconcile_transactions(bank, ledger, amount_tolerance=1.0)

    matched = result["conciliados"].iloc[0]
    assert matched["Descripción_Libros"] == "Auxiliar exacto"
    assert matched["Método"] == "Exacta"
    assert matched["Estado"] == "Conciliado exacto"
    assert result["resumen"]["exactos"] == 1
    assert result["resumen"]["asistidos"] == 0


def test_reconciliation_marks_amount_and_date_tolerance_match_for_review():
    bank = transactions([("2026-01-10", "Banco", 100.0)])
    ledger = transactions([("2026-01-11", "Auxiliar", 104.0)])

    result = reconcile_transactions(
        bank, ledger, amount_tolerance=5.0, date_tolerance_days=1,
    )

    matched = result["conciliados"].iloc[0]
    assert matched["Método"] == "Asistida por tolerancia"
    assert matched["Estado"] == "Asistido · requiere revisión"
    assert matched["Diferencia_días"] == 1
    assert result["resumen"]["asistidos"] == 1


def test_reconciliation_percent_tolerance_includes_boundary_and_day_boundary():
    bank = transactions([("2026-01-10", "Banco", 1000.0)])
    ledger = transactions([("2026-01-12", "Auxiliar", 1010.0)])

    result = reconcile_transactions(
        bank,
        ledger,
        amount_tolerance=1.0,
        amount_tolerance_mode="percent",
        date_tolerance_days=2,
    )

    assert len(result["conciliados"]) == 1
    assert result["conciliados"].iloc[0]["Método"] == "Asistida por tolerancia"


def test_reconciliation_leaves_rows_unmatched_outside_either_tolerance():
    bank = transactions([("2026-01-10", "Banco", 100.0)])
    ledger = transactions([("2026-01-12", "Auxiliar", 105.01)])

    result = reconcile_transactions(
        bank, ledger, amount_tolerance=5.0, date_tolerance_days=1,
    )

    assert result["conciliados"].empty
    assert len(result["solo_en_banco"]) == 1
    assert len(result["solo_en_libros"]) == 1
    assert result["resumen"]["asistidos"] == 0
