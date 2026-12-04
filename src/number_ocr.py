from __future__ import annotations

import re

import cv2
import numpy as np


def crop_number_below_qr(image: np.ndarray, points: np.ndarray | None) -> np.ndarray | None:
    """Return a narrow crop immediately below the detected QR code."""
    if image is None or image.size == 0 or points is None:
        return None

    corners = np.asarray(points, dtype=np.float32).reshape(-1, 2)
    if corners.shape[0] < 4:
        return None

    image_height, image_width = image.shape[:2]
    qr_left, qr_top = corners.min(axis=0)
    qr_right, qr_bottom = corners.max(axis=0)
    qr_width = qr_right - qr_left
    qr_height = qr_bottom - qr_top
    if qr_width < 8 or qr_height < 8:
        return None

    left = max(0, int(qr_left - qr_width * 0.14))
    right = min(image_width, int(qr_right + qr_width * 0.14))
    top = min(image_height, int(qr_bottom + max(1, qr_height * 0.015)))
    bottom = min(image_height, int(qr_bottom + max(40, qr_height * 0.38)))
    if right <= left or bottom <= top:
        return None

    crop = image[top:bottom, left:right]
    if crop.size == 0:
        return None

    # Small print under a QR is often only a few pixels tall in phone photos.
    scale = max(1, min(4, int(np.ceil(96 / crop.shape[0]))))
    if scale > 1:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return crop


def number_from_ocr_result(result) -> str:
    """Choose a likely printed numeric identifier from OCR text lines."""
    if result is None:
        return ""

    texts = list(getattr(result, "txts", ()) or ())
    scores = list(getattr(result, "scores", ()) or ())
    boxes = getattr(result, "boxes", None)
    rows: list[tuple[float, float, float, str]] = []

    for index, text in enumerate(texts):
        score = float(scores[index]) if index < len(scores) else 1.0
        if score < 0.25:
            continue
        cleaned = re.sub(r"[^0-9*]", "", str(text))
        if not cleaned:
            continue
        if boxes is not None and index < len(boxes):
            box = np.asarray(boxes[index], dtype=np.float32).reshape(-1, 2)
            center_y = float(box[:, 1].mean())
            left = float(box[:, 0].min())
            height = float(box[:, 1].max() - box[:, 1].min())
        else:
            center_y, left, height = 0.0, float(index), 1.0
        rows.append((center_y, left, height, cleaned))

    if not rows:
        return ""

    # OCR can split a masked number into adjacent digit and asterisk boxes.
    groups: list[list[tuple[float, float, float, str]]] = []
    for row in sorted(rows, key=lambda item: (item[0], item[1])):
        for group in groups:
            median_y = float(np.median([part[0] for part in group]))
            median_height = float(np.median([part[2] for part in group]))
            if abs(row[0] - median_y) <= max(8.0, median_height * 0.7):
                group.append(row)
                break
        else:
            groups.append([row])

    candidates = [
        "".join(part[3] for part in sorted(group, key=lambda item: item[1]))
        for group in groups
    ]
    candidates = [candidate for candidate in candidates if 8 <= len(candidate) <= 20]
    if not candidates:
        return ""

    return min(candidates, key=lambda candidate: (abs(len(candidate) - 16), -len(candidate)))


def read_number_below_qr(image: np.ndarray, points: np.ndarray | None, engine) -> str:
    crop = crop_number_below_qr(image, points)
    if crop is None:
        return ""
    return number_from_ocr_result(engine(crop))
