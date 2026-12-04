import hashlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
from streamlit.testing.v1 import AppTest


def authorized_app(app_path: Path) -> AppTest:
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"allowed":true,"user":{"email":"test@festholic.com"}}'
    response.__exit__.return_value = False
    with patch("urllib.request.urlopen", return_value=response):
        app = AppTest.from_file(str(app_path), default_timeout=30)
        app.query_params["festholic_token"] = "signed-test-token"
        return app.run()


def test_direct_access_shows_neutral_landing_without_editor():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path), default_timeout=30).run()

    assert not app.segmented_control
    landing = "\n".join(str(element.value) for element in app.markdown)
    assert "Digitalizador de entradas" in landing
    assert "Abrir en Festholic" in landing
    assert "ACCESO PRIVADO" not in landing
    assert not app.file_uploader
    assert not app.exception


def test_rejected_session_shows_verification_message_without_editor():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"allowed":false,"error":"Sesion vencida."}'
    with patch("urllib.request.urlopen", return_value=response):
        app = AppTest.from_file(str(app_path), default_timeout=30)
        app.query_params["festholic_token"] = "expired-test-token"
        app.run()

    assert any("Sesion vencida." in str(item.value) for item in app.markdown)
    assert not app.file_uploader
    assert not app.exception


def test_batch_mode_without_uploaded_qrs_keeps_preview_available():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = authorized_app(app_path)

    app.segmented_control(key="generation_mode").set_value("Varias entradas").run()

    assert app.segmented_control(key="generation_mode").value == "Varias entradas"
    assert not app.exception


def test_teleticket_upper_qr_number_starts_empty_for_manual_entry():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = authorized_app(app_path)

    number_input = app.text_input(key="teleticket_top_number_plantilla-teleticket.pdf")
    assert number_input.value == ""
    assert not app.exception


def test_teleticket_lower_qr_number_is_editable():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = authorized_app(app_path)

    code_input = next(
        element for element in app.text_input if element.label == "Número inferior del QR"
    )
    assert len(code_input.value) == 16
    code_key = code_input.key
    code_input.set_value("2667991105****91").run(timeout=30)

    assert app.text_input(key=code_key).value == "2667991105****91"
    assert not app.exception


def test_teleticket_photo_prefills_number_below_qr_with_ocr():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    qr = cv2.QRCodeEncoder_create().encode("teleticket-photo-number")
    qr = cv2.resize(qr, (480, 480), interpolation=cv2.INTER_NEAREST)
    image = np.full((620, 600, 3), 255, dtype=np.uint8)
    image[20:500, 60:540] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
    cv2.putText(
        image,
        "2667991105****91",
        (100, 555),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.2,
        (20, 20, 20),
        2,
        cv2.LINE_AA,
    )
    encoded, png = cv2.imencode(".png", image)
    assert encoded
    png_bytes = png.tobytes()
    upload_key = f"qr-with-number.png:{hashlib.sha256(png_bytes).hexdigest()[:20]}"
    widget_key = hashlib.sha256(upload_key.encode()).hexdigest()[:16]

    app = authorized_app(app_path)
    app.file_uploader(key="qr_file").set_value(
        ("qr-with-number.png", png_bytes, "image/png")
    ).run(timeout=60)

    assert app.text_input(key=f"teleticket_bottom_code_{widget_key}").value == "2667991105****91"
    assert not app.exception


def test_valid_batch_qr_renders_original_and_rebuilt_comparison():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    qr = cv2.QRCodeEncoder_create().encode("festholic-batch-comparison")
    qr = cv2.resize(qr, None, fx=10, fy=10, interpolation=cv2.INTER_NEAREST)
    encoded, png = cv2.imencode(".png", qr)
    assert encoded

    app = authorized_app(app_path)
    app.segmented_control(key="generation_mode").set_value("Varias entradas").run()
    app.file_uploader(key="qr_files").set_value(
        [("entrada-01.png", png.tobytes(), "image/png")]
    ).run(timeout=30)

    comparisons = [element.value for element in app.markdown if 'class="batch-qr-result__body"' in str(element.value)]
    assert comparisons
    assert "QR físico" in comparisons[0]
    assert "Digitalizado" in comparisons[0]
    assert not app.exception


def test_batch_download_continues_after_last_used_number():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    qr = cv2.QRCodeEncoder_create().encode("festholic-sequential-numbering")
    qr = cv2.resize(qr, None, fx=10, fy=10, interpolation=cv2.INTER_NEAREST)
    encoded, png = cv2.imencode(".png", qr)
    assert encoded

    app = authorized_app(app_path)
    app.segmented_control(key="generation_mode").set_value("Varias entradas").run()
    app.file_uploader(key="qr_files").set_value(
        [("entrada-01.png", png.tobytes(), "image/png")]
    ).run(timeout=30)

    app.number_input[0].set_value(10).run(timeout=30)

    messages = [str(element.value) for element in app.info]
    assert any("E-ticket-011.pdf" in message for message in messages)
    assert any("**11** como último número utilizado" in message for message in messages)
    assert not app.exception
