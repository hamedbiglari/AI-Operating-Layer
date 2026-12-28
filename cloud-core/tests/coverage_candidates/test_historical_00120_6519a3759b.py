from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingestion.providers import ocr


def test_ocr_image_file_reports_missing_tesseract_without_running_process(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr, "tesseract_available", lambda: False)

    def unexpected_run(*args, **kwargs):
        pytest.fail("must not invoke Tesseract when it is unavailable")

    monkeypatch.setattr(ocr.subprocess, "run", unexpected_run)

    with pytest.raises(FileNotFoundError, match="tesseract"):
        ocr.ocr_image_file(tmp_path / "scan.png")


@pytest.mark.parametrize(
    ("returncode", "stderr", "expected"),
    [
        (1, "engine failed", "engine failed"),
        (2, "x" * 400, "x" * 300),
        (3, "", "tesseract failed"),
    ],
)
def test_ocr_image_file_reports_bounded_subprocess_errors(monkeypatch, tmp_path, returncode, stderr, expected):
    monkeypatch.setattr(ocr, "tesseract_available", lambda: True)
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=returncode, stderr=stderr, stdout="ignored TSV")

    monkeypatch.setattr(ocr.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError) as exc:
        ocr.ocr_image_file(tmp_path / "scan.png", languages="eng+fas")

    assert str(exc.value) == expected
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ["tesseract", str(tmp_path / "scan.png"), "stdout", "-l", "eng+fas", "tsv"]
    assert kwargs == {
        "capture_output": True,
        "text": True,
        "timeout": ocr.OCR_TIMEOUT_SECONDS,
        "shell": False,
    }


def test_ocr_image_file_parses_successful_stdout_and_defaults_empty_stdout(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr, "tesseract_available", lambda: True)
    responses = iter([
        SimpleNamespace(returncode=0, stderr="", stdout=(
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t10\t20\t30\t10\t90\tInvoice\n"
        )),
        SimpleNamespace(returncode=0, stderr="", stdout=None),
    ])
    monkeypatch.setattr(ocr.subprocess, "run", lambda *args, **kwargs: next(responses))

    paragraphs = ocr.ocr_image_file(tmp_path / "invoice.png")
    assert len(paragraphs) == 1
    assert paragraphs[0].text == "Invoice"
    assert paragraphs[0].bbox == [10, 20, 40, 30]
    assert paragraphs[0].confidence == 0.9
    assert ocr.ocr_image_file(Path("empty.png")) == []
