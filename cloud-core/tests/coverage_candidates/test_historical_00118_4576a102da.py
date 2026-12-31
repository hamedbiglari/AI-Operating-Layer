from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers.local_pdf import (
    LocalPdfProvider,
    _Block,
    _Seg,
    _Stats,
    _plausible_unruled_table,
)


@pytest.fixture
def provider() -> LocalPdfProvider:
    return LocalPdfProvider()


def make_seg(
    text: str,
    *,
    x0: float = 12.0,
    x1: float = 100.0,
    top: float = 20.0,
    bottom: float = 30.0,
    size: float = 10.0,
    font: str = 'Test',
    upright: bool = True,
) -> _Seg:
    return _Seg(
        words=[{'text': text, 'x0': x0, 'x1': x1}],
        x0=x0,
        top=top,
        x1=x1,
        bottom=bottom,
        size=size,
        fonts=[font],
        rtl=False,
        upright=upright,
    )


def make_block(
    text: str,
    *,
    size: float = 10.0,
    font: str = 'Test',
    top: float = 20.0,
    bottom: float = 30.0,
    upright: bool = True,
) -> _Block:
    return _Block([make_seg(text, size=size, font=font, top=top, bottom=bottom, upright=upright)])


def classify(
    provider: LocalPdfProvider,
    text: str,
    *,
    size: float = 10.0,
    font: str = 'Test',
    top: float = 20.0,
    bottom: float = 30.0,
    body_size: float = 10.0,
    upright: bool = True,
):
    return provider._classify_block(
        make_block(text, size=size, font=font, top=top, bottom=bottom, upright=upright),
        Page(number=2, width=200.0, height=800.0),
        body_size,
    )










def test_list_like_block_without_segments_returns_no_elements(provider):
    block = SimpleNamespace(
        text='1. orphan',
        segs=[],
        x0=12.0,
        top=20.0,
        x1=100.0,
        bottom=30.0,
        size=10.0,
    )

    elements = provider._classify_block(block, Page(number=1, width=200.0, height=800.0), 10.0)

    assert elements == []




























class FakeTable:
    def __init__(self, rows, *, bbox=(1, 2, 30, 40), geometry=None, error=None):
        self._data = rows
        self.bbox = bbox
        self.rows = geometry or []
        self.error = error

    def extract(self):
        if self.error:
            raise self.error
        return self._data


def make_page(ruled=None, text=None, *, ruled_error=None, text_error=None):
    class FakePage:
        def find_tables(self, settings=None):
            if settings is None:
                if ruled_error:
                    raise ruled_error
                return ruled or []
            if text_error:
                raise text_error
            return text or []

    return FakePage()
