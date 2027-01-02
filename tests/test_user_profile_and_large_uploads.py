from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from banxi.config import MAX_UPLOAD_BYTES, RECOMMENDED_UPLOAD_BYTES
from banxi.export import build_excel_report
from banxi.journal import build_technical_audit
from banxi.paquete1 import evaluate_upload_limit
from banxi.user_profile import build_user_profile


MIB = 1024 * 1024


def test_user_profile_helper_uses_tax_profile_and_never_shows_access_code():
    profile = build_user_profile(
        "  Ana   Pérez ",
        {"nombre": "Perfil Bogotá", "empresa": "Comercial ABC", "regimen": "Ordinario"},
        session_active=True,
        has_avatar=True,
    )

    assert profile == {
        "name": "Ana Pérez",
        "initials": "AP",
        "company": "Comercial ABC",
        "regime": "Ordinario",
        "tax_profile": "Perfil Bogotá",
        "session": "Sesión activa · código validado",
        "has_avatar": True,
        "plan": "Acceso BANXI (código)",
        "plan_status": "active",
        "expires_at": "Sin vencimiento registrado",
    }


def test_user_profile_formats_license_expiry_as_a_readable_date():
    profile = build_user_profile("Ana Pérez", expires_at="2027-01-09T18:30:00+00:00")
    assert profile["expires_at"] == "09/01/2027"


def test_upload_limit_recommends_batches_above_15_mib_and_allows_up_to_100_mib():
    at_recommended_limit = evaluate_upload_limit(RECOMMENDED_UPLOAD_BYTES)
    just_over_recommended = evaluate_upload_limit(RECOMMENDED_UPLOAD_BYTES + 1)
    at_maximum = evaluate_upload_limit(MAX_UPLOAD_BYTES, batch_accepted=True)

    assert not at_recommended_limit.exceeded
    assert not at_recommended_limit.batch_required
    assert not just_over_recommended.exceeded
    assert just_over_recommended.batch_required
    assert not just_over_recommended.batch_accepted
    assert not at_maximum.exceeded
    assert at_maximum.batch_required and at_maximum.batch_accepted


def test_upload_limit_rejects_more_than_100_mib():
    limit = evaluate_upload_limit(MAX_UPLOAD_BYTES + 1, batch_accepted=True)

    assert limit.exceeded
    assert limit.batch_required
    assert limit.batch_accepted


def test_large_file_size_and_acceptance_are_recorded_in_audit_and_excel():
    context = {
        "file_size_mib": 48.25,
        "recommended_upload_mib": 15.0,
        "batch_required": True,
        "batch_accepted": True,
        "warnings": ["Archivo por encima del umbral recomendado de 15 MiB."],
    }
    audit = dict(build_technical_audit([], context))
    transactions = pd.DataFrame({
        "fecha": [pd.Timestamp("2026-01-01")],
        "descripcion": ["Compra"],
        "monto": [-1000.0],
        "categoria": ["Otros gastos"],
    })
    workbook = load_workbook(BytesIO(build_excel_report(transactions, audit_context=context)), data_only=False)

    assert audit["Tamaño de archivo (MiB)"] == 48.25
    assert audit["Lote requerido por tamaño"] == "Sí"
    assert audit["Aceptación de procesamiento por lotes"] == "Sí"
    assert workbook.sheetnames == ["Movimientos", "Resumen", "Asientos_Contables", "Soporte_Tecnico", "Resumen_Valores"]
    support_values = {
        workbook["Soporte_Tecnico"].cell(row=row, column=1).value:
        workbook["Soporte_Tecnico"].cell(row=row, column=2).value
        for row in range(1, workbook["Soporte_Tecnico"].max_row + 1)
    }
    assert support_values["Tamaño de archivo (MiB)"] == 48.25
    assert support_values["Lote requerido por tamaño"] == "Sí"
    assert support_values["Aceptación de procesamiento por lotes"] == "Sí"

