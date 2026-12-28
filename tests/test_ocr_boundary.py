"""Regression for the local OCR boundary. No Tesseract or real records needed."""
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import Image

from app.services.ocr import read_image


def image_file(fmt="PNG", *, size=(32, 24)):
    stream = BytesIO()
    Image.new("RGB", size, (255, 255, 255)).save(stream, format=fmt)
    stream.seek(0)
    return stream


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_ocr_accepts_only_supported_raster_formats(monkeypatch, fmt):
    calls = []
    def run(args, *, input, capture_output, timeout, check):
        calls.append((args, input))
        assert args[0] == "tesseract" and timeout == 18 and check
        with Image.open(BytesIO(input)) as normalized:
            assert normalized.format == "PNG"
            assert normalized.mode == "RGB"
        columns = bytes([9]).join([b"level", b"text", b"conf", b"left", b"top", b"width", b"height"]) + bytes([10])
        return SimpleNamespace(stdout=b"synthetic OCR" if "tsv" not in args else columns)
    monkeypatch.setattr("app.services.ocr.subprocess.run", run)
    result = read_image(image_file(fmt))
    assert result == {"text": "synthetic OCR", "approvals": []}
    assert len(calls) == 2


@pytest.mark.parametrize("fmt", ["TIFF", "BMP", "GIF"])
def test_ocr_rejects_other_image_formats_without_decoding_or_ocr(monkeypatch, fmt):
    monkeypatch.setattr("app.services.ocr.subprocess.run", lambda *a, **kw: pytest.fail("OCR must not run"))
    with pytest.raises(HTTPException) as error:
        read_image(image_file(fmt))
    assert error.value.status_code == 422


def test_ocr_rejects_excessive_dimensions_before_conversion(monkeypatch):
    monkeypatch.setattr("app.services.ocr.subprocess.run", lambda *a, **kw: pytest.fail("OCR must not run"))
    with pytest.raises(HTTPException) as error:
        read_image(image_file(size=(3000, 2001)))
    assert error.value.status_code == 413


def test_ocr_unavailable_does_not_expose_traceback(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("synthetic tesseract missing")
    monkeypatch.setattr("app.services.ocr.subprocess.run", missing)
    with pytest.raises(HTTPException) as error:
        read_image(image_file())
    assert error.value.status_code == 503
    assert "local indisponível" in error.value.detail
