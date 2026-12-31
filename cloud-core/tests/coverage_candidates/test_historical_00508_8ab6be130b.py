import hashlib
import sys
import types
from pathlib import Path

import pytest

from app.ingestion.converter import ConversionStatus, MarkItDownConverter


@pytest.fixture
def source_file(tmp_path: Path) -> Path:
    path = tmp_path / "sample.txt"
    path.write_bytes(b"original source bytes")
    return path


def install_markitdown(monkeypatch, *, text_content=None, error=None, calls=None):
    """Provide an isolated MarkItDown module so tests never call external services."""
    calls = calls if calls is not None else []

    class FakeMarkItDown:
        def __init__(self, *, enable_plugins):
            calls.append(("init", enable_plugins))

        def convert(self, path):
            calls.append(("convert", path))
            if error is not None:
                raise error
            return types.SimpleNamespace(text_content=text_content)

    monkeypatch.setitem(sys.modules, "markitdown", types.SimpleNamespace(MarkItDown=FakeMarkItDown))
    return calls


def test_convert_success_records_source_and_output_provenance(source_file, monkeypatch):
    calls = install_markitdown(monkeypatch, text_content="Useful converted text")

    result = MarkItDownConverter(enable_plugins=True).convert(source_file, mime_type="text/plain")

    assert result.status is ConversionStatus.SUCCEEDED
    assert result.ok is True
    assert result.markdown == "Useful converted text"
    assert result.source_hash == hashlib.sha256(b"original source bytes").hexdigest()
    assert result.source_size_bytes == len(b"original source bytes")
    assert result.source_mime_type == "text/plain"
    assert result.output_size_bytes == len("Useful converted text")
    assert result.converter_name == "markitdown"
    assert result.converter_version
    assert result.conversion_options == {"enable_plugins": True}
    assert calls == [("init", True), ("convert", str(source_file))]
    assert result.duration_seconds >= 0


@pytest.mark.parametrize("output", [None, "", "  \n", "None", " None \n"])
def test_convert_treats_missing_or_placeholder_text_as_empty(source_file, monkeypatch, output):
    install_markitdown(monkeypatch, text_content=output)

    result = MarkItDownConverter().convert(source_file)

    assert result.status is ConversionStatus.EMPTY
    assert result.ok is False
    assert result.markdown is None
    assert result.output_size_bytes == 0
    assert result.error == "Converter produced no usable text (malformed or content-free source)"


def test_convert_records_converter_exception_as_bounded_failure(source_file, monkeypatch):
    install_markitdown(monkeypatch, error=RuntimeError("conversion failed"))

    result = MarkItDownConverter().convert(source_file)

    assert result.status is ConversionStatus.FAILED
    assert result.ok is False
    assert result.markdown is None
    assert result.error == "RuntimeError: conversion failed"
    assert result.source_hash == hashlib.sha256(source_file.read_bytes()).hexdigest()


def test_convert_does_not_import_engine_for_unsupported_file(tmp_path, monkeypatch):
    path = tmp_path / "payload.exe"
    path.write_bytes(b"binary")
    monkeypatch.delitem(sys.modules, "markitdown", raising=False)

    result = MarkItDownConverter().convert(path, mime_type="application/octet-stream")

    assert result.status is ConversionStatus.UNSUPPORTED
    assert result.markdown is None
    assert result.error == "No converter for extension '.exe'"
    assert result.source_size_bytes == len(b"binary")
    assert result.conversion_options == {"enable_plugins": False}


def test_convert_empty_source_skips_engine(tmp_path, monkeypatch):
    path = tmp_path / "empty.txt"
    path.write_bytes(b"")
    calls = install_markitdown(monkeypatch, text_content="should not be used")

    result = MarkItDownConverter().convert(path)

    assert result.status is ConversionStatus.EMPTY
    assert result.markdown is None
    assert result.error == "Source file is empty"
    assert result.source_hash == hashlib.sha256(b"").hexdigest()
    assert calls == []
