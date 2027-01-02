"""BANXI Streamlit interface for reviewing and classifying bank movements."""

import hmac
from html import escape

from banxi.paquete1 import (
    MODES,
    render_bottom_export_bar,
    render_step01_mode_selector,
    render_upload_ux_gate,
)
import hashlib
from io import BytesIO
import time

import altair as alt
import pandas as pd
import streamlit as st

from banxi.access import (
    GEMINI_LAST_REQUEST_KEY,
    access_lock_remaining,
    authenticate_session,
    close_session,
    configured_access_codes,
    is_authenticated,
    mark_session_request,
    session_cooldown_remaining,
)
from banxi.billing import approve_payment_request, get_billing_store, get_nequi_payment_details, submit_payment_request
from banxi.demo import (
    DEMO_CSV,
    DEMO_FILENAME,
    categorize_demo_transactions,
    estimate_hours_saved,
    make_demo_upload,
)
from banxi.config import (
    CATEGORIES,
    GEMINI_COOLDOWN_SECONDS,
    NON_OPERATIONAL_CATEGORIES,
    PUC_REFERENTIAL_NOTE,
    RECOMMENDED_UPLOAD_BYTES,
    get_api_key,
)
from banxi.puc import PUC_PRESETS, copy_puc_preset, load_puc_catalog_json, puc_reference, serialize_puc_catalog
from banxi.streamlit_compat import stretch_width_kwargs
from banxi.tax_profiles import (
    TAX_PROFILE_PRESETS,
    copy_tax_profile,
    load_tax_profile_json,
    serialize_tax_profile,
)
from banxi.user_profile import build_user_profile, load_persisted_profile, save_user_profile
from banxi.plans import PURCHASABLE_PLANS, format_cop as format_plan_cop, get_plan
from banxi.mailer import send_license_email
from banxi.errors import BanxiError
from banxi.export import build_excel_report, build_export_filename
from banxi.ingestion import read_transaction_file
from banxi.journal import TAX_MODES, TAX_TYPES, build_journal_entries
from banxi.reconciliation import reconcile_transactions
from banxi.service import categorize, find_possible_duplicates, find_special_review_flags, find_transaction_anomalies, format_cop, format_date, prepare_transactions, summarize_financial_flows

BILLING_STORE = get_billing_store()


def obtener_api_key():
    """Compatibility wrapper retained for the original Streamlit app."""
    try:
        return get_api_key(st.secrets)
    except Exception:
        return get_api_key({})


def categorizar(movs, key):
    """Compatibility wrapper retained for the original categorization entry point."""
    progress = st.progress(0.0)
    return categorize(movs, key, progress_callback=progress.progress)["categoria"].tolist()


def _kpi(label: str, value: str, tone: str = "neutral") -> None:
    st.markdown(
        f'<div class="banxi-kpi {tone}"><span class="banxi-kpi-label">{label}</span><strong>{value}</strong><small>Valores en COP</small></div>',
        unsafe_allow_html=True,
    )


def _section_heading(number: str, title: str, detail: str = "") -> None:
    detail_markup = f'<div class="banxi-section-detail">{detail}</div>' if detail else ""
    st.markdown(
        f'<div class="banxi-section"><span class="banxi-section-number">{number}</span>'
        f'<div><div class="banxi-section-title">{title}</div>{detail_markup}</div></div>',
        unsafe_allow_html=True,
    )


def _submit_membership_code() -> None:
    valid_codes = configured_access_codes()
    candidate = st.session_state.get("banxi_membership_code", "")
    if authenticate_session(st.session_state, candidate, valid_codes, license_lookup=BILLING_STORE.find_license):
        st.session_state.pop("banxi_access_error", None)
        st.session_state.pop("banxi_magic_link_error", None)
    else:
        st.session_state["banxi_access_error"] = True
    st.session_state.pop("banxi_membership_code", None)


def _handle_magic_login() -> None:
    """Consume a license code from the email link before showing login UI."""
    try:
        candidate = str(st.query_params.get("codigo", "") or "").strip()
    except Exception:
        return
    if not candidate:
        return
    try:
        authenticated = authenticate_session(
            st.session_state,
            candidate,
            (),
            license_lookup=BILLING_STORE.find_license,
        )
    except Exception:
        authenticated = False
        st.session_state["banxi_magic_link_error"] = "No se pudo validar el enlace de acceso. Inténtalo de nuevo o pega tu código manualmente."
    if authenticated:
        st.session_state.pop("banxi_access_error", None)
        st.session_state.pop("banxi_magic_link_error", None)
    elif "banxi_magic_link_error" not in st.session_state:
        st.session_state["banxi_magic_link_error"] = "El enlace es inválido o la licencia venció. Revisa el código o solicita una renovación."
    try:
        del st.query_params["codigo"]
    except Exception:
        pass


def _render_renewal_form() -> None:
    """Collect a manual Nequi payment reference; never grant access here."""
    details = get_nequi_payment_details()
    with st.expander("Renovar / Activar plan", expanded=False):
        available_plans = {"demo_piloto": get_plan("demo_piloto"), **PURCHASABLE_PLANS}
        plan_ids = list(available_plans)
        plan_labels = {
            "demo_piloto": "Demo / Piloto ($0)",
            "contador_semanal": "Independiente · Semanal · $14.900",
            "contador_mensual": "Independiente · Mensual · $39.900",
            "pyme_semanal": "PyME · Semanal · $34.900",
            "pyme_mensual": "PyME · Mensual · $89.900",
        }
        st.caption("Precios en COP")
        plan_id = st.selectbox(
            "Plan elegido",
            plan_ids,
            format_func=lambda value: plan_labels[value],
            key="banxi_renewal_plan",
        )
        plan = available_plans[plan_id]
        period = {"weekly": "Semanal", "monthly": "Mensual", "pilot": "Piloto"}.get(plan["term"], "Plan")
        st.markdown(f"**{plan['name']}** · {period} ({plan['days']} días) · {format_plan_cop(plan['price_cop'])}")
        st.caption(f"Máximo {plan['max_rows']:,} filas · PUC {'incluido' if plan['puc'] else 'no incluido'} · revisión tributaria {'incluida' if plan['tax_review'] else 'no incluida'} · lotes >15 MiB {'incluidos' if plan['large_file_batches'] else 'no incluidos'}".replace(",", "."))
        if plan["price_cop"]:
            st.write("Transferencia manual por Nequi")
            st.code(f"Número: {details['number']}\nTitular: {details['holder_name']}")
        else:
            st.caption("El plan Demo / Piloto no tiene costo. La activación requiere revisión manual de la solicitud.")
        with st.form("banxi_payment_request_form", clear_on_submit=False):
            email = st.text_input("Correo para recibir el código", key="banxi_payment_request_email")
            reference = st.text_input("Número de comprobante o referencia Nequi", key="banxi_payment_request_reference") if plan["price_cop"] else "Solicitud de piloto sin pago"
            submitted = st.form_submit_button("Registrar pago para revisión manual", type="primary")
        if submitted:
            try:
                request = submit_payment_request(email, plan_id, reference, BILLING_STORE)
                st.session_state["banxi_last_payment_request_id"] = request["id"]
                st.success("Solicitud registrada como pendiente de revisión manual. El acceso no se activa hasta que se apruebe el pago.")
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))
        request_id = st.session_state.get("banxi_last_payment_request_id")
        if request_id:
            st.caption(f"Referencia de solicitud: {request_id} · estado pendiente de revisión manual")


def _render_admin_panel() -> None:
    """Expose payment review actions only after checking the server secret."""
    try:
        expected_password = str(st.secrets.get("BANXI_ADMIN_PASSWORD", "") or "")
    except Exception:
        expected_password = ""
    with st.expander("Panel admin BANXI", expanded=False):
        if not expected_password:
            st.caption("Panel admin no configurado.")
            return
        if not st.session_state.get("banxi_admin_authenticated"):
            with st.form("banxi_admin_password_form", clear_on_submit=True):
                submitted_password = st.text_input("Contraseña de administración", type="password", key="banxi_admin_password_input")
                submitted = st.form_submit_button("Abrir panel admin")
            if submitted:
                if hmac.compare_digest(submitted_password.encode("utf-8"), expected_password.encode("utf-8")):
                    st.session_state["banxi_admin_authenticated"] = True
                else:
                    st.error("Contraseña de administración no válida.")
            if not st.session_state.get("banxi_admin_authenticated"):
                return
        if st.button("Cerrar panel admin", key="banxi_admin_logout"):
            st.session_state.pop("banxi_admin_authenticated", None)
            st.rerun()
        st.caption("Solicitudes de pago Nequi pendientes de revisión manual")
        try:
            pending_requests = BILLING_STORE.list_pending_payment_requests()
        except Exception:
            st.error("No se pudieron consultar las solicitudes. Revisa la configuración del almacenamiento.")
            return
        if not pending_requests:
            st.info("No hay solicitudes pendientes.")
            return
        for payment_request in pending_requests:
            request_id = str(payment_request.get("id", ""))
            with st.container(border=True):
                st.write(f"Correo: {payment_request.get('customer_email', payment_request.get('email', ''))}")
                st.write(f"Plan: {payment_request.get('plan_id', '')} · Monto: {format_plan_cop(payment_request.get('amount_cop', 0))}")
                st.write(f"Referencia: {payment_request.get('payment_reference', '')}")
                st.caption(f"Solicitud {request_id} · {payment_request.get('created_at', '')}")
                approve_col, reject_col = st.columns(2)
                if approve_col.button("Aprobar y activar", key=f"banxi_admin_approve_{request_id}", type="primary"):
                    try:
                        result = approve_payment_request(request_id, BILLING_STORE, reviewer="BANXI admin")
                    except Exception:
                        st.error("No se pudo aprobar la solicitud. Revisa su estado y la conexión de almacenamiento.")
                    else:
                        license_record = result["license"]
                        try:
                            delivery = send_license_email(
                                license_record["customer_email"],
                                license_record["code"],
                                license_record["expires_at"],
                            )
                        except Exception:
                            delivery = {"mode": "error", "sent": False}
                        st.success("Pago aprobado y licencia activada.")
                        st.code(license_record["code"])
                        st.caption(f"Vence: {license_record['expires_at']}")
                        if delivery.get("sent"):
                            st.caption(f"Código enviado a {delivery.get('recipient', 'correo registrado')}.")
                        elif delivery.get("status_code"):
                            st.warning(f"Brevo respondió HTTP {delivery['status_code']}; el código no se envió. Compártelo manualmente con el cliente.")
                        else:
                            st.warning("El correo no se envió; comparte este código de forma segura con el cliente.")
                if reject_col.button("Rechazar", key=f"banxi_admin_reject_{request_id}"):
                    try:
                        rejected = BILLING_STORE.reject_payment_request(request_id, reviewer="BANXI admin")
                        if rejected is None:
                            st.warning("La solicitud ya cambió de estado.")
                        else:
                            st.success("Solicitud rechazada.")
                    except Exception:
                        st.error("No se pudo rechazar la solicitud. Revisa la conexión de almacenamiento.")


def _chart_data(frame: pd.DataFrame, category_column: str, value_column: str) -> pd.DataFrame:
    data = frame.groupby(category_column, as_index=False)[value_column].sum()
    data["valor_cop"] = data[value_column].map(format_cop)
    return data


def _filter_transactions(frame: pd.DataFrame, search: str, type_filter: str, category_filter: str) -> pd.DataFrame:
    mask = pd.Series(True, index=frame.index)
    if search.strip():
        mask &= frame["descripcion"].astype(str).str.contains(search.strip(), case=False, regex=False, na=False)
    if type_filter == "Ingresos":
        mask &= frame["monto"] > 0
    elif type_filter == "Gastos":
        mask &= frame["monto"] < 0
    if category_filter != "Todas":
        mask &= frame["categoria"] == category_filter
    return frame.loc[mask].copy()


def _render_gemini_categorization(datos: pd.DataFrame, selected_modes: list[str]) -> None:
    mask_sensitive = st.checkbox(
        "Ocultar posibles números de cuenta, NIT o cédulas antes de enviar a Gemini",
        value=True,
        key="banxi_privacy_mask",
    )
    st.info("Puedes resolver reglas y caché sin red. Gemini solo se consulta si aceptas enviar descripciones y montos pendientes.")
    acepta_envio_a_gemini = st.checkbox(
        "Acepto enviar las descripciones y los montos no resueltos a Google Gemini.",
        key="banxi_gemini_consent",
    )
    gemini_cooldown_remaining = session_cooldown_remaining(
        st.session_state,
        key=GEMINI_LAST_REQUEST_KEY,
        seconds=GEMINI_COOLDOWN_SECONDS,
    )
    if acepta_envio_a_gemini and gemini_cooldown_remaining:
        st.caption(f"Espera {gemini_cooldown_remaining} segundos antes de iniciar otra categorización.")

    def resolve(api_key: str, *, request_gemini: bool, allow_gemini: bool) -> None:
        try:
            with st.spinner("Analizando movimientos..."):
                progress = st.progress(0.0)
                categorized = categorize(
                    datos,
                    api_key,
                    progress_callback=progress.progress,
                    mask_sensitive=mask_sensitive,
                    selected_modes=selected_modes,
                    cache=st.session_state.setdefault("banxi_classification_cache", {}),
                    allow_gemini=allow_gemini,
                )
                st.session_state["datos_banxi"] = categorized
            audit = categorized.attrs.get("classification_audit", {})
            if request_gemini and api_key and (
                audit.get("Gemini", 0)
                or audit.get("motivo_fallback") not in (None, "key_missing", "not_requested")
            ):
                mark_session_request(st.session_state, key=GEMINI_LAST_REQUEST_KEY)
            reason = audit.get("motivo_fallback")
            if reason == "not_requested":
                st.info("Gemini no se consultó; las filas sin regla o caché usan 'Otros gastos'. Puedes repetir la clasificación con consentimiento.")
            elif reason == "key_missing":
                st.info("No hay clave Gemini configurada; las filas sin regla o caché usan 'Otros gastos'.")
            elif reason:
                st.warning("Gemini no resolvió todas las filas; las restantes usan 'Otros gastos'. Puedes continuar y exportar.")
            st.success("Categorización terminada. Revisa los resultados.")
        except BanxiError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Ocurrió un error al aplicar las reglas de clasificación; revisa los datos antes de exportar.")

    if st.button("Resolver con reglas locales y caché (sin Gemini)", key="banxi_classify_local"):
        resolve("", request_gemini=False, allow_gemini=False)
    if acepta_envio_a_gemini and st.button(
        "Resolver con reglas, caché y Gemini",
        type="primary",
        disabled=gemini_cooldown_remaining > 0,
        key="banxi_classify_gemini",
    ):
        resolve(obtener_api_key(), request_gemini=True, allow_gemini=True)


def _render_reconciliation(bank_transactions: pd.DataFrame) -> None:
    with st.expander("Conciliar contra auxiliar contable (opcional)", expanded=False):
        st.caption("El auxiliar se procesa en memoria. Las coincidencias por tolerancia quedan marcadas para revisión humana.")
        ledger_file = st.file_uploader(
            "Auxiliar contable CSV o Excel",
            type=["csv", "xlsx"],
            key="banxi_ledger_upload",
        )
        if ledger_file is None:
            st.session_state.pop("banxi_reconciliation_audit", None)
            return
        try:
            raw_ledger = read_transaction_file(BytesIO(ledger_file.getvalue()), ledger_file.name)
            date_options = list(raw_ledger.columns)
            date_default = next((i for i, name in enumerate(date_options) if "fecha" in str(name).casefold() or "date" in str(name).casefold()), 0)
            description_default = next((i for i, name in enumerate(date_options) if any(word in str(name).casefold() for word in ("descrip", "detalle", "concepto"))), min(1, len(date_options) - 1))
            amount_default = date_options.index("Monto") if "Monto" in date_options else min(2, len(date_options) - 1)
            columns = st.columns(3)
            ledger_date = columns[0].selectbox("Fecha del auxiliar", date_options, index=date_default, key="banxi_ledger_date_column")
            ledger_description = columns[1].selectbox("Descripción del auxiliar", date_options, index=description_default, key="banxi_ledger_description_column")
            ledger_amount = columns[2].selectbox("Monto del auxiliar", date_options, index=amount_default, key="banxi_ledger_amount_column")
            ledger_transactions = prepare_transactions(raw_ledger, ledger_date, ledger_description, ledger_amount)
            tolerance_controls = st.columns(3)
            date_tolerance_days = int(tolerance_controls[0].number_input(
                "Tolerancia de fecha (días)", min_value=0, max_value=365, value=0, step=1,
                key="banxi_reconciliation_days_tolerance",
            ))
            tolerance_label = tolerance_controls[1].selectbox(
                "Tolerancia de monto", ["Absoluta (COP)", "Porcentual (%)"],
                key="banxi_reconciliation_amount_mode",
            )
            amount_tolerance_mode = "percent" if tolerance_label == "Porcentual (%)" else "absolute"
            amount_tolerance = float(tolerance_controls[2].number_input(
                "Porcentaje permitido (%)" if amount_tolerance_mode == "percent" else "Diferencia permitida (COP)",
                min_value=0.0, value=1.0 if amount_tolerance_mode == "percent" else 0.01,
                step=0.1 if amount_tolerance_mode == "percent" else 0.01,
                key="banxi_reconciliation_amount_tolerance",
            ))
            result = reconcile_transactions(
                bank_transactions,
                ledger_transactions,
                amount_tolerance=amount_tolerance,
                amount_tolerance_mode=amount_tolerance_mode,
                date_tolerance_days=date_tolerance_days,
            )
        except BanxiError as exc:
            st.error(str(exc))
            return

        bridge = result["puente_saldos"]
        reconciliation_summary = result["resumen"]
        tolerance_description = (
            f"{amount_tolerance:g}%" if amount_tolerance_mode == "percent"
            else f"COP {amount_tolerance:,.2f}"
        )
        st.session_state["banxi_reconciliation_audit"] = {
            "reglas": (
                "Emparejamiento uno a uno; primero coincidencia exacta, luego fecha dentro de "
                f"{date_tolerance_days} día(s) y diferencia de monto hasta {tolerance_description}. "
                "Todo emparejamiento asistido requiere revisión humana."
            ),
            "resultado": "Cuadra" if bridge["Cuadra"] else "Diferencia pendiente de explicar",
            "conciliados": reconciliation_summary["conciliados"],
            "exactos": reconciliation_summary["exactos"],
            "asistidos": reconciliation_summary["asistidos"],
            "solo_en_banco": len(result["solo_en_banco"]),
            "solo_en_libros": len(result["solo_en_libros"]),
            "diferencia_cop": bridge["Diferencia_banco_menos_libros_COP"],
            "modo_monto": "Porcentual (%)" if amount_tolerance_mode == "percent" else "Absoluta (COP)",
            "tolerancia_monto": amount_tolerance,
            "tolerancia_dias": date_tolerance_days,
        }
        metrics = st.columns(5)
        metrics[0].metric("Conciliados", f"{reconciliation_summary['conciliados']:,}")
        metrics[1].metric("Exactos", f"{reconciliation_summary['exactos']:,}")
        metrics[2].metric("Asistidos · revisar", f"{reconciliation_summary['asistidos']:,}")
        metrics[3].metric("Solo en banco", f"{len(result['solo_en_banco']):,}")
        metrics[4].metric("Solo en libros", f"{len(result['solo_en_libros']):,}")
        bridge_view = pd.DataFrame({
            "Concepto": [
                "Movimiento neto del banco",
                "Movimiento neto de libros",
                "Diferencia banco menos libros",
                "Pendiente solo en banco",
                "Pendiente solo en libros",
                "Diferencia explicada por no conciliados",
            ],
            "COP": [
                format_cop(bridge["Movimiento_neto_banco_COP"]),
                format_cop(bridge["Movimiento_neto_libros_COP"]),
                format_cop(bridge["Diferencia_banco_menos_libros_COP"]),
                format_cop(bridge["Pendiente_solo_banco_COP"]),
                format_cop(bridge["Pendiente_solo_libros_COP"]),
                format_cop(bridge["Diferencia_explicada_por_no_conciliados_COP"]),
            ],
        })
        st.markdown("**Puente de saldos del periodo**")
        st.caption(f"Método: exacto primero; luego tolerancia de {date_tolerance_days} día(s) y {tolerance_description}.")
        st.dataframe(bridge_view, **stretch_width_kwargs(st.dataframe), hide_index=True)
        st.caption("Neto conciliado dentro de tolerancia." if bridge["Cuadra"] else "El neto del banco y los libros presenta diferencia.")
        for key, title in (("conciliados", "Conciliados"), ("solo_en_banco", "Solo en banco"), ("solo_en_libros", "Solo en libros")):
            table = result[key]
            if not table.empty:
                with st.expander(f"{title} · {len(table)}"):
                    st.dataframe(table, **stretch_width_kwargs(st.dataframe), hide_index=True)


def _render_puc_catalog() -> dict:
    with st.expander("Catálogo PUC por empresa", expanded=False):
        preset_names = list(PUC_PRESETS)
        if preset_names:
            preset_name = st.selectbox(
                "Preset PUC de ejemplo",
                preset_names,
                key="banxi_puc_preset",
            )
        else:
            preset_name = None
            st.caption("No hay presets PUC configurados; se usará el catálogo referencial BANXI.")
        catalog = copy_puc_preset(preset_name)
        uploaded = st.file_uploader(
            "Cargar catálogo PUC de empresa (JSON)",
            type=["json"],
            key="banxi_puc_catalog_upload",
        )
        if uploaded is not None:
            try:
                catalog = load_puc_catalog_json(uploaded.getvalue())
                st.success(f"Catálogo cargado para {catalog['empresa']}.")
            except (ValueError, UnicodeDecodeError) as exc:
                st.error(str(exc))
        st.session_state["banxi_active_puc_company"] = catalog.get("empresa", "Empresa por definir")
        st.caption("Los presets son ejemplos editables; valida códigos y nombres con el plan de cuentas de la empresa.")
        st.download_button(
            "Descargar catálogo PUC seleccionado",
            data=serialize_puc_catalog(catalog),
            file_name="BANXI_catalogo_PUC.json",
            mime="application/json",
            key="banxi_puc_catalog_download",
        )
    return catalog


def _render_tax_configuration(transactions: pd.DataFrame, puc_catalog: dict | None = None) -> tuple[dict, dict]:
    tax_configs = st.session_state.setdefault("banxi_tax_configs", {})
    with st.expander("Impuestos manuales y vista previa contable", expanded=False):
        st.caption("El perfil solo prellena datos manuales. No determina obligaciones ni tarifas legales; cada regla y cálculo queda pendiente de revisión contable/tributaria.")
        preset_name = st.selectbox("Perfil tributario reutilizable", list(TAX_PROFILE_PRESETS), key="banxi_tax_profile_preset")
        tax_profile = copy_tax_profile(TAX_PROFILE_PRESETS[preset_name])
        uploaded_profile = st.file_uploader("Cargar perfil tributario JSON", type=["json"], key="banxi_tax_profile_upload")
        if uploaded_profile is not None:
            try:
                tax_profile = load_tax_profile_json(uploaded_profile.getvalue())
                st.success(f"Perfil cargado: {tax_profile['nombre']}.")
            except (ValueError, UnicodeDecodeError) as exc:
                st.error(str(exc))
        profile_key = hashlib.sha256(serialize_tax_profile(tax_profile)).hexdigest()[:10]
        municipality = st.text_input(
            "Municipio del perfil",
            value=tax_profile["municipio"],
            key=f"banxi_tax_profile_municipality_{profile_key}",
        )
        regime = st.text_input(
            "Régimen (confirmar con contador)",
            value=tax_profile["regimen"],
            key=f"banxi_tax_profile_regime_{profile_key}",
        )
        tax_profile["municipio"] = municipality.strip()
        tax_profile["regimen"] = regime.strip()
        st.download_button(
            "Descargar perfil tributario actual",
            data=serialize_tax_profile(tax_profile),
            file_name="BANXI_perfil_tributario.json",
            mime="application/json",
            key=f"banxi_tax_profile_download_{profile_key}",
        )
        profile_metadata = {
            "nombre": tax_profile["nombre"],
            "empresa": (puc_catalog or {}).get("empresa", tax_profile.get("empresa", "")),
            "municipio": municipality.strip(),
            "regimen": regime.strip(),
        }
        st.session_state["banxi_active_tax_profile"] = profile_metadata
        scope = st.selectbox("Aplicar regla a", ["Categoría completa", "Un movimiento"], key="banxi_tax_scope")
        if scope == "Categoría completa":
            target = st.selectbox("Categoría", CATEGORIES, key="banxi_tax_category_target")
            scope_key = f"category:{target}"
            default_base = 0.0
        else:
            row_options = {
                f"Movimiento {position + 1:03d} · {format_date(row['fecha'])} · {str(row['descripcion'])[:48]}": index
                for position, (index, row) in enumerate(transactions.iterrows())
            }
            selected_row = st.selectbox("Movimiento", list(row_options), key="banxi_tax_row_target")
            row_index = row_options[selected_row]
            scope_key = f"row:{row_index}"
            default_base = abs(float(transactions.at[row_index, "monto"]))

        current_settings = tax_configs.get(scope_key, {})
        key_suffix = hashlib.sha256(f"{scope_key}:{profile_key}".encode("utf-8")).hexdigest()[:10]
        configured_rules = {}
        for tax_name in TAX_TYPES:
            saved = current_settings.get(tax_name, {}) if isinstance(current_settings, dict) else {}
            current = saved or tax_profile["impuestos"].get(tax_name, {})
            controls = st.columns([1.0, 1.0, 1.5, 1.0])
            active = controls[0].checkbox(
                f"Activar {tax_name}",
                value=bool(current.get("active", False)),
                key=f"banxi_tax_{key_suffix}_{tax_name}_active",
            )
            rate = controls[1].number_input(
                "Tarifa %",
                min_value=0.0,
                max_value=100.0,
                value=float(current.get("rate_percent", 0.0)),
                step=0.1,
                key=f"banxi_tax_{key_suffix}_{tax_name}_rate",
            )
            base = controls[2].number_input(
                "Base COP (0 = monto del movimiento)",
                min_value=0.0,
                value=float(current.get("base_cop", default_base)),
                step=1000.0,
                key=f"banxi_tax_{key_suffix}_{tax_name}_base",
            )
            mode = controls[3].selectbox(
                "Modo",
                TAX_MODES,
                index=TAX_MODES.index(current.get("mode", "Adicional")) if current.get("mode", "Adicional") in TAX_MODES else 1,
                key=f"banxi_tax_{key_suffix}_{tax_name}_mode",
            )
            configured_rules[tax_name] = {
                "active": active,
                "rate_percent": rate,
                "base_cop": base,
                "mode": mode,
            }

        if st.button("Guardar regla de impuestos", key=f"banxi_tax_save_{key_suffix}"):
            tax_configs[scope_key] = configured_rules
            st.session_state["banxi_tax_configs"] = tax_configs
            st.success("Regla guardada para esta sesión.")
        if tax_configs:
            saved_labels = {
                key: f"{key} · " + ", ".join(
                    f"{name} {rule.get('rate_percent', 0):g}% {rule.get('mode', '')}"
                    for name, rule in value.items() if rule.get("active")
                )
                for key, value in tax_configs.items()
            }
            st.dataframe(pd.DataFrame({"Reglas guardadas": list(saved_labels.values())}), **stretch_width_kwargs(st.dataframe), hide_index=True)
            remove_key = st.selectbox("Regla para retirar", list(saved_labels), format_func=lambda key: saved_labels[key], key="banxi_tax_remove_target")
            if st.button("Retirar regla seleccionada", key="banxi_tax_remove_button"):
                tax_configs.pop(remove_key, None)
                st.session_state["banxi_tax_configs"] = tax_configs
                st.rerun()

        entries = build_journal_entries(transactions, tax_configs, puc_catalog)
        if entries:
            preview_lines = []
            for entry in entries[:5]:
                for line in entry["lineas"]:
                    preview_lines.append({"Asiento_ID": entry["asiento_id"], **line})
            if preview_lines:
                st.markdown("**Vista previa de líneas contables**")
                st.dataframe(pd.DataFrame(preview_lines), **stretch_width_kwargs(st.dataframe), hide_index=True)
    return tax_configs, profile_metadata


st.set_page_config(page_title="BANXI | Finanzas claras", layout="wide")
from banxi.paquete1 import aplicar_fix_uploader_clic, render_bottom_export_bar
aplicar_fix_uploader_clic()
st.markdown(
    """
    <style>
      :root {color-scheme: dark;}
      html, body, [class*="stApp"] {font-family: Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; font-feature-settings: "tnum";}
      .stApp {background:radial-gradient(ellipse 60% 28% at 8% 0%,rgba(34,211,238,.045),transparent 70%),radial-gradient(ellipse 65% 34% at 92% 0%,rgba(99,102,241,.075),transparent 72%),#090D14;color:#F8FAFC;}
      [data-testid="stDataFrame"] *, [data-testid="stTable"] *, input, button {font-variant-numeric: tabular-nums; font-feature-settings: "tnum";}
      #MainMenu, footer, [data-testid="stAppDeployButton"], [data-testid="stDecoration"] {visibility: hidden;}
      header[data-testid="stHeader"] {background: transparent;}
      .block-container {max-width: 1200px; width:100%; margin:0 auto; padding: 1.35rem 2.2rem 5rem;}
      .block-container > div[data-testid="stVerticalBlock"] {gap:1rem;}
      h1, h2, h3, h4 {color: #F8FAFC; letter-spacing: -.025em;}
      h1 {font-size: 1.85rem; font-weight: 650;}
      h2 {font-size: 1.28rem; font-weight: 600; margin-top: 2rem;}
      p, [data-testid="stCaptionContainer"] {color: #94A3B8;}
      .banxi-brand-row {box-sizing:border-box; min-height:94px; display:flex; align-items:center; gap:12px; margin:0 0 .4rem; padding:.25rem 0 .35rem .8rem; border-left:2px solid rgba(139,92,246,.58); background:linear-gradient(90deg,rgba(124,58,237,.055),transparent 48%);}
      .banxi-brand {font-size:1.18rem; line-height:1.2; font-weight:680; letter-spacing:-.02em; color:#F8FAFC;}
      .banxi-brand-copy {display:flex; align-items:center; flex-wrap:wrap; gap:.55rem .8rem;}
      .banxi-status {font-size:.72rem;color:#A5F3FC;background:rgba(34,211,238,.055);border:1px solid rgba(103,232,249,.17);padding:.32rem .62rem;border-radius:999px;}
      .banxi-subtitle {margin:.2rem 0 1.2rem; color:#94A3B8; font-size:.94rem;}
      .banxi-rule {height:1px; background:#1F2937; margin:0 0 1.6rem;}
      .banxi-section {display:flex; align-items:flex-start; gap:.9rem; margin:2.05rem 0 1.1rem;}
      .banxi-section-number {display:inline-flex; align-items:center; justify-content:center; min-width:2rem; height:2rem; border:1px solid #263244; border-radius:9px; color:#93C5FD; background:#111827; font-size:.72rem; font-weight:650; letter-spacing:.04em;}
      .banxi-section-title {color:#F8FAFC; font-size:1.08rem; line-height:1.25; font-weight:620; letter-spacing:-.015em;}
      .banxi-section-detail {margin-top:.18rem; color:#64748B; font-size:.76rem;}
      .banxi-steps {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:0;margin:.85rem 0 2.1rem;border:1px solid rgba(148,163,184,.12);border-radius:14px;overflow:hidden;background:rgba(17,24,39,.72);box-shadow:0 12px 28px rgba(0,0,0,.16);backdrop-filter:blur(12px);}
      .banxi-step {padding:1.05rem 1.15rem; min-height:78px; border-right:1px solid #1F2937; transition:background-color .18s ease,border-color .18s ease,transform .18s ease;}
      .banxi-step:last-child {border-right:0;}
      .banxi-step b {display:block; color:#64748B; font-size:.7rem; letter-spacing:.08em; margin-bottom:.28rem;}
      .banxi-step span {color:#E2E8F0; font-size:.84rem; font-weight:550;}
      .banxi-step:first-child {background:rgba(99,102,241,.045);box-shadow:inset 0 2px 0 rgba(129,140,248,.34);}
      .banxi-step:first-child b {color:#A5B4FC;}
      .banxi-step:hover {background:rgba(34,211,238,.035);border-color:rgba(103,232,249,.2);transform:translateY(-1px);}
      .banxi-kpi {box-sizing:border-box;height:138px;display:flex;flex-direction:column;justify-content:space-between;background:linear-gradient(145deg,rgba(21,29,41,.83),rgba(13,19,28,.88));border:1px solid rgba(148,163,184,.13);border-radius:14px;padding:1.15rem 1.2rem;overflow:hidden;box-shadow:0 12px 26px rgba(0,0,0,.15);backdrop-filter:blur(12px);transition:transform .18s ease,border-color .18s ease,background-color .18s ease;}
      .banxi-kpi:hover {transform:translateY(-2px);border-color:rgba(103,232,249,.22);background:linear-gradient(145deg,rgba(23,34,46,.9),rgba(14,21,31,.92));}
      .banxi-kpi-label {display:block; color:#94A3B8; font-size:.77rem; font-weight:550; line-height:1.3;}
      .banxi-kpi strong {display:block; color:#F8FAFC; font-size:clamp(1.02rem,1.5vw,1.4rem); line-height:1.2; font-weight:650; letter-spacing:-.025em; white-space:nowrap;}
      .banxi-kpi small {font-size:.7rem; color:#64748B;}
      .banxi-kpi.income strong {color:#10B981;}
      .banxi-kpi.expense strong {color:#F87171;}
      .banxi-kpi.balance strong {color:#E2E8F0;}
      .banxi-nonop {background:linear-gradient(145deg,rgba(19,27,39,.78),rgba(13,19,28,.86));border:1px solid rgba(148,163,184,.12);border-radius:14px;padding:1.05rem 1.2rem;margin:.95rem 0 1.4rem;box-shadow:0 10px 24px rgba(0,0,0,.14);backdrop-filter:blur(10px);}
      .banxi-nonop-title {font-size:.82rem; font-weight:600; color:#E2E8F0; margin-bottom:.65rem;}
      .banxi-nonop-grid {display:grid; grid-template-columns:1fr 1fr; gap:.6rem 1.2rem; align-items:center;}
      .banxi-nonop-item {display:flex; justify-content:space-between; align-items:center; gap:.8rem;}
      .banxi-nonop-label {font-size:.74rem; color:#94A3B8;}
      .banxi-nonop-value {font-size:.8rem; color:#CBD5E1; text-align:right;}
      .banxi-nonop-total {grid-column:1 / -1; border-top:1px solid #263244; padding-top:.6rem; color:#F8FAFC; font-size:.8rem; font-weight:600; text-align:right; white-space:nowrap;}
      div[data-testid="stFileUploader"] {background:rgba(17,24,39,.65);border:1px solid rgba(148,163,184,.14);border-radius:14px;padding:.85rem;box-shadow:0 10px 24px rgba(0,0,0,.12);backdrop-filter:blur(10px);}
      div[data-testid="stFileUploaderDropzone"] {background:rgba(9,13,20,.65);border:1px dashed rgba(148,163,184,.24);border-radius:11px;}
      div[data-testid="stTextInput"] [data-baseweb="input"] {background:rgba(9,13,20,.68);border:1px solid rgba(148,163,184,.16);border-radius:11px;}
      div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within {border-color:rgba(103,232,249,.55);box-shadow:0 0 0 2px rgba(34,211,238,.08);}
      div[data-testid="stSelectbox"] [data-baseweb="select"] > div {background:rgba(9,13,20,.68);border:1px solid rgba(148,163,184,.16);border-radius:11px;}
      div[data-testid="stSelectbox"] [data-baseweb="select"] > div:focus-within {border-color:rgba(103,232,249,.55);box-shadow:0 0 0 2px rgba(34,211,238,.08);}
      div[data-testid="stAlert"] {border-radius:12px;border:1px solid rgba(148,163,184,.14);background:rgba(17,24,39,.72);backdrop-filter:blur(10px);}
      div[data-testid="stAlert"] p {color:#CBD5E1;}
      div[data-testid="stButton"] button, div[data-testid="stDownloadButton"] button {border:1px solid #1F2937; border-radius:10px; font-weight:600; transition:background .15s ease,border-color .15s ease;}
      div[data-testid="stButton"] button[kind="primary"], div[data-testid="stDownloadButton"] button {background:rgba(79,70,160,.82);color:#F8FAFC;border-color:rgba(129,140,248,.28);box-shadow:0 6px 18px rgba(49,46,129,.16);transition:background-color .18s ease,border-color .18s ease,transform .18s ease;}
      div[data-testid="stFormSubmitButton"] button[kind="primary"] {background:rgba(79,70,160,.82);color:#F8FAFC;border-color:rgba(129,140,248,.28);transition:background-color .18s ease,border-color .18s ease,transform .18s ease;}
      div[data-testid="stFormSubmitButton"] button[kind="primary"]:hover {background:rgba(79,70,160,.95);border-color:rgba(103,232,249,.38);color:#FFFFFF;transform:translateY(-1px);}
      [data-testid="stSidebar"] {background:linear-gradient(160deg,rgba(15,23,34,.97),rgba(9,13,20,.96));border-right:1px solid rgba(148,163,184,.09);}
      [data-testid="stSidebar"] .block-container {padding:1.4rem 1rem 1.3rem;}
      [data-testid="stSidebar"] .st-key-banxi_profile_panel {background:linear-gradient(145deg,rgba(22,31,43,.82),rgba(12,17,25,.9));border:1px solid rgba(148,163,184,.16);border-radius:15px;padding:1.1rem 1rem .9rem;margin:1rem 0 1.2rem;box-shadow:0 12px 28px rgba(0,0,0,.2);backdrop-filter:blur(14px);}
      [data-testid="stSidebar"] .st-key-banxi_profile_panel [data-testid="stImage"] img {width:48px!important;height:48px!important;border-radius:50%;object-fit:cover;border:1px solid #334155;}
      [data-testid="stSidebar"] .banxi-profile-avatar-fallback {display:inline-flex;width:48px;height:48px;border-radius:50%;align-items:center;justify-content:center;background:linear-gradient(145deg,#243449,#172333);border:1px solid #3B4B61;color:#E2E8F0;font-size:.82rem;font-weight:650;letter-spacing:.02em;}
      [data-testid="stSidebar"] .banxi-profile-heading {color:#94A3B8;font-size:.68rem;font-weight:650;letter-spacing:.09em;text-transform:uppercase;margin:0 0 .55rem;}
      [data-testid="stSidebar"] .st-key-banxi_profile_panel p {margin-bottom:.32rem;line-height:1.4;}
      [data-testid="stSidebar"] .st-key-banxi_sidebar_footer {position:sticky;bottom:0;z-index:5;background:linear-gradient(180deg,rgba(9,13,20,.88),rgba(9,13,20,.98));padding:.9rem 0 .5rem;border-top:1px solid rgba(148,163,184,.13);backdrop-filter:blur(14px);}
      [data-testid="stSidebar"] .st-key-banxi_legal_footer {margin-top:.75rem;}
      [data-testid="stPopoverBody"] {padding:1rem!important;background:linear-gradient(145deg,rgba(19,27,39,.96),rgba(11,16,24,.98))!important;border:1px solid rgba(148,163,184,.18)!important;border-radius:15px!important;box-shadow:0 20px 48px rgba(0,0,0,.38)!important;backdrop-filter:blur(18px);}
      [data-testid="stExpander"] details {overflow:hidden;border:1px solid rgba(148,163,184,.13);border-radius:13px;background:rgba(15,22,32,.58);box-shadow:0 8px 22px rgba(0,0,0,.11);backdrop-filter:blur(10px);}
      [data-testid="stExpander"] summary {min-height:3.15rem;padding:.72rem .85rem;background:rgba(255,255,255,.012);}
      div[data-testid="stButton"] button[kind="primary"]:hover, div[data-testid="stDownloadButton"] button:hover {background:rgba(79,70,160,.96);border-color:rgba(103,232,249,.38);color:#FFFFFF;transform:translateY(-1px);}
      div[data-testid="stButton"] button:not([kind="primary"]) {background:rgba(17,24,39,.72);color:#E2E8F0;border-color:rgba(148,163,184,.15);}
      .banxi-filename {display:inline-block; max-width:100%; overflow-wrap:anywhere; padding:.52rem .75rem; background:#111827; color:#CBD5E1; border:1px solid #263244; border-radius:8px; font: .78rem ui-monospace, SFMono-Regular, Consolas, monospace; font-variant-numeric:tabular-nums;}
      @media (max-width: 800px) {.block-container{padding:1rem 1.1rem 3.5rem}.banxi-steps{grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:1.7rem}.banxi-step:nth-child(2){border-right:0}.banxi-step:nth-child(-n+2){border-bottom:1px solid #1F2937}.banxi-nonop-grid{grid-template-columns:1fr}.banxi-nonop-total{grid-column:1}}

      /* Final runtime overrides: keep BANXI glass surfaces above Streamlit's theme defaults. */
      .stApp [data-testid="stSidebar"],
      .stApp [data-testid="stSidebar"] [data-testid="stSidebarContent"] {background:linear-gradient(160deg,rgba(15,23,34,.97),rgba(9,13,20,.96))!important;backdrop-filter:blur(18px)!important;}
      .stApp [data-testid="stSidebar"] .st-key-banxi_profile_panel,
      .stApp [data-testid="stSidebar"] .st-key-banxi_sidebar_footer {background:linear-gradient(145deg,rgba(22,31,43,.86),rgba(10,15,23,.94))!important;border-color:rgba(148,163,184,.2)!important;box-shadow:0 14px 32px rgba(0,0,0,.24)!important;backdrop-filter:blur(16px)!important;}
      .stApp .banxi-steps {background:rgba(14,21,31,.78)!important;border:1px solid rgba(148,163,184,.17)!important;box-shadow:0 14px 34px rgba(0,0,0,.21)!important;backdrop-filter:blur(14px)!important;}
      .stApp .banxi-steps .banxi-step {background:rgba(18,26,37,.48)!important;border-right-color:rgba(148,163,184,.12)!important;}
      .stApp .banxi-steps .banxi-step:first-child {background:rgba(79,70,160,.11)!important;box-shadow:inset 0 2px 0 rgba(129,140,248,.55)!important;}
      .stApp .banxi-steps .banxi-step:hover {background:rgba(34,211,238,.065)!important;border-right-color:rgba(103,232,249,.32)!important;}
      .stApp .banxi-kpi,
      .stApp .banxi-nonop {background:linear-gradient(145deg,rgba(20,29,41,.88),rgba(11,17,25,.9))!important;border:1px solid rgba(148,163,184,.18)!important;box-shadow:0 14px 32px rgba(0,0,0,.2)!important;backdrop-filter:blur(14px)!important;}
      .stApp .banxi-kpi:hover {background:linear-gradient(145deg,rgba(23,36,48,.94),rgba(12,20,29,.94))!important;border-color:rgba(103,232,249,.34)!important;}
      .stApp [data-testid="stExpander"],
      .stApp [data-testid="stExpander"] details {background:rgba(14,21,31,.78)!important;border:1px solid rgba(148,163,184,.18)!important;border-radius:13px!important;box-shadow:0 12px 28px rgba(0,0,0,.2)!important;backdrop-filter:blur(14px)!important;}
      .stApp [data-testid="stExpander"] summary {background:rgba(18,27,39,.6)!important;color:#E2E8F0!important;}
      .stApp [data-testid="stExpander"]:hover,
      .stApp [data-testid="stExpander"]:hover details {border-color:rgba(103,232,249,.27)!important;}
      .stApp [data-testid="stPopoverBody"],
      .stApp div[data-baseweb="popover"] > div {background:linear-gradient(145deg,rgba(21,30,43,.97),rgba(10,15,23,.98))!important;border:1px solid rgba(148,163,184,.22)!important;border-radius:15px!important;box-shadow:0 22px 54px rgba(0,0,0,.42)!important;backdrop-filter:blur(18px)!important;}
      .stApp div[data-testid="stButton"] button[kind="primary"],
      .stApp div[data-testid="stDownloadButton"] button,
      .stApp div[data-testid="stFormSubmitButton"] button[kind="primary"] {background:linear-gradient(135deg,rgba(79,70,160,.9),rgba(49,63,105,.92))!important;border:1px solid rgba(129,140,248,.38)!important;color:#F8FAFC!important;box-shadow:0 8px 22px rgba(49,46,129,.2)!important;}
      .stApp div[data-testid="stButton"] button[kind="primary"]:hover,
      .stApp div[data-testid="stDownloadButton"] button:hover,
      .stApp div[data-testid="stFormSubmitButton"] button[kind="primary"]:hover {background:linear-gradient(135deg,rgba(79,70,160,.98),rgba(39,84,105,.96))!important;border-color:rgba(103,232,249,.5)!important;box-shadow:0 9px 24px rgba(34,211,238,.1)!important;}
      .stApp div[data-testid="stButton"] button:focus-visible,
      .stApp div[data-testid="stDownloadButton"] button:focus-visible,
      .stApp div[data-testid="stFormSubmitButton"] button:focus-visible {outline:2px solid rgba(103,232,249,.7)!important;outline-offset:2px!important;}
      .stApp div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within,
      .stApp div[data-testid="stSelectbox"] [data-baseweb="select"] > div:focus-within {border-color:rgba(103,232,249,.62)!important;box-shadow:0 0 0 2px rgba(34,211,238,.11)!important;}
      /* Streamlit 1.69 surfaces: these declarations intentionally close the theme cascade. */
      .stApp [data-testid="stAppViewContainer"] {background:radial-gradient(ellipse 58% 30% at 8% 0%,rgba(34,211,238,.055),transparent 72%),radial-gradient(ellipse 60% 32% at 92% 0%,rgba(99,102,241,.09),transparent 74%),#090D14!important;}
      .stApp [data-testid="stAppViewContainer"] [data-testid="stMain"] {background:transparent!important;}
      .stApp section[data-testid="stSidebar"],
      .stApp section[data-testid="stSidebar"] > div,
      .stApp section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {background:linear-gradient(160deg,rgba(15,23,34,.94),rgba(9,13,20,.96))!important;border-right:1px solid rgba(45,212,191,.12)!important;backdrop-filter:blur(16px)!important;}
      .stApp [data-testid="stPopover"] {border-radius:12px!important;}
      .stApp [data-testid="stPopover"] button,
      .stApp [data-testid="stPopoverButton"] button {background:rgba(17,26,38,.76)!important;border:1px solid rgba(148,163,184,.2)!important;border-radius:11px!important;color:#DCE6F0!important;box-shadow:0 7px 18px rgba(0,0,0,.16)!important;}
      .stApp [data-testid="stPopover"] button:hover,
      .stApp [data-testid="stPopoverButton"] button:hover {background:rgba(24,39,51,.88)!important;border-color:rgba(45,212,191,.42)!important;}
      [data-testid="stPopoverBody"],
      [data-baseweb="popover"] [role="dialog"] {background:linear-gradient(145deg,rgba(20,29,42,.97),rgba(9,14,22,.98))!important;border:1px solid rgba(34,211,238,.2)!important;border-radius:16px!important;box-shadow:0 24px 60px rgba(0,0,0,.46)!important;backdrop-filter:blur(18px)!important;}
      .stApp [data-testid="stExpander"],
      .stApp details[data-testid="stExpander"],
      .stApp [data-testid="stExpander"] details {background:rgba(16,24,36,.76)!important;border:1px solid rgba(148,163,184,.17)!important;border-radius:13px!important;box-shadow:0 12px 30px rgba(0,0,0,.19)!important;backdrop-filter:blur(14px)!important;}
      .stApp [data-testid="stExpander"]:hover,
      .stApp details[data-testid="stExpander"]:hover {border-color:rgba(34,211,238,.34)!important;}
      .stApp .banxi-steps {background:rgba(13,20,30,.8)!important;border:1px solid rgba(148,163,184,.17)!important;box-shadow:0 16px 38px rgba(0,0,0,.24)!important;backdrop-filter:blur(16px)!important;}
      .stApp .banxi-steps .banxi-step:first-child {background:rgba(99,102,241,.13)!important;box-shadow:inset 0 2px 0 rgba(99,102,241,.72)!important;}
      .stApp .banxi-steps .banxi-step:hover {background:rgba(34,211,238,.075)!important;border-color:rgba(34,211,238,.34)!important;}
      .stApp .banxi-steps .banxi-step:focus-visible {outline:2px solid rgba(45,212,191,.6)!important;outline-offset:-3px!important;}
      .stApp [data-testid="stButton"] button[kind="primary"],
      .stApp [data-testid="stFormSubmitButton"] button[kind="primary"],
      .stApp [data-testid="stDownloadButton"] button,
      .stApp button[data-testid="stBaseButton-primary"] {background:linear-gradient(135deg,rgba(99,102,241,.72),rgba(35,67,83,.82))!important;border:1px solid rgba(99,102,241,.42)!important;color:#F8FAFC!important;box-shadow:0 8px 24px rgba(49,46,129,.22)!important;}
      .stApp [data-testid="stButton"] button[kind="primary"]:hover,
      .stApp [data-testid="stFormSubmitButton"] button[kind="primary"]:hover,
      .stApp [data-testid="stDownloadButton"] button:hover,
      .stApp button[data-testid="stBaseButton-primary"]:hover {background:linear-gradient(135deg,rgba(99,102,241,.84),rgba(25,93,101,.84))!important;border-color:rgba(34,211,238,.56)!important;box-shadow:0 10px 26px rgba(34,211,238,.13)!important;}
      .stApp [data-testid="stButton"] button:focus-visible,
      .stApp [data-testid="stFormSubmitButton"] button:focus-visible,
      .stApp [data-testid="stDownloadButton"] button:focus-visible,
      .stApp [data-testid="stPopover"] button:focus-visible {outline:2px solid #2dd4bf!important;outline-offset:2px!important;}
    </style>
    """,
    unsafe_allow_html=True,
)
brand_logo, brand_copy = st.columns([2, 5], gap="medium", vertical_alignment="center")
with brand_logo:
    st.image("assets/logo_banxi.png", width=165)
with brand_copy:
    st.markdown('<div class="banxi-brand-row"><div><div class="banxi-brand-copy"><span class="banxi-brand">Control financiero claro</span><span class="banxi-status">Local · Privado</span></div><div class="banxi-subtitle">Asistencia para revisar y organizar los movimientos de tu negocio.</div></div></div>', unsafe_allow_html=True)
_render_admin_panel()
_handle_magic_login()
membership_codes = configured_access_codes()
if not is_authenticated(st.session_state, license_lookup=BILLING_STORE.find_license):
    _section_heading("01", "Acceso de membresía", "Ingresa tu código para abrir el espacio financiero")
    if st.session_state.get("banxi_magic_link_error"):
        st.error(st.session_state["banxi_magic_link_error"])
    if st.session_state.get("banxi_license_access_state") == "expired":
        st.warning("Tu licencia expiró o dejó de estar activa. Registra una renovación para volver a usar BANXI.")
    st.caption("Los archivos se procesan en memoria, sin guardarse en disco. El piloto tiene cupo y uso acotado.")
    lock_remaining = access_lock_remaining(st.session_state)
    if not membership_codes:
        st.caption("Los códigos estáticos heredados no están configurados; también puedes ingresar un código de licencia aprobado.")
    with st.form("banxi_membership_access_form", clear_on_submit=True):
        st.text_input("Código de membresía", type="password", key="banxi_membership_code", autocomplete="off", disabled=lock_remaining > 0)
        st.form_submit_button(
            "Entrar a BANXI",
            type="primary",
            disabled=lock_remaining > 0,
            on_click=_submit_membership_code,
        )
    if lock_remaining:
        st.error(f"Demasiados intentos. Espera {lock_remaining} segundos para volver a intentar.")
    elif st.session_state.get("banxi_access_error"):
        st.error("El código de membresía no es válido.")
    with st.sidebar:
        _render_renewal_form()
    st.stop()

profile_license_id = st.session_state.get("banxi_license_id")
if profile_license_id and st.session_state.get("banxi_profile_owner_id") != str(profile_license_id):
    persisted_profile = load_persisted_profile(
        BILLING_STORE,
        str(profile_license_id),
        {
            "name": st.session_state.get("banxi_user_name", ""),
            "avatar_bytes": st.session_state.get("banxi_profile_avatar"),
            "avatar_mime_type": st.session_state.get("banxi_profile_avatar_mime_type"),
        },
    )
    st.session_state["banxi_user_name"] = persisted_profile.get("name", "")
    st.session_state["banxi_profile_avatar"] = persisted_profile.get("avatar_bytes")
    st.session_state["banxi_profile_avatar_mime_type"] = persisted_profile.get("avatar_mime_type")
    st.session_state["banxi_profile_owner_id"] = str(profile_license_id)

active_plan = None
if st.session_state.get("banxi_license_plan_id"):
    try:
        active_plan = get_plan(st.session_state["banxi_license_plan_id"])
    except ValueError:
        active_plan = None
active_plan_confirmed = bool(active_plan and st.session_state.get("banxi_license_access_state") == "active")
with st.sidebar:
    if not active_plan_confirmed:
        _render_renewal_form()
    avatar_bytes = st.session_state.get("banxi_profile_avatar")
    profile_summary = build_user_profile(
        st.session_state.get("banxi_user_name", ""),
        st.session_state.get("banxi_active_tax_profile") or TAX_PROFILE_PRESETS["Perfil neutral (sin tarifas inferidas)"],
        session_active=True,
        has_avatar=bool(avatar_bytes),
        plan=active_plan,
        license_status=st.session_state.get("banxi_license_access_state", "active"),
        expires_at=st.session_state.get("banxi_license_expires_at"),
    )
    with st.container(key="banxi_profile_panel"):
        st.markdown('<div class="banxi-profile-heading">Tu perfil BANXI</div>', unsafe_allow_html=True)
        profile_avatar, profile_details = st.columns([1, 3], gap="small", vertical_alignment="center")
        if avatar_bytes:
            profile_avatar.image(avatar_bytes, width=48)
        else:
            profile_avatar.markdown(
                f'<div class="banxi-profile-avatar-fallback">{escape(str(profile_summary["initials"]))}</div>',
                unsafe_allow_html=True,
            )
        profile_details.markdown(f"**{escape(str(profile_summary['name']))}**")
        profile_details.caption(f"{profile_summary['plan']} · {profile_summary['plan_status']}")
        st.caption(f"Vence · {profile_summary['expires_at']}")

    with st.container(key="banxi_sidebar_footer"):
        footer_settings, footer_logout = st.columns([1, 3], gap="small", vertical_alignment="center")
        with footer_settings.popover("⚙️", help="Ajustes de cuenta", width="content"):
            st.markdown("**Ajustes de cuenta**")
            with st.expander("Editar perfil", expanded=False):
                profile_notice = st.session_state.pop("banxi_profile_save_notice", None)
                if profile_notice:
                    (st.success if profile_notice[0] == "success" else st.warning)(profile_notice[1])
                with st.form("banxi_profile_edit_form", clear_on_submit=False):
                    edited_name = st.text_input(
                        "Tu nombre",
                        value=str(st.session_state.get("banxi_user_name", "")),
                        key="banxi_profile_name_edit",
                        placeholder="Tu nombre",
                    )
                    edited_avatar = st.file_uploader(
                        "Foto de perfil (PNG, JPG o WEBP)",
                        type=["png", "jpg", "jpeg", "webp"],
                        key="banxi_profile_avatar_edit_upload",
                    )
                    save_profile = st.form_submit_button("Guardar cambios")
                if save_profile:
                    try:
                        saved_profile = save_user_profile(
                            BILLING_STORE,
                            st.session_state.get("banxi_license_id"),
                            edited_name,
                            avatar_bytes=edited_avatar.getvalue() if edited_avatar is not None else None,
                            avatar_mime_type=getattr(edited_avatar, "type", None) if edited_avatar is not None else None,
                            fallback={
                                "name": st.session_state.get("banxi_user_name", ""),
                                "avatar_bytes": st.session_state.get("banxi_profile_avatar"),
                                "avatar_mime_type": st.session_state.get("banxi_profile_avatar_mime_type"),
                            },
                            email=st.session_state.get("banxi_license_email", ""),
                        )
                        st.session_state["banxi_user_name"] = saved_profile["name"]
                        st.session_state["banxi_profile_avatar"] = saved_profile["avatar_bytes"]
                        st.session_state["banxi_profile_avatar_mime_type"] = saved_profile["avatar_mime_type"]
                        if st.session_state.get("banxi_license_id") and saved_profile["persisted"]:
                            st.session_state["banxi_profile_owner_id"] = str(st.session_state["banxi_license_id"])
                            st.session_state["banxi_profile_save_notice"] = ("success", "Perfil guardado en tu cuenta BANXI.")
                        elif st.session_state.get("banxi_license_id"):
                            st.session_state["banxi_profile_save_notice"] = ("warning", "Se guardó en esta sesión, pero no se pudo confirmar la persistencia en Supabase.")
                        else:
                            st.session_state["banxi_profile_save_notice"] = ("warning", "Perfil guardado en esta sesión; el acceso actual no tiene una licencia asociada para persistirlo.")
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.rerun()
            if active_plan_confirmed:
                _render_renewal_form()
            with st.expander("Preferencias", expanded=False):
                with st.form("banxi_sidebar_preferences_form", clear_on_submit=False):
                    selected_modes = st.multiselect(
                        "Módulos activos",
                        options=list(MODES),
                        default=[mode for mode in st.session_state.get("selected_modes", []) if mode in MODES],
                        key="banxi_sidebar_modes_widget",
                    )
                    save_preferences = st.form_submit_button("Guardar preferencias")
                if save_preferences:
                    st.session_state["selected_modes"] = selected_modes
                    st.session_state["paquete1_modes_widget"] = selected_modes
                    st.rerun()
        if footer_logout.button("Cerrar sesión", key="banxi_logout", use_container_width=True):
            close_session(st.session_state)
            st.rerun()
        with st.container(key="banxi_legal_footer"):
            with st.popover("Privacidad · Términos · Soporte", width="stretch"):
                st.markdown("**Privacidad**")
                st.write("BANXI procesa extractos en memoria para el análisis contable. El archivo original no se conserva en disco ni se comparte. Si aceptas usar Gemini, solo se envían a Google las descripciones y montos pendientes de clasificación.")
                st.markdown("**Términos de uso**")
                st.write("BANXI es un asistente de preconciliación y propuesta de asientos. Revisa cada resultado con una persona contadora antes de contabilizar o declarar; no sustituye el criterio profesional ni constituye asesoría tributaria definitiva.")
                st.markdown("**Soporte**")
                st.write("Para ayuda con tu cuenta o licencia, responde al correo de activación o contacta al administrador BANXI que te la asignó.")

st.markdown(
    '<div class="banxi-steps">'
    '<div class="banxi-step"><b>01</b><span>Cargar extracto</span></div>'
    '<div class="banxi-step"><b>02</b><span>Revisión y clasificación</span></div>'
    '<div class="banxi-step"><b>03</b><span>Análisis financiero</span></div>'
    '<div class="banxi-step"><b>04</b><span>Exportar informe</span></div>'
    '</div>',
    unsafe_allow_html=True,
)

_section_heading("01", "Cargar extracto", "Archivo CSV o Excel · máximo 100 MiB; 15 MiB recomendado para procesamiento rápido")
st.caption("Entrada: extracto .csv o .xlsx. Resultado: movimientos listos para mapear y revisar; la descarga de muestra enseña el formato esperado.")
usar_demo = st.toggle("Modo demo con datos ficticios", value=False, key="banxi_demo_enabled")
st.download_button(
    "Descargar CSV de muestra",
    data=DEMO_CSV.encode("utf-8"),
    file_name=DEMO_FILENAME,
    mime="text/csv",
    key="banxi_demo_download",
)
if usar_demo:
    archivo = make_demo_upload()
    st.info("Demo activa: cinco movimientos ficticios se procesan en memoria; no se lee ni modifica un archivo tuyo.")
else:
    archivo = st.file_uploader("Selecciona un archivo", type=["csv", "xlsx"], label_visibility="collapsed", key="banxi_upload")
_selected_modes = render_step01_mode_selector()
_selected_sheet, _upload_limit, _can_continue = render_upload_ux_gate(archivo)
if active_plan:
    if "Asientos contables (PUC)" in _selected_modes and not active_plan["puc"]:
        st.error(f"El plan {active_plan['name']} no incluye acceso a PUC. Activa otro plan para usar ese módulo.")
        st.stop()
    if "Revisión tributaria" in _selected_modes and not active_plan["tax_review"]:
        st.error(f"El plan {active_plan['name']} no incluye revisión tributaria. Activa otro plan para usar ese módulo.")
        st.stop()
    if _upload_limit.batch_required and not active_plan["large_file_batches"]:
        st.error(f"El plan {active_plan['name']} no incluye procesamiento por lotes para archivos mayores de 15 MiB.")
        st.stop()
if not _selected_modes:
    st.stop()
if archivo is not None and not _can_continue:
    st.stop()
if archivo is None:
    st.info("Carga un extracto para comenzar. Puedes elegir las columnas después de subirlo.")
    st.stop()

try:
    file_bytes = archivo.getvalue()
    fingerprint = hashlib.sha256(file_bytes).hexdigest()
    if st.session_state.get("datos_banxi_fingerprint") != fingerprint:
        st.session_state.pop("datos_banxi", None)
        st.session_state.pop("banxi_tax_configs", None)
        st.session_state["datos_banxi_fingerprint"] = fingerprint
    df = read_transaction_file(BytesIO(file_bytes), archivo.name, sheet_name=_selected_sheet)
    omitted_rows = int(df.attrs.get("rows_omitted", 0))
    if omitted_rows:
        st.caption(f"Se omitieron {omitted_rows} filas de metadatos, resumen/totales, vacías o con fecha/monto inválido.")
except BanxiError as exc:
    st.error(str(exc))
    st.stop()

_section_heading("02", "Revisión y clasificación", "Confirma las columnas del extracto y revisa posibles duplicados")
st.caption("Entrada: columnas de fecha, descripción y monto. Resultado: movimientos normalizados, categorías propuestas y alertas para revisar antes de continuar.")
c1, c2, c3 = st.columns(3)
col_fecha = c1.selectbox("Fecha", df.columns)
col_desc = c2.selectbox("Descripción", df.columns, index=min(1, len(df.columns) - 1))
col_monto = c3.selectbox(
    "Monto (ingresos positivos y gastos negativos)", df.columns,
    index=list(df.columns).index("Monto") if "Monto" in df.columns else min(2, len(df.columns) - 1),
)

analysis_signature = repr((fingerprint, col_fecha, col_desc, col_monto, tuple(sorted(_selected_modes))))
if st.session_state.get("datos_banxi_signature") != analysis_signature:
    st.session_state.pop("datos_banxi", None)
    st.session_state["datos_banxi_signature"] = analysis_signature

try:
    datos = prepare_transactions(df, col_fecha, col_desc, col_monto)
except BanxiError as exc:
    st.error(str(exc))
    st.stop()

if active_plan and len(datos) > int(active_plan["max_rows"]):
    st.error(f"El plan {active_plan['name']} admite hasta {active_plan['max_rows']:,} filas por archivo. Este archivo contiene {len(datos):,}.".replace(",", "."))
    st.stop()

if usar_demo and "datos_banxi" not in st.session_state:
    st.session_state["datos_banxi"] = categorize_demo_transactions(datos)

preview = datos.head(10).copy()
preview["fecha"] = preview["fecha"].map(format_date)
preview["monto"] = preview["monto"].map(format_cop)
st.dataframe(preview, **stretch_width_kwargs(st.dataframe), hide_index=True)
if "Conciliación bancaria" in _selected_modes:
    _render_reconciliation(datos)

duplicates = find_possible_duplicates(datos)
if duplicates:
    st.warning(f"Hay {len(duplicates)} filas que podrían ser movimientos duplicados. Revísalas antes de categorizar; no se eliminaron.")
special_review_flags = find_special_review_flags(datos)
if special_review_flags:
    st.warning(
        f"{len(special_review_flags)} movimiento(s) requieren revisión contable; podrían no ser deducibles. "
        "La alerta no determina su tratamiento tributario."
    )
    for flag in special_review_flags:
        st.caption(f"Fila {flag['fila']}: {flag['descripcion']} · {flag['regla']} — {flag['aviso']}")

if usar_demo:
    st.success("Categorías demo asignadas localmente. No se envían movimientos a Gemini ni se requiere API key.")
else:
    _render_gemini_categorization(datos, _selected_modes)

if "datos_banxi" in st.session_state:
    editados = st.session_state["datos_banxi"].copy()
    classification_audit = editados.attrs.get("classification_audit", {})
    if classification_audit:
        st.caption(
            "Clasificación por filas — "
            f"Regla: {classification_audit.get('Regla', 0)} · "
            f"Caché: {classification_audit.get('Caché', 0)} · "
            f"Gemini: {classification_audit.get('Gemini', 0)} · "
            f"Respaldo: {classification_audit.get('Fallback', 0)}"
        )
        if classification_audit.get("Fallback", 0):
            st.warning("Gemini no resolvió algunas filas; se asignó 'Otros gastos'. Revisa esas filas antes de exportar.")
    st.markdown("### Movimientos y métricas")
    include_puc = "Asientos contables (PUC)" in _selected_modes
    puc_catalog = _render_puc_catalog() if include_puc else None
    if include_puc:
        st.caption(PUC_REFERENTIAL_NOTE + ".")
        editados["Cuenta PUC referencial"] = editados["categoria"].map(
            lambda category: puc_reference(str(category), puc_catalog)
        )
    filter_cols = st.columns([2, 1, 1])
    search = filter_cols[0].text_input("Buscar descripción", placeholder="Ej. arriendo, venta, energía")
    type_filter = filter_cols[1].selectbox("Tipo", ["Todos", "Ingresos", "Gastos"])
    category_filter = filter_cols[2].selectbox("Categoría", ["Todas", *CATEGORIES])

    filtrados = _filter_transactions(editados, search, type_filter, category_filter)

    financials = summarize_financial_flows(editados)
    ingresos = float(financials["operating_income"])
    gastos = abs(float(financials["operating_expenses"]))
    kpi_cols = st.columns(4)
    with kpi_cols[0]:
        _kpi("Ingresos operativos", format_cop(ingresos), "income")
    with kpi_cols[1]:
        _kpi("Gastos operativos", format_cop(gastos), "expense")
    with kpi_cols[2]:
        _kpi("Resultado operativo", format_cop(financials["operating_net"]), "balance")
    with kpi_cols[3]:
        _kpi("Flujo neto del extracto", format_cop(financials["statement_net"]), "balance")

    st.caption(f"Movimientos analizados: {len(editados):,}")
    st.metric("Ahorro estimado", f"{estimate_hours_saved(len(editados)):.2f} h", help="Estimación orientativa: supone 1 minuto de trabajo manual por fila procesada; no es una medición de tiempo real.")
    non_operating = financials["non_operating"]
    non_operating_items = "".join(
        f'<div class="banxi-nonop-item"><span class="banxi-nonop-label">{category}</span><strong class="banxi-nonop-value">{format_cop(float(non_operating.get(category, 0.0)))}</strong></div>'
        for category in NON_OPERATIONAL_CATEGORIES
    )
    st.markdown(
        '<div class="banxi-nonop"><div class="banxi-nonop-title">Movimientos no operativos · aportes y traslados internos</div>'
        f'<div class="banxi-nonop-grid">{non_operating_items}'
        f'<div class="banxi-nonop-total">Total no operativo&nbsp;&nbsp;{format_cop(financials["non_operating_net"])}</div></div></div>',
        unsafe_allow_html=True,
    )

    anomalies = find_transaction_anomalies(editados)
    if anomalies:
        with st.container(border=True):
            anomaly_message = (
                "Detectamos 1 posible anomalía. Revisa esta fila antes de exportar."
                if len(anomalies) == 1
                else f"Detectamos {len(anomalies)} posibles anomalías. Revisa estas filas antes de exportar."
            )
            st.warning(anomaly_message)
            for anomaly in anomalies:
                st.caption(
                    f"Fila {anomaly['fila'] + 1}: {anomaly['descripcion']} · "
                    f"{format_cop(anomaly['monto'])} — {anomaly['motivo']}"
                )

    st.markdown(f"**Movimientos visibles:** {len(filtrados):,}")
    if filtrados.empty:
        st.info("No hay movimientos que coincidan con estos filtros.")
    else:
        display = filtrados.copy()
        display["Fila"] = display.index + 2
        display["fecha"] = display["fecha"].map(format_date)
        display["monto"] = display["monto"].map(format_cop)
        display_columns = ["Fila", "fecha", "descripcion", "monto", "categoria"]
        if include_puc:
            display_columns.append("Cuenta PUC referencial")
        display = display[display_columns]
        edit_view = st.data_editor(
            display,
            **stretch_width_kwargs(st.data_editor),
            hide_index=True,
            column_config={
                "Fila": st.column_config.NumberColumn("Fila", format="%d"),
                "fecha": st.column_config.TextColumn("Fecha"),
                "descripcion": st.column_config.TextColumn("Descripción"),
                "monto": st.column_config.TextColumn("Monto"),
                "categoria": st.column_config.SelectboxColumn("Categoría", options=CATEGORIES),
            },
            disabled=[column for column in display.columns if column != "categoria"],
            key="banxi_movements_editor",
        )
        for _, edited_row in edit_view.iterrows():
            original_index = int(edited_row["Fila"]) - 2
            if original_index in editados.index:
                editados.at[original_index, "categoria"] = edited_row["categoria"]
        if include_puc:
            editados["Cuenta PUC referencial"] = editados["categoria"].map(
                lambda category: puc_reference(str(category), puc_catalog)
            )
        st.session_state["datos_banxi"] = editados

    _section_heading("03", "Análisis financiero", "Resumen de ingresos y gastos operativos")
    st.caption("Resultado: indicadores y gráficos por categoría; aportes y traslados internos aparecen separados del resultado operativo.")
    operational_editados = editados.loc[~editados["categoria"].isin(NON_OPERATIONAL_CATEGORIES)]
    chart_frame = _filter_transactions(operational_editados, search, type_filter, category_filter)
    expenses = chart_frame.loc[chart_frame.monto < 0].copy()
    if expenses.empty:
        st.info("No hay gastos para comparar con los filtros seleccionados.")
    else:
        expenses["gasto"] = expenses["monto"].abs()
        spend_data = _chart_data(expenses, "categoria", "gasto").sort_values("gasto", ascending=False)
        max_spend = float(spend_data["gasto"].max())
        spend_bars = alt.Chart(spend_data).mark_bar(color="#F87171", cornerRadiusEnd=4).encode(
            x=alt.X("gasto:Q", title=None, scale=alt.Scale(domain=[0, max_spend * 1.5]), axis=alt.Axis(format=",.0f", gridColor="#1F2937", labelColor="#94A3B8", domain=False, ticks=False)),
            y=alt.Y("categoria:N", sort="-x", title=None, axis=alt.Axis(labelLimit=420)),
            tooltip=[alt.Tooltip("categoria:N", title="Categoría"), alt.Tooltip("valor_cop:N", title="Gasto")],
        )
        spend_labels = alt.Chart(spend_data).mark_text(align="left", baseline="middle", dx=6, color="#E2E8F0", fontWeight=500).encode(
            x="gasto:Q", y=alt.Y("categoria:N", sort="-x"), text=alt.Text("valor_cop:N")
        )
        st.altair_chart((spend_bars + spend_labels).properties(height=max(190, len(spend_data) * 38), padding={"left": 4, "right": 112, "top": 8, "bottom": 8}).configure(background="transparent").configure_view(stroke=None), **stretch_width_kwargs(st.altair_chart))

    st.markdown("#### Ingresos vs. gastos")
    comparison = pd.DataFrame({
        "tipo": ["Ingresos", "Gastos"],
        "valor": [float(chart_frame.loc[chart_frame.monto > 0, "monto"].sum()), abs(float(chart_frame.loc[chart_frame.monto < 0, "monto"].sum()))],
    })
    comparison["valor_cop"] = comparison["valor"].map(format_cop)
    max_comparison = max(float(comparison["valor"].max()), 1.0)
    compare_bars = alt.Chart(comparison).mark_bar(cornerRadiusEnd=4).encode(
        x=alt.X("valor:Q", title=None, scale=alt.Scale(domain=[0, max_comparison * 1.5]), axis=alt.Axis(format=",.0f", gridColor="#1F2937", labelColor="#94A3B8", domain=False, ticks=False)),
        y=alt.Y("tipo:N", sort=["Ingresos", "Gastos"], title=None),
        color=alt.Color("tipo:N", scale=alt.Scale(domain=["Ingresos", "Gastos"], range=["#10B981", "#F87171"]), legend=None),
        tooltip=[alt.Tooltip("tipo:N", title="Tipo"), alt.Tooltip("valor_cop:N", title="Monto")],
    )
    compare_labels = alt.Chart(comparison).mark_text(align="left", baseline="middle", dx=6, color="#E2E8F0", fontWeight=500).encode(
        x="valor:Q", y=alt.Y("tipo:N", sort=["Ingresos", "Gastos"]), text=alt.Text("valor_cop:N")
    )
    st.altair_chart((compare_bars + compare_labels).properties(height=150, padding={"left": 4, "right": 112, "top": 8, "bottom": 8}).configure(background="transparent").configure_view(stroke=None), **stretch_width_kwargs(st.altair_chart))

    _section_heading("04", "Exportar informe", "Descarga el detalle y el resumen financiero")
    st.caption("Resultado: Excel de cinco hojas con movimientos, resumen, asientos propuestos, soporte técnico y valores PUC. Revisa los resultados antes de contabilizar o declarar.")
    try:
        if "Revisión tributaria" in _selected_modes:
            tax_configs, tax_profile_metadata = _render_tax_configuration(editados, puc_catalog)
        else:
            tax_configs, tax_profile_metadata = {}, None
        client_name = st.text_input("Nombre del cliente o negocio (opcional)")
        include_timestamp = st.checkbox("Incluir hora en el nombre (útil para pruebas)", value=False)
        export_filename = build_export_filename(
            editados, archivo.name, client_name, include_timestamp=include_timestamp
        )
        st.markdown(f'<div class="banxi-filename">{export_filename}</div>', unsafe_allow_html=True)
        file_size_bytes = int(getattr(archivo, "size", 0) or 0)
        audit_warnings = []
        batch_required = file_size_bytes > RECOMMENDED_UPLOAD_BYTES
        batch_accepted = not batch_required or bool(st.session_state.get("banxi_large_file_batch_accepted"))
        if batch_required:
            audit_warnings.append("Archivo por encima del umbral recomendado de 15 MiB; se aceptó continuar por lotes de clasificación.")
        if omitted_rows:
            audit_warnings.append(f"Se omitieron {omitted_rows} filas durante la lectura.")
        if duplicates:
            audit_warnings.append(f"Se detectaron {len(duplicates)} filas marcadas como posibles duplicados.")
        export_anomalies = find_transaction_anomalies(editados)
        if export_anomalies:
            audit_warnings.append(f"Se detectaron {len(export_anomalies)} alertas de coherencia de signo.")
        special_review_flags = find_special_review_flags(editados)
        review_rule_counts = {}
        for flag in special_review_flags:
            review_rule_counts[flag["regla"]] = review_rule_counts.get(flag["regla"], 0) + 1
        if special_review_flags:
            audit_warnings.append(
                f"{len(special_review_flags)} movimiento(s) con revisión contable y posible no deducibilidad; validar soportes."
            )
        audit_context = {
            "selected_modes": _selected_modes,
            "is_demo": usar_demo,
            "file_size_mib": round(file_size_bytes / (1024 * 1024), 2),
            "recommended_upload_mib": 15.0,
            "batch_required": batch_required,
            "batch_accepted": batch_accepted,
            "warnings": audit_warnings,
            "tax_profile": tax_profile_metadata,
            "puc_company": puc_catalog.get("empresa") if puc_catalog else "Referencias BANXI",
            "review_rule_counts": review_rule_counts,
            "classification": editados.attrs.get("classification_audit", {}),
            "reconciliation": st.session_state.get("banxi_reconciliation_audit", {}),
        }
        report = build_excel_report(
            editados,
            include_puc=include_puc,
            tax_configs=tax_configs,
            audit_context=audit_context,
            puc_catalog=puc_catalog,
        )
        st.download_button(
            "Descargar informe Excel",
            data=report,
            file_name=export_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )
    except BanxiError as exc:
        st.error(str(exc))


