from __future__ import annotations

import re
from dataclasses import dataclass

import openpyxl
import streamlit as st

MODES = (
    "Conciliación bancaria",
    "Asientos contables (PUC)",
    "Revisión tributaria",
)

MAX_UPLOAD_BYTES = 15 * 1024 * 1024


@dataclass
class UploadLimit:
    exceeded: bool
    size_mb: float


def init_paquete1_state() -> None:
    st.session_state.setdefault("selected_modes", ["Conciliación bancaria"])
    st.session_state.setdefault("selected_sheet_name", None)


def render_step01_mode_selector() -> list[str]:
    init_paquete1_state()
    st.subheader("Paso 01 · Alcance del trabajo")
    st.caption("Elige los módulos que quieres usar en esta sesión.")

    selected = st.multiselect(
        "Modos activos",
        options=list(MODES),
        default=[m for m in st.session_state["selected_modes"] if m in MODES],
        key="paquete1_modes_widget",
    )
    st.session_state["selected_modes"] = selected

    with st.expander("Guía rápida: qué revisar en cada paso"):
        st.write("1. Carga un extracto CSV/XLSX de hasta 15 MiB o activa el modo demo.")
        st.write("2. Confirma las columnas y revisa duplicados o advertencias antes de categorizar.")
        st.write("3. Usa los módulos seleccionados para revisar conciliación, referencias PUC o reglas tributarias.")
        st.write("4. Exporta el informe y valida cada propuesta antes de usarla contablemente.")

    with st.expander("Qué cambia según tu selección"):
        st.write("- **Conciliación bancaria:** muestra la carga del auxiliar y el cruce por fecha y monto.")
        st.write("- **Asientos contables (PUC):** muestra la referencia PUC y activa la columna en Movimientos.")
        st.write("- **Revisión tributaria:** muestra controles para reglas manuales de IVA, Retefuente y ReteICA.")
        st.write("- La plantilla empresarial aún no está implementada.")

    with st.expander("Privacidad y revisión"):
        st.write("El modo demo usa cinco movimientos ficticios creados en memoria; no lee ni cambia archivos del usuario.")
        st.write("La categorización con Gemini requiere consentimiento. Los asientos e impuestos exportados son propuestas para revisión humana.")

    if not selected:
        st.warning("Selecciona al menos un modo para habilitar los siguientes pasos.")
    return selected


def clean_export_filename(original_name: str | None, suffix: str = "BANXI_Procesado") -> str:
    base = (original_name or "archivo").rsplit(".", 1)[0]
    base = re.sub(r"^(BANXI_|Procesado_|Output_)+", "", base, flags=re.IGNORECASE)
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "archivo"
    return f"{suffix}_{base}.xlsx"


def evaluate_upload_limit(file_size_bytes: int | None) -> UploadLimit:
    size = int(file_size_bytes or 0)
    size_mb = round(size / (1024 * 1024), 2)
    return UploadLimit(exceeded=size > MAX_UPLOAD_BYTES, size_mb=size_mb)


def render_upload_ux_gate(uploaded_file) -> tuple[str | None, UploadLimit, bool]:
    init_paquete1_state()
    if uploaded_file is None:
        return None, UploadLimit(False, 0.0), False

    limit = evaluate_upload_limit(getattr(uploaded_file, "size", None))
    sheet_names: list[str] = []
    if (uploaded_file.name or "").lower().endswith((".xlsx", ".xlsm")):
        try:
            wb = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=False)
            sheet_names = list(wb.sheetnames)
            wb.close()
            uploaded_file.seek(0)
        except Exception:
            sheet_names = []

    selected_sheet = None
    if sheet_names:
        default_idx = 0
        if st.session_state.get("selected_sheet_name") in sheet_names:
            default_idx = sheet_names.index(st.session_state["selected_sheet_name"])
        selected_sheet = st.selectbox("Hoja de Excel a procesar", sheet_names, index=default_idx)
        st.session_state["selected_sheet_name"] = selected_sheet

    if limit.exceeded:
        st.error(f"El archivo pesa {limit.size_mb} MiB y supera el límite de 15 MiB. Divide el archivo antes de subirlo; BANXI no procesa archivos grandes por lotes.")

    return selected_sheet, limit, not limit.exceeded


def aplicar_fix_uploader_clic() -> None:
    import streamlit as st
    st.markdown(
        """
        <style>
        [data-testid="stFileUploader"] { position: relative; z-index: 20; }
        [data-testid="stFileUploader"]::before,
        [data-testid="stFileUploader"]::after { pointer-events: none !important; }
        [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"],
        [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"] * {
            position: relative; z-index: 21; pointer-events: auto !important;
        }
        [data-testid="stAppViewBlockContainer"] { padding-bottom: 6rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )
def render_bottom_export_bar(default_client: str = "cliente"):
    """Mantiene cliente, fecha y hora (Bogotá -05:00) anclados al fondo."""
    import streamlit as st

    st.session_state.setdefault("banxi_cliente_archivo", default_client)
    st.session_state.setdefault("banxi_incluir_fecha", True)
    st.session_state.setdefault("banxi_incluir_hora", True)

    st.markdown(
        """
        <style>
        .banxi-bottom-anchor {
            position: sticky;
            bottom: 0;
            z-index: 50;
            background: rgba(14, 17, 23, 0.96);
            border-top: 1px solid rgba(255, 255, 255, 0.14);
            padding: 0.65rem 0.85rem 0.45rem 0.85rem;
            margin-top: 1.25rem;
            backdrop-filter: blur(6px);
        }
        </style>
        <div class="banxi-bottom-anchor"></div>
        """,
        unsafe_allow_html=True,
    )

    with st.container():
        st.caption("Archivo y hora local (Bogotá -05:00) — siempre al fondo")
        c1, c2, c3 = st.columns([2.4, 1, 1])
        with c1:
            cliente = st.text_input(
                "Nombre del cliente",
                key="banxi_cliente_archivo",
                placeholder="Ej. ABC_SAS",
            )
        with c2:
            incluir_fecha = st.checkbox("Incluir fecha", key="banxi_incluir_fecha")
        with c3:
            incluir_hora = st.checkbox("Incluir hora", key="banxi_incluir_hora")

    return {
        "client_name": (cliente or "cliente").strip(),
        "include_date": bool(incluir_fecha),
        "include_time": bool(incluir_hora),
    }
