from __future__ import annotations

import base64
import hashlib
from datetime import datetime
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid
import zipfile
from zoneinfo import ZoneInfo

import cv2
import numpy as np
import streamlit as st

from src.pdf_editor import detect_ticket_template, edit_ticket_fields, inspect_pdf, inspect_ticket_fields
from src.pdf_preview import pdf_page_count as count_pdf_pages
from src.pdf_preview import render_pdf_page as render_page_png
from src.number_ocr import read_number_below_qr
from src.pipeline import process_image
from src.reconstruction import encode_png


APP_DIR = Path(__file__).resolve().parent
DEFAULT_TEMPLATE_PATHS = {
    "Plantilla Teleticket": APP_DIR / "assets" / "plantilla-teleticket.pdf",
    "Plantilla Ticketmaster": APP_DIR / "assets" / "plantilla-ticketmaster.pdf",
    "Plantilla Joinnus": APP_DIR / "assets" / "plantilla-joinnus.pdf",
}
DEFAULT_JOINNUS_EVENT_IMAGE_PATH = APP_DIR / "assets" / "sound-music-festival-2026.jpg"
JOINNUS_SOUND_MUSIC_DEFAULTS = {
    "event": "SOUND MUSIC FESTIVAL 2026",
    "day": "Sábado",
    "date": "07 de noviembre, 2026",
    "time": "03:00 PM",
    "location": "ESTADIO NACIONAL",
    "address": "CL. JOSÉ DÍAZ S/N, CERCADO DE LIMA, LIMA",
    "ticket_type": "OCCIDENTE",
    "category": "CORTESÍA",
    "price": "S/ 0.00",
    "row": "",
    "seat": "",
    "producer": "SOUND MUSIC ENTERTAINMENT",
    "ruc": "20607594041",
    "attendee_name": "PROHIBIDA SU VENTA",
    "attendee_dni": "00000000",
}
FESTHOLIC_GENERATION_ENDPOINT = "https://festholic.com/api/digitalizer/generation"
MAX_SEAT_TICKETS = 60
QR_PIPELINE_VERSION = "2026-11-07-mobile-payload-v2"

st.set_page_config(page_title="Digitalizador de entradas | Festholic", page_icon="🎟️", layout="wide")

st.html(APP_DIR / "assets" / "workspace.css")


def current_festholic_token() -> str:
    value = st.query_params.get("festholic_token", "")
    return str(value[0] if isinstance(value, list) and value else value or "")


@st.cache_data(show_spinner=False, ttl=60, max_entries=256)
def verify_festholic_access(token: str) -> dict:
    """Comprueba en Festholic que el token pertenece a un correo autorizado."""
    if not token:
        return {"allowed": False, "error": "Abre el digitalizador desde tu cuenta de Festholic."}
    request = Request(
        "https://festholic.com/api/digitalizer/verify",
        data=json.dumps({"token": token}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Festholic-Digitalizer/1.0"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        try:
            result = json.loads(error.read().decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            result = {"allowed": False, "error": "Tu cuenta no tiene acceso al digitalizador."}
    except (URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
        result = {"allowed": False, "error": "No pudimos confirmar tu acceso. Vuelve a entrar desde Festholic."}
    return result if isinstance(result, dict) else {"allowed": False}


def require_festholic_access() -> None:
    token = current_festholic_token()
    if not token:
        st.markdown(
            """
            <div class="access-gate-shell"><section class="access-gate">
                <span class="wordmark">festholic</span>
                <h2>Digitalizador de entradas</h2>
                <p>Prepara y descarga tus entradas en PDF desde el panel de Festholic.</p>
                <div class="access-gate__actions">
                    <a class="access-gate__button" href="https://festholic.com/generador-pdf" target="_blank" rel="noopener">Abrir en Festholic</a>
                    <a class="access-gate__button" href="https://wa.me/51968424445" target="_blank" rel="noopener">Ayuda por WhatsApp</a>
                </div>
            </section></div>
            """,
            unsafe_allow_html=True,
        )
        st.stop()
    result = verify_festholic_access(token)
    if result.get("allowed") is True:
        return
    message = escape(str(result.get("error") or "Acceso restringido."))
    st.markdown(
        f"""
        <div class="access-gate-shell"><section class="access-gate">
          <div class="access-gate__card">
            <span class="access-gate__icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="10" width="16" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/><path d="M12 14v3"/></svg></span>
            <div class="access-gate__eyebrow">ACCESO PRIVADO</div>
            <h2>Digitalización por solicitud</h2>
            <p class="access-gate__copy">{message}<br>Escríbenos para solicitar acceso con tu correo y usar la herramienta, o para pedir la digitalización de tus entradas.</p>
            <div class="access-gate__note"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a4 4 0 0 1-4 4H8l-5 3 1.7-5A7 7 0 0 1 3 12V8a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4z"/></svg>Atención directa con Keenscy Sanchez</div>
            <div class="access-gate__actions">
              <a class="access-gate__button access-gate__button--whatsapp" href="https://wa.me/51968424445?text=Hola%2C%20quiero%20solicitar%20acceso%20al%20digitalizador%20con%20mi%20correo" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 11.5a8.5 8.5 0 0 1-12.6 7.4L3 21l2.1-5.3A8.5 8.5 0 1 1 21 11.5z"/><path d="M8.5 8.5c.5 3 2 4.5 5 5"/></svg>Contactar · +51 968 424 445</a>
              <a class="access-gate__button access-gate__button--panel" href="https://festholic.com/"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m15 18-6-6 6-6"/></svg>Volver al panel</a>
            </div>
            <div class="access-gate__footer">Festholic · Servicio de digitalización de entradas</div>
          </div>
        </section></div>
        """,
        unsafe_allow_html=True,
    )
    st.stop()


@st.cache_data(show_spinner=False, max_entries=64)
def digitalize_qr(data: bytes, pipeline_version: str):
    # La versión forma parte de la llave del caché. Cuando cambia el pipeline,
    # los archivos ya procesados se analizan nuevamente en todos los dispositivos.
    del pipeline_version
    raw = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("El archivo no pudo interpretarse como una imagen válida.")
    return image, process_image(image)


@st.cache_resource(show_spinner=False)
def load_number_ocr_engine():
    from rapidocr import RapidOCR

    return RapidOCR()


@st.cache_data(show_spinner=False, max_entries=64)
def detect_printed_number(data: bytes, qr_points: tuple[tuple[float, float], ...]) -> str:
    raw = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        return ""
    return read_number_below_qr(
        image,
        np.asarray(qr_points, dtype=np.float32),
        load_number_ocr_engine(),
    )


@st.cache_data(show_spinner=False, max_entries=40)
def build_ticket_pdf(
    pdf_data: bytes,
    fields: dict,
    event_image: bytes | None,
    image_mode: str,
    qr_png: bytes | None,
) -> bytes:
    """Genera un PDF y lo guarda en caché: solo se rehacen las entradas que cambian."""
    return edit_ticket_fields(
        pdf_data, fields, event_image=event_image, image_mode=image_mode, reconstructed_qr=qr_png
    )


def section_intro(title: str, description: str) -> None:
    st.markdown(
        f'<div class="section-heading"><h2>{escape(title)}</h2><p>{escape(description)}</p></div>',
        unsafe_allow_html=True,
    )


@st.cache_data(show_spinner=False, max_entries=32)
def pdf_page_count(data: bytes) -> int:
    return count_pdf_pages(data)


@st.cache_data(show_spinner=False, max_entries=24)
def render_pdf_page(data: bytes, page_index: int, zoom: float) -> bytes:
    return render_page_png(data, page_index, zoom)


def new_ticket_identity() -> dict[str, str]:
    return {
        "number": str(10_000 + secrets.randbelow(90_000)),
        "code": "".join(str(secrets.randbelow(10)) for _ in range(16)),
        "purchase": str(10_000_000 + secrets.randbelow(90_000_000)),
        "ticket": str(10_000_000 + secrets.randbelow(90_000_000)),
        "transaction": secrets.token_hex(10).upper(),
        "purchase_date": current_purchase_timestamp(),
    }


def current_purchase_timestamp() -> str:
    """Fecha de emisión en la zona horaria de Festholic (Lima)."""
    return datetime.now(ZoneInfo("America/Lima")).strftime("%d/%m/%Y - %I:%M:%S %p")


def rotate_ticket_identity() -> None:
    """Prepara identificadores nuevos después de entregar cada descarga."""
    st.session_state.ticket_identity = new_ticket_identity()


def qr_file_key(name: str, data: bytes) -> str:
    """Identificador estable para conservar los números durante cada edición."""
    digest = hashlib.sha256(data).hexdigest()[:20]
    return f"{name}:{digest}"


def batch_ticket_identity(key: str) -> dict[str, str]:
    identities = st.session_state.setdefault("batch_ticket_identities", {})
    if key not in identities:
        identities[key] = new_ticket_identity()
    return identities[key]


def rotate_batch_identities() -> None:
    """Hace que el siguiente ZIP utilice identificadores visibles nuevos."""
    st.session_state.batch_ticket_identities = {}


def festholic_tracking_token() -> str:
    return current_festholic_token()


def register_generation(entry_count: int, mode: str, event_id: str) -> bool:
    """Registra la descarga únicamente cuando existe una sesión firmada por Festholic."""
    token = festholic_tracking_token()
    if not token:
        return False
    payload = json.dumps({
        "token": token,
        "eventId": event_id,
        "entryCount": entry_count,
        "mode": mode,
    }).encode("utf-8")
    request = Request(
        FESTHOLIC_GENERATION_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "Festholic-Digitalizer/1.0"},
        method="POST",
    )
    for attempt in range(3):
        try:
            with urlopen(request, timeout=7) as response:
                return 200 <= response.status < 300
        except (HTTPError, URLError, TimeoutError, ValueError):
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    return False


def complete_download(entry_count: int, mode: str, completion_key: str = "") -> None:
    event_id = st.session_state.setdefault("download_event_id", str(uuid.uuid4()))
    st.session_state.last_generation_tracked = register_generation(entry_count, mode, event_id)
    st.session_state.download_event_id = str(uuid.uuid4())
    if mode == "batch":
        rotate_batch_identities()
    else:
        rotate_ticket_identity()
    if completion_key:
        st.session_state.completion_modal_key = completion_key


def safe_pdf_filename(value: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value).strip().rstrip(".")
    if name.lower().endswith(".pdf"):
        name = name[:-4].strip().rstrip(".")
    return f"{name or 'E-ticket'}.pdf"


def safe_filename_stem(value: str, fallback: str = "E-ticket") -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value).strip().rstrip(".")
    if name.lower().endswith(".zip"):
        name = name[:-4].strip().rstrip(".")
    return name or fallback


def default_ticket_name(row: str = "", seat: str = "") -> str:
    """Construye el nombre automático con la ubicación cuando corresponde."""
    parts = ["E-ticket"]
    if seat.strip():
        parts.extend(["Asiento", safe_filename_stem(seat.strip(), "x")])
    if row.strip():
        parts.extend(["Fila", safe_filename_stem(row.strip(), "x")])
    return "-".join(parts)


def build_ticket_zip(entries: list[tuple[str, bytes]]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, pdf_bytes in entries:
            archive.writestr(filename, pdf_bytes)
    return output.getvalue()


def render_pdf_preview(data: bytes | None) -> None:
    if not data:
        st.info("Selecciona un PDF para mostrar la vista previa.")
        return
    try:
        total_pages = pdf_page_count(data)
        document_key = hashlib.sha256(data).hexdigest()[:12]
        page_column, zoom_column = st.columns([1, 1.25])
        with page_column:
            page_number = st.selectbox(
                "Página",
                options=list(range(1, total_pages + 1)),
                key=f"preview_page_{document_key}",
            )
        with zoom_column:
            zoom = st.select_slider(
                "Zoom",
                options=[1.0, 1.25, 1.5, 1.75, 2.0],
                value=1.25,
                format_func=lambda value: f"{round(value * 100)}%",
                key="preview_zoom",
            )
        image = render_pdf_page(data, page_number - 1, zoom)
        st.image(image, caption=f"Página {page_number} de {total_pages}", width="stretch")

    except (ValueError, RuntimeError) as error:
        st.error(f"No se pudo renderizar la vista previa: {error}", icon="🚨")


def _qr_preview_data_url(image: np.ndarray | bytes, *, reconstructed: bool = False) -> str:
    """Genera una imagen ligera para la miniatura y su ampliación en lotes."""
    if isinstance(image, bytes):
        source = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
    else:
        source = image
    if source is None or source.size == 0:
        return ""
    height, width = source.shape[:2]
    scale = min(1.0, 720 / max(height, width))
    if scale < 1.0:
        source = cv2.resize(source, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    extension = ".png" if reconstructed else ".jpg"
    options = [] if reconstructed else [cv2.IMWRITE_JPEG_QUALITY, 86]
    ok, encoded = cv2.imencode(extension, source, options)
    if not ok:
        return ""
    mime = "image/png" if reconstructed else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(encoded.tobytes()).decode('ascii')}"


def render_batch_qr_comparison(item: dict, index: int) -> None:
    """Muestra el resultado anterior como lista desplegable con comparación directa."""
    comparison_key = hashlib.sha256(item["key"].encode("utf-8")).hexdigest()[:12]
    display_name = escape(str(item["name"]))
    original_url = _qr_preview_data_url(item["original"])
    rebuilt_url = _qr_preview_data_url(item["png"], reconstructed=True)
    original_id = f"qr-original-{index}-{comparison_key}"
    rebuilt_id = f"qr-rebuilt-{index}-{comparison_key}"

    with st.container(key=f"batch_qr_result_{index}_{comparison_key}"):
        with st.expander(
            f"✅ {index:02d}. {item['name']} · QR reconstruido y validado",
            expanded=False,
            key=f"batch_qr_expander_{index}_{comparison_key}",
        ):
            st.markdown(
                f'''<div class="batch-qr-result__body">
                    <div class="batch-qr-result__copy"><strong>Comparación del código QR</strong><span>Toca cualquiera de las imágenes para revisar sus detalles.</span></div>
                    <div class="batch-qr-result__comparison">
                        <label class="batch-qr-result__thumb" for="{original_id}"><img src="{original_url}" alt="QR físico de {display_name}"><span>QR físico</span></label>
                        <input class="batch-qr-result__toggle" id="{original_id}" type="checkbox"><label class="batch-qr-result__lightbox" for="{original_id}"><img src="{original_url}" alt="QR físico ampliado"></label>
                        <span class="batch-qr-result__arrow" aria-hidden="true">→</span>
                        <label class="batch-qr-result__thumb" for="{rebuilt_id}"><img src="{rebuilt_url}" alt="QR digitalizado de {display_name}"><span>Digitalizado</span></label>
                        <input class="batch-qr-result__toggle" id="{rebuilt_id}" type="checkbox"><label class="batch-qr-result__lightbox" for="{rebuilt_id}"><img src="{rebuilt_url}" alt="QR digitalizado ampliado"></label>
                    </div>
                </div>''',
                unsafe_allow_html=True,
            )


@st.dialog("Cómo usar el digitalizador")
def show_tutorial() -> None:
    st.markdown("""
    1. Selecciona una plantilla Teleticket, Ticketmaster o Joinnus, o carga un PDF compatible.
    2. Elige si generarás una entrada o varias entradas en un lote.
    3. Sube una o varias fotografías claras de los QR físicos, con los cuatro bordes visibles.
    4. Espera la validación y revisa los resultados.
    5. Actualiza los datos y la imagen del evento.
    6. En **Exportar**, revisa la vista previa y descarga el PDF o el ZIP.

    Si son entradas con asiento, elige "Varias entradas", marca "Son entradas con asiento" e indica la fila y el asiento de cada QR.

    El archivo original no se modifica.
    """)


@st.dialog(
    "Digitalización completada",
    width="small",
    icon=":material/task_alt:",
)
def show_generation_dialog(
    *,
    entry_names: list[str],
    download_data: bytes,
    download_filename: str,
    download_mime: str,
    mode: str,
    event_name: str,
    source_name: str,
    errors: list[str] | None = None,
) -> None:
    """Confirma una descarga iniciada y mantiene visible el apoyo opcional."""
    errors = errors or []
    entry_count = len(entry_names)
    plural = entry_count != 1
    noun = "entradas" if plural else "entrada"
    st.markdown(
        f"""
        <div class="completion-modal completion-modal--compact">
          <div class="completion-modal__eyebrow">Proceso finalizado</div>
          <div class="completion-modal__title">{entry_count} {noun} {"descargadas" if plural else "descargada"}</div>
          <p class="completion-modal__copy">La descarga comenzó automáticamente.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.get("last_generation_tracked") is False:
        st.warning(
            "La entrada se generó correctamente, pero el contador de uso no pudo confirmarse. "
            "Mantén esta ventana abierta y vuelve a pulsar Digitalizar para reintentarlo.",
            icon=":material/sync_problem:",
        )

    st.markdown(
        """
        <div class="support-card">
          <div class="support-card__label">Apoya esta herramienta</div>
          <strong>¿Te fue útil? Puedes dejarnos una propina</strong>
          <p>Tu apoyo es opcional y nos ayuda mucho a seguir manteniendo y mejorando el digitalizador.</p>
          <div class="support-card__account">
            <span>Yape o Plin</span><span>968 424 445</span><span>Keenscy Sanchez</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if errors:
        st.caption(f"{len(errors)} entrada(s) requieren revisión y no se incluyeron en la descarga.")


require_festholic_access()


with st.container(key="app_bar", horizontal=True, vertical_alignment="center"):
    with st.container(width="stretch"):
        st.markdown('<header class="masthead"><span class="wordmark">festholic</span>'
                    '<h1>Digitalizador de entradas</h1></header>', unsafe_allow_html=True)
    if st.button("Guía", icon=":material/help_outline:", key="open_guide"):
        show_tutorial()

load_tab, edit_tab, export_tab = st.tabs(["Cargar", "Editar", "Exportar"])


pdf_data: bytes | None = None
pdf_name = "plantilla-teleticket.pdf"
pdf_source = "Plantilla Teleticket"
qr_file = None
qr_files = []
qr_png = None
qr_ready = False
qr_original = None
qr_result = None
qr_error = None
qr_items = []
ready_items = []
edited_pdf: bytes | None = None
batch_entries: list[tuple[str, bytes]] = []
batch_generation_errors: list[str] = []
generation_error = None
seat_mode = False
seat_count = 0
batch_seat_labels: dict[str, str] = {}
teleticket_manual_numbers: dict[str, str] = {}
teleticket_manual_codes: dict[str, str] = {}
teleticket_single_number = ""
teleticket_single_code = ""

if "ticket_identity" not in st.session_state:
    st.session_state.ticket_identity = new_ticket_identity()
ticket_identity = st.session_state.ticket_identity
if any(name not in ticket_identity for name in ("purchase", "ticket", "transaction", "purchase_date")):
    ticket_identity.update(new_ticket_identity())

with load_tab:
    source_left, source_right = st.columns(2, gap="small")
    with source_left:
        with st.container(border=True, key="pdf_card"):
            section_intro("Plantilla de entrada", "Elige el formato del PDF que vas a preparar.")
            pdf_source = st.selectbox(
                "Plantilla base",
                ["Plantilla Teleticket", "Plantilla Ticketmaster", "Plantilla Joinnus", "Subir otro PDF"],
                key="pdf_source",
            )
            if pdf_source in DEFAULT_TEMPLATE_PATHS:
                template_path = DEFAULT_TEMPLATE_PATHS[pdf_source]
                if template_path.exists():
                    pdf_data = template_path.read_bytes()
                    pdf_name = template_path.name
                    with st.container(key="pdf_ready"):
                        thumb = base64.b64encode(render_pdf_page(pdf_data, 0, 0.45)).decode("ascii")
                        st.markdown(
                            f'<div class="template-ready-zone"><img class="template-thumb" src="data:image/png;base64,{thumb}" alt="Miniatura de la plantilla"><span>{pdf_source}<small>{template_path.name}</small></span></div>',
                            unsafe_allow_html=True,
                        )
                else:
                    st.error("No se encontró la plantilla incluida.")
            else:
                with st.container(key="pdf_upload"):
                    pdf_file = st.file_uploader("Arrastra tu PDF aquí o selecciónalo", type=["pdf"], key="pdf_file", help="Se conservarán el diseño y los códigos de control.", label_visibility="collapsed")
                if pdf_file is not None:
                    pdf_data = pdf_file.getvalue()
                    pdf_name = pdf_file.name
                    st.caption(f"{pdf_file.name} · {len(pdf_data)/(1024*1024):.2f} MB")

    template_kind = None
    if pdf_data is not None:
        try:
            template_kind = detect_ticket_template(pdf_data)
        except (ValueError, RuntimeError):
            pass

    with source_right:
        with st.container(border=True, key="qr_card"):
            section_intro("Códigos QR", "Sube una foto por entrada, con los cuatro bordes visibles.")
            generation_mode = st.segmented_control(
                "Tipo de generación",
                ["Una entrada", "Varias entradas"],
                default="Una entrada",
                key="generation_mode",
                width="stretch",
            )
            if generation_mode == "Varias entradas":
                seat_mode = st.toggle(
                    "Son entradas con asiento (fila y asiento distintos)",
                    key="batch_seat_mode",
                    help="Podrás indicar la fila y el asiento de cada QR. Si no la marcas, todas las entradas usan la misma fila y asiento.",
                )
            with st.container(key="qr_upload"):
                if generation_mode == "Una entrada":
                    qr_file = st.file_uploader("Arrastra una imagen aquí o selecciónala", type=["jpg", "jpeg", "png", "bmp"], key="qr_file", help="Formatos JPG, PNG, JPEG o BMP.", label_visibility="collapsed")
                    qr_files = [qr_file] if qr_file is not None else []
                elif seat_mode:
                    seat_count = int(st.number_input(
                        "Cantidad de entradas",
                        min_value=1,
                        max_value=MAX_SEAT_TICKETS,
                        value=2,
                        step=1,
                        key="seat_count",
                        help=f"Se crea una fila por entrada (máximo {MAX_SEAT_TICKETS}).",
                    ))
                    st.caption("Sube el QR de cada entrada y escribe su fila y asiento en la lista de abajo.")
                else:
                    qr_files = st.file_uploader(
                        "Arrastra varias imágenes aquí o selecciónalas",
                        type=["jpg", "jpeg", "png", "bmp"],
                        accept_multiple_files=True,
                        key="qr_files",
                        help="Puedes cargar hasta 20 fotografías JPG, PNG, JPEG o BMP.",
                        label_visibility="collapsed",
                    )
                    if len(qr_files) > 20:
                        st.warning("Se procesarán solamente las primeras 20 fotografías.", icon="⚠️")
                        qr_files = qr_files[:20]
            if qr_files:
                total_size = sum(len(item.getvalue()) for item in qr_files) / (1024 * 1024)
                label = qr_files[0].name if len(qr_files) == 1 else f"{len(qr_files)} fotografías seleccionadas"
                st.caption(f"{label} · {total_size:.2f} MB")

    if seat_mode:
        seen_qr_values: dict[str, str] = {}
        with st.container(border=True, key="seat_slots"):
            section_intro("Entradas con asiento", "Sube el QR de cada entrada e indica su fila y asiento.")
            summary_box = st.empty()
            for slot in range(1, seat_count + 1):
                with st.container(key=f"seat_slot_{slot}"):
                    badge_col, file_col, row_slot_col, seat_slot_col = st.columns([.5, 3, 1, 1], vertical_alignment="center")
                    badge_box = badge_col.empty()
                    with file_col:
                        uploaded_qr = st.file_uploader(
                            f"QR de la entrada {slot}",
                            type=["jpg", "jpeg", "png", "bmp"],
                            key=f"seat_qr_{slot}",
                            label_visibility="collapsed",
                        )
                    with row_slot_col:
                        slot_row = st.text_input(f"Fila {slot}", key=f"seat_row_{slot}", placeholder="Fila", max_chars=6, label_visibility="collapsed")
                    with seat_slot_col:
                        slot_seat = st.text_input(f"Asiento {slot}", key=f"seat_num_{slot}", placeholder="Asiento", max_chars=6, label_visibility="collapsed")
                    state, note = "empty", ""
                    if uploaded_qr is not None:
                        data = uploaded_qr.getvalue()
                        item = {
                            "name": f"Entrada {slot:02d}",
                            "key": qr_file_key(uploaded_qr.name, data),
                            "original": None, "result": None, "png": None, "error": None,
                            "row": slot_row, "seat": slot_seat, "printed_number": "",
                        }
                        try:
                            item["original"], item["result"] = digitalize_qr(data, QR_PIPELINE_VERSION)
                            if item["result"].success and item["result"].validated:
                                qr_value = item["result"].validation_text
                                if qr_value in seen_qr_values:
                                    item["error"] = f"QR duplicado; ya fue cargado en {seen_qr_values[qr_value]}."
                                else:
                                    seen_qr_values[qr_value] = item["name"]
                                    item["png"] = encode_png(item["result"].clean)
                                    if template_kind == "teleticket" and item["result"].points is not None:
                                        try:
                                            points = tuple(map(tuple, item["result"].points.reshape(-1, 2)))
                                            item["printed_number"] = detect_printed_number(data, points)
                                        except Exception:
                                            pass
                        except ValueError as error:
                            item["error"] = str(error)
                        qr_items.append(item)
                        if item["png"] is not None:
                            state = "ready" if slot_row.strip() and slot_seat.strip() else "pending"
                        else:
                            state = "error"
                            note = item["error"] or (item["result"].message if item["result"] is not None else "No se pudo validar el QR.")
                    badge_class = {"ready": " seat-badge--ok", "error": " seat-badge--bad"}.get(state, "")
                    badge_icon = {"ready": "✓", "error": "!"}.get(state, f"{slot:02d}")
                    badge_box.markdown(f'<div class="seat-badge{badge_class}">{badge_icon}</div>', unsafe_allow_html=True)
                    if note:
                        st.markdown(f'<div class="seat-note">{note}</div>', unsafe_allow_html=True)

            ready_items = [item for item in qr_items if item["png"] is not None]
            qr_ready = bool(ready_items)
            complete = sum(1 for item in ready_items if item["row"].strip() and item["seat"].strip())
            failed = len(qr_items) - len(ready_items)
            progress = round(100 * complete / seat_count) if seat_count else 0
            issues = f'<span class="seat-summary__bad">{failed} con error</span>' if failed else ""
            summary_box.markdown(
                f'<div class="seat-summary"><div class="seat-summary__top"><span><b class="seat-summary__ok">{complete}</b> de {seat_count} listas</span>{issues}</div>'
                f'<div class="seat-summary__bar"><span style="width:{progress}%"></span></div></div>',
                unsafe_allow_html=True,
            )

    elif qr_files:
        seen_qr_values: dict[str, str] = {}
        with st.spinner(f"Analizando y validando {len(qr_files)} código(s) QR…"):
            for uploaded_qr in qr_files:
                data = uploaded_qr.getvalue()
                item = {
                    "name": uploaded_qr.name,
                    "key": qr_file_key(uploaded_qr.name, data),
                    "original": None,
                    "result": None,
                    "png": None,
                    "error": None,
                    "printed_number": "",
                }
                try:
                    item["original"], item["result"] = digitalize_qr(data, QR_PIPELINE_VERSION)
                    if item["result"].success and item["result"].validated:
                        qr_value = item["result"].validation_text
                        if qr_value in seen_qr_values:
                            item["error"] = f"QR duplicado; ya fue cargado como {seen_qr_values[qr_value]}."
                        else:
                            seen_qr_values[qr_value] = uploaded_qr.name
                            item["png"] = encode_png(item["result"].clean)
                            if template_kind == "teleticket" and item["result"].points is not None:
                                try:
                                    points = tuple(map(tuple, item["result"].points.reshape(-1, 2)))
                                    item["printed_number"] = detect_printed_number(data, points)
                                except Exception:
                                    pass
                except ValueError as error:
                    item["error"] = str(error)
                qr_items.append(item)

        ready_items = [item for item in qr_items if item["png"] is not None]
        qr_ready = bool(ready_items)
        if generation_mode == "Una entrada" and ready_items:
            qr_original = ready_items[0]["original"]
            qr_result = ready_items[0]["result"]
            qr_png = ready_items[0]["png"]
        elif generation_mode == "Una entrada" and qr_items:
            qr_original = qr_items[0]["original"]
            qr_result = qr_items[0]["result"]
            qr_error = qr_items[0]["error"]

        with st.container(border=True, key="qr_result_card"):
            section_intro("Resultado del QR", "Comparación entre la fotografía y la matriz reconstruida.")
            if generation_mode == "Varias entradas":
                failed_count = len(qr_items) - len(ready_items)
                st.markdown(
                    f'<div class="batch-summary"><div class="batch-summary__item"><strong>{len(qr_items)}</strong><span>QR cargados</span></div><div class="batch-summary__item batch-summary__item--ok"><strong>{len(ready_items)}</strong><span>Listos para generar</span></div><div class="batch-summary__item batch-summary__item--error"><strong>{failed_count}</strong><span>Requieren revisión</span></div></div>',
                    unsafe_allow_html=True,
                )
                for index, item in enumerate(qr_items, start=1):
                    if item["png"] is not None:
                        render_batch_qr_comparison(item, index)
                    else:
                        message = item["error"] or (item["result"].message if item["result"] is not None else "No se pudo validar el QR.")
                        st.error(f"{index:02d}. {item['name']} · {message}", icon="🚨")
                if failed_count:
                    st.caption("Los archivos que requieren revisión no se incluirán en el ZIP.")
            elif qr_error:
                st.error(qr_error, icon="🚨")
            elif qr_original is not None and qr_result is not None:
                original_column, arrow_column, result_column, status_column = st.columns([1.15, .25, 1.15, 1.6], vertical_alignment="center")
                with original_column:
                    st.caption("Imagen original")
                    st.image(cv2.cvtColor(qr_original, cv2.COLOR_BGR2RGB), width="stretch")
                with arrow_column:
                    st.markdown("<div style='text-align:center;color:#777f91;font-size:22px'>→</div>", unsafe_allow_html=True)
                with result_column:
                    st.caption("QR digitalizado")
                    if qr_result.success:
                        st.image(qr_result.clean, clamp=True, width="stretch")
                with status_column:
                    if qr_ready:
                        st.markdown(
                            """
                            <div class="qr-process">
                              <div class="qr-process__head">
                                <span class="qr-process__icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 6 9 17l-5-5"/></svg></span>
                                <span><strong>Digitalización completada</strong><small>El código fue reconstruido y validado correctamente.</small></span>
                                <span class="qr-process__count">4/4</span>
                              </div>
                              <div class="qr-process__bar"><span></span></div>
                              <details class="qr-process__more"><summary>Ver pasos de validación</summary><div class="qr-process__steps">
                                <div class="qr-process__step"><span>✓</span><div><b>QR detectado</b><small>Patrón y límites localizados</small></div></div>
                                <div class="qr-process__step"><span>✓</span><div><b>Matriz reconstruida</b><small>Módulos convertidos a formato digital</small></div></div>
                                <div class="qr-process__step"><span>✓</span><div><b>Lectura validada</b><small>Contenido decodificado correctamente</small></div></div>
                                <div class="qr-process__step"><span>✓</span><div><b>Coincidencia confirmada</b><small>Original y resultado contienen el mismo código</small></div></div>
                              </div></details>
                              <div class="qr-process__approved"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/></svg> RESULTADO APROBADO PARA EL PDF</div>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                    elif qr_result.success:
                        st.warning(qr_result.message, icon="⚠️")
                    else:
                        st.error(f"No se pudo validar.\n\n{qr_result.message}", icon="🚨")

with edit_tab:
    detected = None
    pdf_info = None
    if pdf_data is not None:
        try:
            pdf_info = inspect_pdf(pdf_data)
            template_kind = detect_ticket_template(pdf_data)
            detected = inspect_ticket_fields(pdf_data)
            if pdf_source == "Plantilla Teleticket" and detected["category"].isdigit():
                detected["category"] = "PRE-VENTA IBK"
            elif pdf_source == "Plantilla Joinnus":
                detected.update(JOINNUS_SOUND_MUSIC_DEFAULTS)
                detected["purchase_date"] = ticket_identity["purchase_date"]
                detected["purchase_number"] = ticket_identity["purchase"]
                detected["transaction"] = ticket_identity["transaction"]
        except (ValueError, RuntimeError) as error:
            st.error(str(error), icon="🚨")

    if pdf_data is None:
        st.info("Elige una plantilla o sube tu PDF en Cargar para editar sus datos.")
    if detected is not None:
        with st.container(border=True, key="event_editor"):
            section_intro("Información del evento", f"Documento compatible · {pdf_info['pages']} página(s)")
            event_col, producer_col, ruc_col = st.columns([1.4, 1, .75])
            with event_col: event = st.text_input("Nombre del evento", detected["event"])
            with producer_col: producer = st.text_input("Productor", detected["producer"])
            with ruc_col: ruc = st.text_input("RUC", detected["ruc"], max_chars=11)
            producer_address = ""
            attendee_name = ""
            attendee_dni = ""
            transaction = ""
            purchase_date = ""
            purchase_number = ""
            if template_kind == "ticketmaster":
                producer_address = st.text_input(
                    "Dirección del productor",
                    detected.get("producer_address", ""),
                )
            elif template_kind == "joinnus":
                attendee_col, dni_col = st.columns([1.5, .7])
                with attendee_col:
                    attendee_name = st.text_input("Nombre del asistente", detected.get("attendee_name", ""))
                with dni_col:
                    attendee_dni = st.text_input("DNI", detected.get("attendee_dni", ""), max_chars=12)
            section_intro("Fecha y ubicación", "Información visible en la cabecera de la entrada.")
            day_col, date_col, time_col, location_col = st.columns([.7, .9, .8, 1.45])
            with day_col: day = st.text_input("Día", detected["day"])
            with date_col: date = st.text_input("Fecha", detected["date"])
            with time_col: time = st.text_input("Hora", detected["time"])
            with location_col: location = st.text_input("Lugar", detected["location"])
            address = ""
            if template_kind in {"ticketmaster", "joinnus"}:
                address = st.text_input("Dirección del recinto", detected.get("address", ""))
            section_intro("Información de la entrada", "Sector, ubicación asignada y precio.")
            admission_type = ""
            door = ""
            service_charge = ""
            total_price = ""
            if template_kind == "ticketmaster":
                admission_col, sector_col, category_col, door_col = st.columns(4)
                with admission_col: admission_type = st.text_input("Tipo de entrada", detected.get("admission_type", ""))
                with sector_col: ticket_type = st.text_input("Sección", detected["ticket_type"])
                with category_col: category = st.text_input("Tarifa", detected["category"])
                with door_col: door = st.text_input("Puerta", detected.get("door", ""))
            else:
                sector_col, category_col = st.columns(2)
                with sector_col: ticket_type = st.text_input("Sector", detected["ticket_type"])
                with category_col: category = st.text_input("Categoría", detected["category"])
            row_col, seat_col, price_col = st.columns(3)
            with row_col: row = st.text_input("Fila", detected["row"], disabled=seat_mode, help="En modo asientos, la fila se indica en cada QR." if seat_mode else None)
            with seat_col: seat = st.text_input("Asiento", detected["seat"], disabled=seat_mode, help="En modo asientos, el asiento se indica en cada QR." if seat_mode else None)
            with price_col: price = st.text_input("Precio", detected["price"])
            if template_kind == "teleticket":
                st.caption("Número impreso arriba del QR · ingreso manual")
                if generation_mode == "Una entrada":
                    teleticket_single_number = st.text_input(
                        "Número superior del QR",
                        value="",
                        max_chars=5,
                        key=f"teleticket_top_number_{pdf_name}",
                        placeholder="Escribe hasta 5 dígitos",
                        help="Este número no se genera automáticamente. Déjalo vacío si no deseas imprimirlo.",
                    )
                elif ready_items:
                    st.caption("Asigna el número superior manualmente a cada entrada del lote.")
                    for item in ready_items:
                        item_key = hashlib.sha256(item["key"].encode()).hexdigest()[:16]
                        teleticket_manual_numbers[item["key"]] = st.text_input(
                            f"Número superior · {item['name']}",
                            value="",
                            max_chars=5,
                            key=f"teleticket_top_number_{item_key}",
                            placeholder="Escribe hasta 5 dígitos",
                            help="Se deja vacío si no deseas imprimir un número en esta entrada.",
                        )
                else:
                    st.caption("Carga y valida los QR para asignar un número manual a cada entrada.")
                st.caption("Número impreso debajo del QR · se intenta leer de la foto y puedes editarlo")
                if generation_mode == "Una entrada":
                    single_item = ready_items[0] if ready_items else None
                    single_item_key = (
                        hashlib.sha256(single_item["key"].encode()).hexdigest()[:16]
                        if single_item is not None
                        else "sin-qr"
                    )
                    suggested_code = (
                        single_item.get("printed_number", "")
                        if single_item is not None
                        else ""
                    )
                    if suggested_code:
                        st.caption("Número detectado en la foto; revísalo antes de descargar.")
                    elif single_item is not None:
                        st.caption("No se detectó un número en la foto; se asignó uno predeterminado editable.")
                    bottom_code_key = (
                        f"teleticket_bottom_code_{single_item_key}"
                        if suggested_code
                        else f"teleticket_bottom_code_{single_item_key}_{ticket_identity['code']}"
                    )
                    teleticket_single_code = st.text_input(
                        "Número inferior del QR",
                        value=suggested_code or ticket_identity["code"],
                        max_chars=20,
                        key=bottom_code_key,
                        help="Se propone el número leído en la foto; si no se detecta, se usa uno predeterminado. Puedes corregirlo.",
                    )
                elif ready_items:
                    for item in ready_items:
                        item_key = hashlib.sha256(item["key"].encode()).hexdigest()[:16]
                        identity = batch_ticket_identity(item["key"])
                        suggested_code = item.get("printed_number", "")
                        bottom_code_key = (
                            f"teleticket_bottom_code_{item_key}"
                            if suggested_code
                            else f"teleticket_bottom_code_{item_key}_{identity['code']}"
                        )
                        teleticket_manual_codes[item["key"]] = st.text_input(
                            f"Número inferior · {item['name']}",
                            value=suggested_code or identity["code"],
                            max_chars=20,
                            key=bottom_code_key,
                            help="Se propone el número leído en la foto; si no se detecta, se usa uno predeterminado. Puedes corregirlo.",
                        )
            if template_kind == "ticketmaster":
                service_col, total_col = st.columns(2)
                with service_col: service_charge = st.text_input("Cargo por servicio", detected.get("service_charge", ""))
                with total_col: total_price = st.text_input("Precio total", detected.get("total_price", ""))
            elif template_kind == "joinnus":
                purchase_col, transaction_col, purchase_date_col = st.columns([.75, 1.25, 1.15])
                with purchase_col:
                    purchase_number = st.text_input(
                        "Nro. de compra",
                        detected.get("purchase_number", ""),
                        key=f"joinnus_purchase_{ticket_identity['purchase']}",
                    )
                with transaction_col:
                    transaction = st.text_input(
                        "Transacción",
                        detected.get("transaction", ""),
                        key=f"joinnus_transaction_{ticket_identity['transaction']}",
                        disabled=True,
                        help="Se genera una transacción diferente para cada entrada digitalizada.",
                    )
                with purchase_date_col:
                    purchase_date = st.text_input(
                        "Fecha de compra",
                        detected.get("purchase_date", ""),
                        key=f"joinnus_purchase_date_{ticket_identity['purchase_date']}",
                        disabled=True,
                        help="Se asigna automáticamente la fecha y hora de emisión.",
                    )
            section_intro("Imagen del evento", "Reemplaza la fotografía o el logo de la plantilla.")
            image_preview_col, image_control_col = st.columns([1, 2.2], vertical_alignment="center")
            with image_control_col:
                with st.container(key="event_image_upload"):
                    event_image = st.file_uploader("Cambiar imagen", type=["png", "jpg", "jpeg", "webp"], key="event_image", help="Los PNG transparentes son ideales para logos.")
                    if template_kind == "ticketmaster":
                        image_mode_label = "Logo completo"
                        st.caption("La franja superior se rellena automáticamente y la portada principal se muestra completa.")
                    elif template_kind == "joinnus":
                        image_mode_label = "Rellenar espacio"
                        st.caption("La portada se adapta automáticamente a la miniatura del evento.")
                    else:
                        image_mode_label = st.segmented_control(
                            "Modo de imagen",
                            ["Logo completo", "Rellenar espacio"],
                            default="Logo completo",
                            width="stretch",
                        )
            with image_preview_col:
                if event_image is not None: st.image(event_image, caption="Imagen seleccionada", width="stretch")
                elif template_kind == "joinnus" and DEFAULT_JOINNUS_EVENT_IMAGE_PATH.exists():
                    st.image(
                        str(DEFAULT_JOINNUS_EVENT_IMAGE_PATH),
                        caption="Portada predeterminada de Sound Music Festival",
                        width="stretch",
                    )
                else: st.caption("Sin imagen nueva")

        common_fields = {
            "event": event, "day": day, "date": date, "time": time,
            "location": location, "ticket_type": ticket_type, "row": row,
            "seat": seat, "category": category, "producer": producer,
            "ruc": ruc, "price": price, "address": address,
            "admission_type": admission_type, "door": door,
            "service_charge": service_charge, "total_price": total_price,
            "producer_address": producer_address,
            "attendee_name": attendee_name, "attendee_dni": attendee_dni,
            "transaction": transaction, "purchase_date": purchase_date,
            "purchase_number": purchase_number,
        }
        if event_image is not None:
            event_image_data = event_image.getvalue()
        elif template_kind == "joinnus" and DEFAULT_JOINNUS_EVENT_IMAGE_PATH.exists():
            event_image_data = DEFAULT_JOINNUS_EVENT_IMAGE_PATH.read_bytes()
        else:
            event_image_data = None
        image_mode = "cover" if image_mode_label == "Rellenar espacio" else "contain"
        preview_fields = {
            **common_fields,
            "qr_number": (
                teleticket_single_number
                if template_kind == "teleticket"
                else ticket_identity["number"]
            ),
            "qr_code": (
                teleticket_single_code
                if template_kind == "teleticket"
                else ticket_identity["code"]
            ),
            "transaction": (
                ticket_identity["transaction"]
                if template_kind == "joinnus"
                else transaction
            ),
            "purchase_date": (
                ticket_identity["purchase_date"]
                if template_kind == "joinnus"
                else purchase_date
            ),
            "purchase_number": (
                purchase_number
                if template_kind == "joinnus" and purchase_number.strip()
                else ticket_identity["purchase"]
            ),
            "ticket_number": ticket_identity["ticket"],
        }

        if generation_mode == "Una entrada" or not ready_items:
            try:
                with st.spinner("Actualizando la vista previa…"):
                    edited_pdf = build_ticket_pdf(
                        pdf_data,
                        preview_fields,
                        event_image_data,
                        image_mode,
                        qr_png if qr_ready else None,
                    )
            except (ValueError, RuntimeError) as error:
                generation_error = str(error)
        else:
            with st.spinner(f"Generando {len(ready_items)} entrada(s) para el ZIP…"):
                used_seats: dict[tuple[str, str], str] = {}
                for item in ready_items:
                    identity = batch_ticket_identity(item["key"])
                    fields = {
                        **common_fields,
                        "qr_number": (
                            teleticket_manual_numbers.get(item["key"], "")
                            if template_kind == "teleticket"
                            else identity["number"]
                        ),
                        "qr_code": (
                            teleticket_manual_codes.get(item["key"], identity["code"])
                            if template_kind == "teleticket"
                            else identity["code"]
                        ),
                        "transaction": (
                            identity["transaction"]
                            if template_kind == "joinnus"
                            else transaction
                        ),
                        "purchase_date": (
                            identity["purchase_date"]
                            if template_kind == "joinnus"
                            else purchase_date
                        ),
                        "purchase_number": identity["purchase"],
                        "ticket_number": identity["ticket"],
                    }
                    if seat_mode:
                        item_row = item.get("row", "").strip()
                        item_seat = item.get("seat", "").strip()
                        if not item_row or not item_seat:
                            batch_generation_errors.append(f"{item['name']}: falta indicar la fila y el asiento.")
                            continue
                        if (item_row, item_seat) in used_seats:
                            batch_generation_errors.append(
                                f"{item['name']}: la fila {item_row} y el asiento {item_seat} ya se usaron en {used_seats[(item_row, item_seat)]}."
                            )
                            continue
                        used_seats[(item_row, item_seat)] = item["name"]
                        fields["row"] = item_row
                        fields["seat"] = item_seat
                        batch_seat_labels[item["key"]] = f"-Asiento-{safe_filename_stem(item_seat, 'x')}-Fila-{safe_filename_stem(item_row, 'x')}"
                    try:
                        generated_pdf = build_ticket_pdf(pdf_data, fields, event_image_data, image_mode, item["png"])
                        batch_entries.append((item["key"], generated_pdf))
                    except (ValueError, RuntimeError) as error:
                        batch_generation_errors.append(f"{item['name']}: {error}")
            if batch_entries:
                edited_pdf = batch_entries[0][1]

with export_tab:
    paper_column, download_column = st.columns([3, 2], gap="medium")
    with paper_column, st.container(border=True, key="preview_card"):
        section_intro("Vista previa de la entrada", "Así se verá el documento con la información actualizada.")
        render_pdf_preview(edited_pdf or pdf_data)
    with download_column, st.container(border=True, key="export_controls"):
        section_intro("Descarga", "PDF individual" if generation_mode == "Una entrada" else "Lote de entradas en ZIP")
        if generation_error:
            st.error(generation_error, icon="🚨")
        elif generation_mode == "Varias entradas" and batch_entries:
            name_column, sequence_column = st.columns([1.7, 1])
            with name_column:
                base_name = st.text_input(
                    "Nombre base de los PDF",
                    value="E-ticket",
                    key=f"batch_download_name_{pdf_name}",
                    help="Este nombre se combinará con la numeración correlativa de cada entrada.",
                )
            with sequence_column:
                last_used_number = int(
                    st.number_input(
                        "Último número utilizado",
                        min_value=0,
                        value=0,
                        step=1,
                        key=f"batch_last_used_number_{pdf_name}",
                        help="Si tu última entrada fue la 10, escribe 10 y este lote comenzará en la 11.",
                    )
                )
            safe_base = safe_filename_stem(base_name)
            first_number = last_used_number + 1
            final_number = last_used_number + len(batch_entries)
            numbered_entries = [
                (f"{safe_base}-{index:03d}{batch_seat_labels.get(entry_key, '')}.pdf", pdf_bytes)
                for index, (entry_key, pdf_bytes) in enumerate(batch_entries, start=first_number)
            ]
            zip_data = build_ticket_zip(numbered_entries)
            st.info(
                f"Este lote se descargará del **{safe_base}-{first_number:03d}.pdf** al "
                f"**{safe_base}-{final_number:03d}.pdf**. Para continuar después, usa "
                f"**{final_number}** como último número utilizado.",
                icon="🔢",
            )
            st.caption(f"El ZIP contiene {len(numbered_entries)} PDF independientes. La vista previa corresponde a la primera entrada.")
            if batch_generation_errors:
                st.warning(
                    f"{len(batch_generation_errors)} entrada(s) no se incluyeron en el ZIP:\n\n"
                    + "\n".join(f"- {message}" for message in batch_generation_errors),
                    icon="⚠️",
                )
            completion_key = f"batch:{safe_base}:{first_number}:{final_number}:{len(numbered_entries)}"
            st.download_button(
                f"Digitalizar y descargar {len(numbered_entries)} entradas",
                data=zip_data,
                file_name=f"{safe_base}.zip",
                mime="application/zip",
                type="primary",
                icon=":material/download:",
                width="stretch",
                on_click=complete_download,
                args=(len(numbered_entries), "batch", completion_key),
                key=f"download_batch_{safe_base}_{first_number}_{final_number}",
            )
            if st.session_state.pop("completion_modal_key", "") == completion_key:
                show_generation_dialog(
                    entry_names=[filename for filename, _ in numbered_entries],
                    download_data=zip_data,
                    download_filename=f"{safe_base}.zip",
                    download_mime="application/zip",
                    mode="batch",
                    event_name=event,
                    source_name=pdf_source,
                    errors=batch_generation_errors,
                )
            st.caption("Cada PDF conserva el QR reconstruido correspondiente y utiliza identificadores únicos.")
        elif edited_pdf is not None and qr_ready:
            download_name = st.text_input(
                "Nombre del PDF",
                value=default_ticket_name(row, seat),
                key=f"download_name_{pdf_name}",
                help="Puedes escribir el nombre con o sin la extensión .pdf.",
            )
            if template_kind == "teleticket":
                upper_identifier = teleticket_single_number or "sin número"
                st.caption(
                    f"Identificadores de esta descarga: N° {upper_identifier} · {teleticket_single_code}"
                )
            else:
                st.caption(f"Identificadores de esta descarga: N° {ticket_identity['number']} · {ticket_identity['code']}")
            single_filename = safe_pdf_filename(download_name)
            completion_key = f"single:{single_filename}"
            st.download_button(
                "Digitalizar y descargar entrada",
                data=edited_pdf,
                file_name=single_filename,
                mime="application/pdf",
                type="primary",
                icon=":material/download:",
                width="stretch",
                on_click=complete_download,
                args=(1, "single", completion_key),
                key=f"download_single_{single_filename}",
            )
            if st.session_state.pop("completion_modal_key", "") == completion_key:
                show_generation_dialog(
                    entry_names=[single_filename],
                    download_data=edited_pdf,
                    download_filename=single_filename,
                    download_mime="application/pdf",
                    mode="single",
                    event_name=event,
                    source_name=pdf_source,
                )
            st.caption("Se generará un nuevo PDF sin modificar el archivo original.")
        else:
            disabled_label = "Descargar entradas en ZIP" if generation_mode == "Varias entradas" else "Descargar entrada digitalizada"
            if batch_generation_errors:
                st.warning(
                    "No se generó ninguna entrada:\n\n" + "\n".join(f"- {message}" for message in batch_generation_errors),
                    icon="⚠️",
                )
            st.button(disabled_label, disabled=True, icon=":material/download:", width="stretch")
            st.caption("Selecciona el PDF y valida al menos un QR para habilitar la descarga.")
