import pytest

from banxi.puc import PUC_PRESETS, copy_puc_preset, load_puc_catalog_json, puc_code, puc_reference, serialize_puc_catalog
from banxi.tax_profiles import (
    TAX_PROFILE_PRESETS,
    load_tax_profile_json,
    serialize_tax_profile,
)


def test_puc_catalog_json_round_trip_maps_company_accounts():
    catalog = load_puc_catalog_json(
        '{"empresa":"Café Norte SAS","cuentas":{"Arriendo":{"codigo":"5120","nombre":"Arrendamientos"},"Otros gastos":"5395"}}'
    )
    loaded = load_puc_catalog_json(serialize_puc_catalog(catalog))
    assert loaded["empresa"] == "Café Norte SAS"
    assert puc_code("Arriendo", loaded) == "5120"
    assert puc_reference("Arriendo", loaded) == "5120 — Arrendamientos"
    assert puc_reference("Ventas", loaded).startswith("Clase 4")


def test_puc_catalog_preset_selection_falls_back_and_returns_independent_copy():
    preset_name = next(iter(PUC_PRESETS))
    selected = copy_puc_preset(preset_name)
    selected["cuentas"].clear()

    assert copy_puc_preset(preset_name)["cuentas"]
    assert copy_puc_preset("preset removido")["empresa"] == PUC_PRESETS[preset_name]["empresa"]
    assert copy_puc_preset("")["cuentas"]


def test_puc_catalog_rejects_unknown_categories_and_malformed_account_codes():
    with pytest.raises(ValueError, match="Categoría PUC no reconocida"):
        load_puc_catalog_json('{"empresa":"Empresa","cuentas":{"Categoría falsa":"5120"}}')
    with pytest.raises(ValueError, match="4 y 8 dígitos"):
        load_puc_catalog_json('{"empresa":"Empresa","cuentas":{"Arriendo":"51X0"}}')


def test_tax_profile_json_is_reusable_and_keeps_rates_manual_by_default():
    neutral = load_tax_profile_json(serialize_tax_profile(TAX_PROFILE_PRESETS["Perfil neutral (sin tarifas inferidas)"]))
    assert neutral["municipio"] == "Por definir"
    assert all(not rule["active"] and rule["rate_percent"] == 0 for rule in neutral["impuestos"].values())

    custom = load_tax_profile_json(
        '{"nombre":"Revisión Bogotá","municipio":"Bogotá","regimen":"Por confirmar",'
        '"impuestos":{"ReteICA":{"active":true,"rate_percent":0.8,"base_cop":0,"mode":"Adicional"}}}'
    )
    assert custom["impuestos"]["ReteICA"]["rate_percent"] == 0.8
    assert custom["impuestos"]["IVA"]["active"] is False


def test_tax_profile_rejects_unverified_out_of_range_rates():
    with pytest.raises(ValueError, match="entre 0 y 100"):
        load_tax_profile_json(
            '{"nombre":"Inválido","municipio":"Bogotá","regimen":"Por confirmar",'
            '"impuestos":{"IVA":{"active":true,"rate_percent":125,"base_cop":0,"mode":"Incluido"}}}'
        )
