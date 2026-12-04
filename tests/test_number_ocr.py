import cv2
import numpy as np
from rapidocr import RapidOCR

from src.number_ocr import read_number_below_qr
from src.pipeline import process_image


def test_number_below_qr_is_recognized_from_source_photo():
    qr = cv2.QRCodeEncoder_create().encode("teleticket-number-ocr")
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

    result = process_image(image)
    assert result.success and result.validated

    detected = read_number_below_qr(image, result.points, RapidOCR())
    assert detected == "2667991105****91"


def test_number_ocr_returns_empty_when_photo_has_only_qr():
    qr = cv2.QRCodeEncoder_create().encode("teleticket-qr-only")
    qr = cv2.resize(qr, (480, 480), interpolation=cv2.INTER_NEAREST)
    image = np.full((620, 600, 3), 255, dtype=np.uint8)
    image[20:500, 60:540] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)

    result = process_image(image)
    assert result.success and result.validated

    detected = read_number_below_qr(image, result.points, RapidOCR())
    assert detected == ""
