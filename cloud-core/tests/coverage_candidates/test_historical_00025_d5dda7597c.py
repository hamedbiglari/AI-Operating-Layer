from types import SimpleNamespace

import pytest

from app.ingestion import extractors


@pytest.fixture
def fake_tesseract(monkeypatch):
    monkeypatch.setattr(extractors, "tesseract_version", lambda: "tesseract 5.3.0")
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(stdout="  recognized text\n")

    monkeypatch.setattr(extractors.subprocess, "run", run)
    return calls


def test_ocr_image_returns_unavailable_without_tesseract(monkeypatch):
    monkeypatch.setattr(extractors, "tesseract_version", lambda: None)
    monkeypatch.setattr(
        extractors.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("must not invoke subprocess without tesseract"),
    )

    assert extractors.ocr_image(b"x" * extractors.MIN_OCR_IMAGE_BYTES) == (
        extractors.OcrStatus.UNAVAILABLE,
        None,
        None,
    )


@pytest.mark.parametrize("size", [0, extractors.MIN_OCR_IMAGE_BYTES - 1])
def test_ocr_image_does_not_attempt_small_image(size, fake_tesseract):
    assert extractors.ocr_image(b"x" * size) == (
        extractors.OcrStatus.NOT_ATTEMPTED,
        None,
        "tesseract 5.3.0",
    )
    assert fake_tesseract == []


def test_ocr_image_runs_with_safe_language_and_temporary_file(fake_tesseract):
    status, text, version = extractors.ocr_image(
        b"image bytes" * 100, languages=" eng+fas "
    )

    assert (status, text, version) == (
        extractors.OcrStatus.SUCCEEDED,
        "recognized text",
        "tesseract 5.3.0",
    )
    assert len(fake_tesseract) == 1
    args, kwargs = fake_tesseract[0]
    assert args[:1] == ["tesseract"]
    assert args[2:] == ["stdout", "-l", "eng+fas"]
    assert args[1].endswith("asset.bin")
    assert kwargs == {
        "capture_output": True,
        "text": True,
        "timeout": extractors.OCR_TIMEOUT_SECONDS,
        "shell": False,
    }


def test_ocr_image_returns_no_text_status_for_empty_output(fake_tesseract):
    def run(args, **kwargs):
        return SimpleNamespace(stdout=" \n\t ")

    # Replace the subprocess boundary after the fixture installed its recorder.
    fake_tesseract  # keeps fixture setup explicit
    extractors.subprocess.run = run

    assert extractors.ocr_image(b"x" * extractors.MIN_OCR_IMAGE_BYTES) == (
        extractors.OcrStatus.NO_TEXT_FOUND,
        None,
        "tesseract 5.3.0",
    )


@pytest.mark.parametrize(
    "error",
    [extractors.subprocess.TimeoutExpired("tesseract", extractors.OCR_TIMEOUT_SECONDS), OSError("spawn failed")],
    ids=["timeout", "subprocess-error"],
)
def test_ocr_image_reports_failure_for_subprocess_errors(monkeypatch, error):
    monkeypatch.setattr(extractors, "tesseract_version", lambda: "tesseract 5.3.0")

    def run(*args, **kwargs):
        raise error

    monkeypatch.setattr(extractors.subprocess, "run", run)

    assert extractors.ocr_image(b"x" * extractors.MIN_OCR_IMAGE_BYTES) == (
        extractors.OcrStatus.FAILED,
        None,
        "tesseract 5.3.0",
    )
