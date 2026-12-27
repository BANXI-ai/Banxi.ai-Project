"""BANXI Streamlit interface for reviewing and classifying bank movements."""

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
from banxi.categorization import categorize_transactions
from banxi.config import (
    CATEGORIES,
    GEMINI_COOLDOWN_SECONDS,
    MAX_CATEGORIZATION_ROWS,
    NON_OPERATIONAL_CATEGORIES,
    PUC_REFERENTIAL,
    PUC_REFERENTIAL_NOTE,
    get_api_key,
)
from banxi.errors import BanxiError
from banxi.export import build_excel_report, build_export_filename
from banxi.ingestion import read_transaction_file
from banxi.service import categorize, find_possible_duplicates, find_transaction_anomalies, format_cop, format_date, prepare_transactions, summarize_financial_flows


def obtener_api_key():
    """Compatibility wrapper retained for the original Streamlit app."""
    try:
        return get_api_key(st.secrets)
    except Exception:
        return get_api_key({})


def categorizar(movs, key):
    """Compatibility wrapper retained for the original categorization entry point."""
    progress = st.progress(0.0)
    return categorize_transactions(movs, key, progress_callback=progress.progress)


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
    if authenticate_session(st.session_state, candidate, valid_codes):
        st.session_state.pop("banxi_access_error", None)
    else:
        st.session_state["banxi_access_error"] = True
    st.session_state.pop("banxi_membership_code", None)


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


st.set_page_config(page_title="BANXI | Finanzas claras", layout="wide")
st.markdown(
    """
    <style>
      :root {color-scheme: dark;}
      html, body, [class*="stApp"] {font-family: Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; font-feature-settings: "tnum";}
      .stApp {background: radial-gradient(ellipse 72% 34% at 50% 0%, rgba(124,58,237,.085) 0%, rgba(124,58,237,0) 72%), #0B0F17; color: #F8FAFC;}
      [data-testid="stDataFrame"] *, [data-testid="stTable"] *, input, button {font-variant-numeric: tabular-nums; font-feature-settings: "tnum";}
      #MainMenu, footer, [data-testid="stAppDeployButton"], [data-testid="stDecoration"] {visibility: hidden;}
      header[data-testid="stHeader"] {background: transparent;}
      .block-container {max-width: 1200px; width:100%; margin:0 auto; padding: .85rem 2rem 4rem;}
      h1, h2, h3, h4 {color: #F8FAFC; letter-spacing: -.025em;}
      h1 {font-size: 1.85rem; font-weight: 650;}
      h2 {font-size: 1.28rem; font-weight: 600; margin-top: 2rem;}
      p, [data-testid="stCaptionContainer"] {color: #94A3B8;}
      .banxi-brand-row {display:flex; align-items:center; gap:14px; margin:0 0 .55rem; padding:.25rem 0 .8rem .8rem; border-left:2px solid rgba(139,92,246,.58); background:linear-gradient(90deg,rgba(124,58,237,.055),transparent 48%);}
      .banxi-brand {font-size:1.45rem; line-height:1; font-weight:750; letter-spacing:.06em; color:#F8FAFC;}
      .banxi-status {font-size:.72rem; color:#C4B5FD; background:rgba(124,58,237,.10); border:1px solid rgba(139,92,246,.28); padding:.32rem .62rem; border-radius:999px;}
      .banxi-subtitle {margin:.2rem 0 1.2rem; color:#94A3B8; font-size:.94rem;}
      .banxi-rule {height:1px; background:#1F2937; margin:0 0 1.6rem;}
      .banxi-section {display:flex; align-items:flex-start; gap:.8rem; margin:1.65rem 0 .9rem;}
      .banxi-section-number {display:inline-flex; align-items:center; justify-content:center; min-width:2rem; height:2rem; border:1px solid #263244; border-radius:9px; color:#93C5FD; background:#111827; font-size:.72rem; font-weight:650; letter-spacing:.04em;}
      .banxi-section-title {color:#F8FAFC; font-size:1.08rem; line-height:1.25; font-weight:620; letter-spacing:-.015em;}
      .banxi-section-detail {margin-top:.18rem; color:#64748B; font-size:.76rem;}
      .banxi-steps {display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:0; margin:.6rem 0 1.8rem; border:1px solid #1F2937; border-radius:12px; overflow:hidden; background:#111827;}
      .banxi-step {padding:.9rem 1rem; min-height:68px; border-right:1px solid #1F2937; transition:background-color .18s ease,border-color .18s ease,transform .18s ease;}
      .banxi-step:last-child {border-right:0;}
      .banxi-step b {display:block; color:#64748B; font-size:.7rem; letter-spacing:.08em; margin-bottom:.28rem;}
      .banxi-step span {color:#E2E8F0; font-size:.84rem; font-weight:550;}
      .banxi-step:first-child {background:rgba(124,58,237,.085); box-shadow:inset 0 2px 0 rgba(139,92,246,.74);}
      .banxi-step:first-child b {color:#A78BFA;}
      .banxi-step:hover {background:rgba(139,92,246,.065); border-color:rgba(139,92,246,.32); transform:translateY(-1px);}
      .banxi-kpi {box-sizing:border-box; height:138px; display:flex; flex-direction:column; justify-content:space-between; background:#111827; border:1px solid #1F2937; border-radius:12px; padding:1rem 1.05rem; overflow:hidden; transition:transform .18s ease,border-color .18s ease,background-color .18s ease;}
      .banxi-kpi:hover {transform:translateY(-2px); border-color:rgba(139,92,246,.42); background:#131A29;}
      .banxi-kpi-label {display:block; color:#94A3B8; font-size:.77rem; font-weight:550; line-height:1.3;}
      .banxi-kpi strong {display:block; color:#F8FAFC; font-size:clamp(1.02rem,1.5vw,1.4rem); line-height:1.2; font-weight:650; letter-spacing:-.025em; white-space:nowrap;}
      .banxi-kpi small {font-size:.7rem; color:#64748B;}
      .banxi-kpi.income strong {color:#10B981;}
      .banxi-kpi.expense strong {color:#F87171;}
      .banxi-kpi.balance strong {color:#E2E8F0;}
      .banxi-nonop {background:#111827; border:1px solid #1F2937; border-radius:12px; padding:.9rem 1rem; margin:.8rem 0 1.2rem;}
      .banxi-nonop-title {font-size:.82rem; font-weight:600; color:#E2E8F0; margin-bottom:.65rem;}
      .banxi-nonop-grid {display:grid; grid-template-columns:1fr 1fr; gap:.6rem 1.2rem; align-items:center;}
      .banxi-nonop-item {display:flex; justify-content:space-between; align-items:center; gap:.8rem;}
      .banxi-nonop-label {font-size:.74rem; color:#94A3B8;}
      .banxi-nonop-value {font-size:.8rem; color:#CBD5E1; text-align:right;}
      .banxi-nonop-total {grid-column:1 / -1; border-top:1px solid #263244; padding-top:.6rem; color:#F8FAFC; font-size:.8rem; font-weight:600; text-align:right; white-space:nowrap;}
      div[data-testid="stFileUploader"] {background:#111827; border:1px solid #1F2937; border-radius:12px; padding:.65rem;}
      div[data-testid="stFileUploaderDropzone"] {background:#0B0F17; border:1px dashed #334155; border-radius:10px;}
      div[data-testid="stTextInput"] [data-baseweb="input"] {background:#0B0F17; border:1px solid #1F2937; border-radius:10px;}
      div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within {border-color:#2563EB; box-shadow:none;}
      div[data-testid="stSelectbox"] [data-baseweb="select"] > div {background:#0B0F17; border:1px solid #1F2937; border-radius:10px;}
      div[data-testid="stSelectbox"] [data-baseweb="select"] > div:focus-within {border-color:#2563EB; box-shadow:none;}
      div[data-testid="stAlert"] {border-radius:10px; border:1px solid #1F2937; background:#111827;}
      div[data-testid="stAlert"] p {color:#CBD5E1;}
      div[data-testid="stButton"] button, div[data-testid="stDownloadButton"] button {border:1px solid #1F2937; border-radius:10px; font-weight:600; transition:background .15s ease,border-color .15s ease;}
      div[data-testid="stButton"] button[kind="primary"], div[data-testid="stDownloadButton"] button {background:#7C3AED; color:#FFFFFF; border-color:#7C3AED; transition:background-color .18s ease,border-color .18s ease,transform .18s ease;}
      div[data-testid="stButton"] button[kind="primary"]:hover, div[data-testid="stDownloadButton"] button:hover {background:#8B5CF6; border-color:#8B5CF6; color:#FFFFFF; transform:translateY(-1px);}
      div[data-testid="stButton"] button:not([kind="primary"]) {background:#111827; color:#E2E8F0;}
      .banxi-filename {display:inline-block; max-width:100%; overflow-wrap:anywhere; padding:.52rem .75rem; background:#111827; color:#CBD5E1; border:1px solid #263244; border-radius:8px; font: .78rem ui-monospace, SFMono-Regular, Consolas, monospace; font-variant-numeric:tabular-nums;}
      @media (max-width: 800px) {.block-container{padding:.65rem 1rem 3rem}.banxi-steps{grid-template-columns:repeat(2,minmax(0,1fr))}.banxi-step:nth-child(2){border-right:0}.banxi-step:nth-child(-n+2){border-bottom:1px solid #1F2937}.banxi-nonop-grid{grid-template-columns:1fr}.banxi-nonop-total{grid-column:1}}
    </style>
    """,
    unsafe_allow_html=True,
)
st.markdown('<div class="banxi-brand-row"><span class="banxi-brand">BANXI</span><span class="banxi-status">Local · Privado</span></div><div class="banxi-subtitle">Control financiero claro para los movimientos de tu negocio.</div><div class="banxi-rule"></div>', unsafe_allow_html=True)
membership_codes = configured_access_codes()
if not is_authenticated(st.session_state):
    _section_heading("01", "Acceso de membresía", "Ingresa tu código para abrir el espacio financiero")
    st.caption("Los archivos se procesan en memoria, sin guardarse en disco. El piloto tiene cupo y uso acotado.")
    lock_remaining = access_lock_remaining(st.session_state)
    if not membership_codes:
        st.error("El acceso está cerrado porque no hay códigos configurados. Define BANXI_ACCESS_CODES en el entorno o en Streamlit Secrets.")
    with st.form("banxi_membership_access_form", clear_on_submit=True):
        st.text_input("Código de membresía", type="password", key="banxi_membership_code", autocomplete="off", disabled=lock_remaining > 0)
        st.form_submit_button(
            "Entrar a BANXI",
            type="primary",
            disabled=not membership_codes or lock_remaining > 0,
            on_click=_submit_membership_code,
        )
    if lock_remaining:
        st.error(f"Demasiados intentos. Espera {lock_remaining} segundos para volver a intentar.")
    elif st.session_state.get("banxi_access_error"):
        st.error("El código de membresía no es válido.")
    st.stop()

with st.sidebar:
    st.markdown("### BANXI")
    st.caption("Sesión con acceso de membresía")
    if st.button("Cerrar sesión", key="banxi_logout"):
        close_session(st.session_state)
        st.rerun()

st.markdown(
    '<div class="banxi-steps">'
    '<div class="banxi-step"><b>01</b><span>Cargar extracto</span></div>'
    '<div class="banxi-step"><b>02</b><span>Revisión y clasificación</span></div>'
    '<div class="banxi-step"><b>03</b><span>Análisis financiero</span></div>'
    '<div class="banxi-step"><b>04</b><span>Exportar informe</span></div>'
    '</div>',
    unsafe_allow_html=True,
)

_section_heading("01", "Cargar extracto", "Archivo CSV o Excel · máximo 15 MB")
archivo = st.file_uploader("Selecciona un archivo", type=["csv", "xlsx"], label_visibility="collapsed", key="banxi_upload")
if archivo is None:
    st.info("Carga un extracto para comenzar. Puedes elegir las columnas después de subirlo.")
    st.stop()

try:
    file_bytes = archivo.getvalue()
    fingerprint = hashlib.sha256(file_bytes).hexdigest()
    if st.session_state.get("datos_banxi_fingerprint") != fingerprint:
        st.session_state.pop("datos_banxi", None)
        st.session_state["datos_banxi_fingerprint"] = fingerprint
    df = read_transaction_file(BytesIO(file_bytes), archivo.name)
    omitted_rows = int(df.attrs.get("rows_omitted", 0))
    if omitted_rows:
        st.caption(f"Se omitieron {omitted_rows} filas de metadatos, resumen/totales, vacías o con fecha/monto inválido.")
except BanxiError as exc:
    st.error(str(exc))
    st.stop()

_section_heading("02", "Revisión y clasificación", "Confirma las columnas del extracto y revisa posibles duplicados")
c1, c2, c3 = st.columns(3)
col_fecha = c1.selectbox("Fecha", df.columns)
col_desc = c2.selectbox("Descripción", df.columns, index=min(1, len(df.columns) - 1))
col_monto = c3.selectbox(
    "Monto (ingresos positivos y gastos negativos)", df.columns,
    index=list(df.columns).index("Monto") if "Monto" in df.columns else min(2, len(df.columns) - 1),
)

analysis_signature = repr((fingerprint, col_fecha, col_desc, col_monto))
if st.session_state.get("datos_banxi_signature") != analysis_signature:
    st.session_state.pop("datos_banxi", None)
    st.session_state["datos_banxi_signature"] = analysis_signature

try:
    datos = prepare_transactions(df, col_fecha, col_desc, col_monto)
except BanxiError as exc:
    st.error(str(exc))
    st.stop()

preview = datos.head(10).copy()
preview["fecha"] = preview["fecha"].map(format_date)
preview["monto"] = preview["monto"].map(format_cop)
st.dataframe(preview, use_container_width=True, hide_index=True)

duplicates = find_possible_duplicates(datos)
if duplicates:
    st.warning(f"Hay {len(duplicates)} filas que podrían ser movimientos duplicados. Revísalas antes de categorizar; no se eliminaron.")

mask_sensitive = st.checkbox(
    "Ocultar posibles números de cuenta, NIT o cédulas antes de enviar a Gemini",
    value=True,
    key="banxi_privacy_mask",
)

st.info(
    "Antes de categorizar: las descripciones y los montos de este archivo se enviarán a Google Gemini para su clasificación."
)
acepta_envio_a_gemini = st.checkbox(
    "Acepto enviar las descripciones y los montos del archivo a Google Gemini para clasificarlos.",
    key="banxi_gemini_consent",
)

gemini_cooldown_remaining = session_cooldown_remaining(
    st.session_state,
    key=GEMINI_LAST_REQUEST_KEY,
    seconds=GEMINI_COOLDOWN_SECONDS,
)
too_many_rows = len(datos) > MAX_CATEGORIZATION_ROWS
if too_many_rows:
    st.warning(f"El piloto permite categorizar hasta {MAX_CATEGORIZATION_ROWS} movimientos por archivo.")
elif gemini_cooldown_remaining:
    st.caption(f"Espera {gemini_cooldown_remaining} segundos antes de iniciar otra categorización.")

if st.button(
    "Categorizar con Gemini",
    type="primary",
    disabled=not acepta_envio_a_gemini or too_many_rows or gemini_cooldown_remaining > 0,
):
    api_key = obtener_api_key()
    if not api_key:
        st.error("Falta configurar GEMINI_API_KEY en los Secrets de Streamlit o en el entorno.")
        st.stop()
    try:
        mark_session_request(st.session_state, key=GEMINI_LAST_REQUEST_KEY)
        with st.spinner("Analizando movimientos..."):
            progress = st.progress(0.0)
            st.session_state["datos_banxi"] = categorize(
                datos, api_key, progress_callback=progress.progress, mask_sensitive=mask_sensitive
            )
        st.success("Categorización terminada. Revisa los resultados.")
    except BanxiError as exc:
        st.error(str(exc))
    except Exception:
        st.error("Ocurrió un error inesperado al analizar el archivo. Revisa el formato e inténtalo de nuevo.")

if "datos_banxi" in st.session_state:
    editados = st.session_state["datos_banxi"].copy()
    st.markdown("### Movimientos y métricas")
    include_puc = st.toggle("Incluir columna PUC referencial (Colombia)", value=False)
    if include_puc:
        st.caption(PUC_REFERENTIAL_NOTE + ".")
        editados["Cuenta PUC referencial"] = editados["categoria"].map(PUC_REFERENTIAL).fillna("Sin referencia")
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
            use_container_width=True,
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
            editados["Cuenta PUC referencial"] = editados["categoria"].map(PUC_REFERENTIAL).fillna("Sin referencia")
        st.session_state["datos_banxi"] = editados

    _section_heading("03", "Análisis financiero", "Resumen de ingresos y gastos operativos")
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
        st.altair_chart((spend_bars + spend_labels).properties(height=max(190, len(spend_data) * 38), padding={"left": 4, "right": 112, "top": 8, "bottom": 8}).configure(background="transparent").configure_view(stroke=None), use_container_width=True)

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
    st.altair_chart((compare_bars + compare_labels).properties(height=150, padding={"left": 4, "right": 112, "top": 8, "bottom": 8}).configure(background="transparent").configure_view(stroke=None), use_container_width=True)

    _section_heading("04", "Exportar informe", "Descarga el detalle y el resumen financiero")
    try:
        client_name = st.text_input("Nombre del cliente o negocio (opcional)")
        include_timestamp = st.checkbox("Incluir hora en el nombre (útil para pruebas)", value=False)
        export_filename = build_export_filename(
            editados, archivo.name, client_name, include_timestamp=include_timestamp
        )
        st.markdown(f'<div class="banxi-filename">{export_filename}</div>', unsafe_allow_html=True)
        report = build_excel_report(editados, include_puc=include_puc)
        st.download_button(
            "Descargar informe Excel",
            data=report,
            file_name=export_filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )
    except BanxiError as exc:
        st.error(str(exc))
