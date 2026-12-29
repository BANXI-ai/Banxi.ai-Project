from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable

import openpyxl
import streamlit as st

MODES = (
    "Conciliación bancaria",
    "Asientos contables (PUC)",
    "Aplicar plantilla empresarial",
    "Revisión tributaria",
)

BATCH_THRESHOLD_BYTES = 15 * 1024 * 1024


@dataclass
class BatchConsent:
    required: bool
    accepted: bool
    size_mb: float
    estimated_batches: int


def init_paquete1_state() -> None:
    st.session_state.setdefault("selected_modes", ["Conciliación bancaria"])
    st.session_state.setdefault("batch_consent_accepted", False)
    st.session_state.setdefault("selected_sheet_name", None)


def render_step01_mode_selector() -> list[str]:
    init_paquete1_state()
    st.subheader("Paso 01 · Alcance del trabajo")
    st.caption("Elige qué quieres hacer hoy; los pasos 02–04, la IA y las hojas exportadas se adaptan.")

    selected = st.multiselect(
        "Modos activos",
        options=list(MODES),
        default=[m for m in st.session_state["selected_modes"] if m in MODES],
        key="paquete1_modes_widget",
    )
    st.session_state["selected_modes"] = selected

    with st.expander("Qué cambia según tu selección"):
        st.write("- **Conciliación bancaria:** pide auxiliar/extracto y habilita tolerancia de cruce.")
        st.write("- **Asientos contables (PUC):** enfoca la IA en propuestas débito/crédito.")
        st.write("- **Aplicar plantilla empresarial:** exige formato base y preserva fórmulas.")
        st.write("- **Revisión tributaria:** activa alertas de IVA, Retefuente y ReteICA.")

    if not selected:
        st.warning("Selecciona al menos un modo para habilitar los siguientes pasos.")
    return selected


def clean_export_filename(original_name: str | None, suffix: str = "BANXI_Procesado") -> str:
    base = (original_name or "archivo").rsplit(".", 1)[0]
    base = re.sub(r"^(BANXI_|Procesado_|Output_)+", "", base, flags=re.IGNORECASE)
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "archivo"
    return f"{suffix}_{base}.xlsx"


def evaluate_batch_consent(file_size_bytes: int | None, batch_size_mb: float = 15.0) -> BatchConsent:
    size = int(file_size_bytes or 0)
    size_mb = round(size / (1024 * 1024), 2)
    required = size > BATCH_THRESHOLD_BYTES
    batches = max(1, math.ceil(size_mb / batch_size_mb)) if required else 1
    accepted = True if not required else bool(st.session_state.get("batch_consent_accepted", False))
    return BatchConsent(required=required, accepted=accepted, size_mb=size_mb, estimated_batches=batches)


def render_upload_ux_gate(uploaded_file) -> tuple[str | None, BatchConsent, bool]:
    init_paquete1_state()
    if uploaded_file is None:
        return None, BatchConsent(False, False, 0.0, 0), False

    consent = evaluate_batch_consent(getattr(uploaded_file, "size", None))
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

    if consent.required:
        st.error(
            f"El archivo pesa {consent.size_mb} MB (supera 15 MB). "
            f"Se procesará por partes (~{consent.estimated_batches} lotes) y el resultado puede tener imprecisiones; "
            "requiere revisión humana antes de cerrar."
        )
        accepted = st.checkbox(
            "Lectura obligatoria: acepto el procesamiento por lotes y entiendo que debo revisar totales, cruces y asientos.",
            value=bool(st.session_state.get("batch_consent_accepted", False)),
            key="paquete1_batch_checkbox",
        )
        st.session_state["batch_consent_accepted"] = accepted
        consent.accepted = accepted

    return selected_sheet, consent, bool(consent.accepted)


def write_soporte_tecnico_audit(
    wb: openpyxl.Workbook,
    selected_modes: Iterable[str],
    sheet_name: str | None,
    consent: BatchConsent,
    export_filename: str,
) -> None:
    ws_name = "Soporte_Tecnico"
    ws = wb[ws_name] if ws_name in wb.sheetnames else wb.create_sheet(title=ws_name)

    rows = [
        ("Campo", "Valor"),
        ("Archivo_Exportado", export_filename),
        ("Modos_Seleccionados", ", ".join(selected_modes) if selected_modes else "Ninguno"),
        ("Hoja_Origen", sheet_name or "N/A"),
        ("Tamano_MB", consent.size_mb),
        ("PROCESAMIENTO_POR_LOTES", "SI (>15 MB)" if consent.required else "NO"),
        ("Lotes_Estimados", consent.estimated_batches),
        ("Consentimiento_Obligatorio_Aceptado", "SI" if consent.accepted else "NO"),
        (
            "Nota_Auditoria",
            "Procesado por partes: verificar cruces, duplicados y partida doble antes de contabilizar."
            if consent.required
            else "Verificar partida doble y soportes antes de contabilizar.",
        ),
    ]

    start_row = ws.max_row + 2 if ws.max_row > 1 or ws["A1"].value is not None else 1
    for offset, (k, v) in enumerate(rows):
        ws.cell(row=start_row + offset, column=1, value=k)
        ws.cell(row=start_row + offset, column=2, value=v)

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