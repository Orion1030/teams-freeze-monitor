from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np
from PySide6.QtGui import QImage


LOG = logging.getLogger(__name__)


class OCRError(RuntimeError):
    pass


@dataclass
class OCRResult:
    text: str
    duration_ms: float


class RapidOCREngine:
    def __init__(self) -> None:
        try:
            from rapidocr import RapidOCR
        except Exception as exc:
            raise OCRError(
                "RapidOCR is not installed. Install dependencies with: pip install -r requirements.txt"
            ) from exc

        try:
            self._engine = RapidOCR()
        except Exception as exc:
            raise OCRError(f"Failed to initialize RapidOCR: {exc}") from exc

    def extract_text(self, image: QImage) -> OCRResult:
        start = time.perf_counter()
        try:
            array = qimage_to_rgb_array(image)
            output = self._engine(array)
            text = "\n".join(extract_text_lines(output))
        except Exception as exc:
            raise OCRError(f"OCR failed: {exc}") from exc

        return OCRResult(text=text, duration_ms=(time.perf_counter() - start) * 1000)


def qimage_to_rgb_array(image: QImage) -> np.ndarray:
    converted = image.convertToFormat(QImage.Format.Format_RGB888)
    width = converted.width()
    height = converted.height()
    bytes_per_line = converted.bytesPerLine()
    data = memoryview(converted.bits()).tobytes()
    array = np.frombuffer(data, dtype=np.uint8).reshape((height, bytes_per_line))
    packed = array[:, : width * 3].reshape((height, width, 3))
    return np.ascontiguousarray(packed)


def extract_text_lines(output: object) -> list[str]:
    if output is None:
        return []

    if hasattr(output, "txts"):
        return [str(text) for text in getattr(output, "txts") if text]

    if isinstance(output, tuple) and output:
        return extract_text_lines(output[0])

    if isinstance(output, dict):
        for key in ("txts", "texts", "text"):
            value = output.get(key)
            if isinstance(value, list):
                return [str(item) for item in value if item]
            if isinstance(value, str):
                return [value]

    if isinstance(output, list):
        lines: list[str] = []
        for item in output:
            if isinstance(item, str):
                lines.append(item)
            elif isinstance(item, dict):
                value = item.get("text") or item.get("transcription")
                if value:
                    lines.append(str(value))
            elif isinstance(item, (list, tuple)):
                for value in item:
                    if isinstance(value, str):
                        lines.append(value)
                        break
        return lines

    LOG.debug("Unrecognized OCR output type: %s", type(output))
    return []

