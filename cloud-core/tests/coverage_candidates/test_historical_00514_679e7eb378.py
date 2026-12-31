import pytest

from app.ingestion.providers import ocr as tess
from app.ingestion.providers.base import Availability
from app.ingestion.providers.image_provider import ImageOcrProvider


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (False, Availability(False, "tesseract is not installed")),
        (True, Availability(True)),
    ],
)
def test_availability_reports_tesseract_installation_state(monkeypatch, installed, expected):
    monkeypatch.setattr(tess, "tesseract_available", lambda: installed)

    result = ImageOcrProvider().availability()

    assert result.available is expected.available
    assert result.reason == expected.reason
