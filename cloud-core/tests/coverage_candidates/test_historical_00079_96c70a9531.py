import hashlib
import sys
import types

import pytest

from app.ingestion import extractors


class FakeImage:
    def __init__(self, name, data=b"image-bytes", error=None):
        self.name = name
        self._data = data
        self._error = error

    @property
    def data(self):
        if self._error is not None:
            raise self._error
        return self._data


class FakePage:
    def __init__(self, images=(), error=None):
        self._images = images
        self._error = error

    @property
    def images(self):
        if self._error is not None:
            raise self._error
        return self._images


def install_reader(monkeypatch, pages):
    monkeypatch.setitem(
        sys.modules,
        "pypdf",
        types.SimpleNamespace(PdfReader=lambda path: types.SimpleNamespace(pages=pages)),
    )


def test_extract_pdf_images_hashes_and_returns_embedded_bytes(monkeypatch, tmp_path):
    data = b"embedded image payload"
    install_reader(monkeypatch, [FakePage([FakeImage("img-1", data)])])

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "sample.pdf")

    digest = hashlib.sha256(data).hexdigest()
    assert notes == []
    assert payloads == {digest: data}
    assert len(images) == 1
    assert images[0].page_number == 1
    assert images[0].asset_id == "img-1"
    assert images[0].byte_size == len(data)
    assert images[0].source_hash == digest
    assert images[0].status is extractors.AssetStatus.EXTRACTED


def test_extract_pdf_images_records_oversized_image_without_payload(monkeypatch, tmp_path):
    limit = extractors.MAX_IMAGE_BYTES
    install_reader(monkeypatch, [FakePage([FakeImage("large", b"x" * (limit + 1))])])

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "large.pdf")

    assert notes == []
    assert payloads == {}
    assert len(images) == 1
    assert images[0].asset_id == "large"
    assert images[0].byte_size == limit + 1
    assert images[0].source_hash == ""
    assert images[0].status is extractors.AssetStatus.DETECTED_NOT_EXTRACTED
    assert images[0].error == f"exceeds {limit} byte cap"


def test_extract_pdf_images_records_failed_item_and_continues(monkeypatch, tmp_path):
    install_reader(
        monkeypatch,
        [FakePage([FakeImage("broken", error=ValueError("bad data")), FakeImage("ok", b"ok")])],
    )

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "sample.pdf")

    assert notes == []
    assert len(images) == 2
    assert images[0].asset_id == "broken"
    assert images[0].byte_size == 0
    assert images[0].status is extractors.AssetStatus.FAILED
    assert images[0].error == "ValueError"
    assert images[1].asset_id == "ok"
    assert images[1].status is extractors.AssetStatus.EXTRACTED
    assert payloads == {hashlib.sha256(b"ok").hexdigest(): b"ok"}


def test_extract_pdf_images_notes_listing_error_and_continues(monkeypatch, tmp_path):
    install_reader(
        monkeypatch,
        [FakePage(error=RuntimeError("listing")), FakePage([FakeImage("later", b"later")])],
    )

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "sample.pdf")

    assert len(images) == 1
    assert images[0].page_number == 2
    assert images[0].asset_id == "later"
    assert notes == ["page 1: image listing failed (RuntimeError)"]
    assert payloads == {hashlib.sha256(b"later").hexdigest(): b"later"}


def test_extract_pdf_images_returns_empty_result_if_pypdf_unavailable(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "pypdf", None)

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "sample.pdf")

    assert images == []
    assert notes == ["pypdf unavailable; embedded images not extracted"]
    assert payloads == {}


@pytest.mark.parametrize("reader_error", [OSError("invalid PDF"), RuntimeError("reader failed")])
def test_extract_pdf_images_reports_reader_error(monkeypatch, tmp_path, reader_error):
    def fail_reader(path):
        raise reader_error

    monkeypatch.setitem(sys.modules, "pypdf", types.SimpleNamespace(PdfReader=fail_reader))

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "bad.pdf")

    assert images == []
    assert notes == [f"image extraction failed: {type(reader_error).__name__}: {reader_error}"]
    assert payloads == {}


def test_extract_pdf_images_stops_at_image_cap(monkeypatch, tmp_path):
    cap = extractors.MAX_IMAGES
    pages = [FakePage([FakeImage(f"image-{i}", str(i).encode()) for i in range(cap + 1)])]
    install_reader(monkeypatch, pages)

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "many.pdf")

    assert len(images) == cap
    assert [image.asset_id for image in images] == [f"image-{i}" for i in range(cap)]
    assert notes == [f"image cap {cap} reached; extraction truncated"]
    assert len(payloads) == cap


def test_extract_pdf_images_page_slice_limits_scanned_pages(monkeypatch, tmp_path):
    page_cap = extractors.MAX_PAGES
    # Keep the independent image cap above the page cap to isolate page slicing.
    monkeypatch.setattr(extractors, "MAX_IMAGES", page_cap + 1)
    pages = [
        FakePage([FakeImage(f"page-{i}", str(i).encode())])
        for i in range(page_cap + 1)
    ]
    install_reader(monkeypatch, pages)

    images, notes, payloads = extractors.extract_pdf_images(tmp_path / "many-pages.pdf")

    assert len(images) == page_cap
    assert images[0].page_number == 1
    assert images[-1].page_number == page_cap
    assert images[-1].asset_id == f"page-{page_cap - 1}"
    assert notes == []
    assert len(payloads) == page_cap
    assert f"page-{page_cap}" not in {image.asset_id for image in images}
