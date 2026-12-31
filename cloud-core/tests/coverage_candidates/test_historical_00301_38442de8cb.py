import subprocess
from pathlib import Path

from app.ingestion.providers import ocr as ocr_provider
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


SAMPLE_TSV = (
    'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
    '5\t1\t1\t1\t1\t1\t10\t20\t30\t10\t90\tMannitol\n'
    '5\t1\t1\t1\t1\t2\t45\t20\t20\t10\t70\t42.1\n'
    '5\t1\t1\t1\t2\t1\t10\t40\t50\t10\t-1\tgrams\n'
)


@pytest.fixture
def ocr():
    return ocr_provider


@pytest.fixture
def tesseract(ocr, monkeypatch):
    lookup = Mock(return_value='fake-tesseract')
    run = Mock(side_effect=AssertionError('Unexpected Tesseract invocation'))
    monkeypatch.setattr(ocr, 'shutil', SimpleNamespace(which=lookup))
    monkeypatch.setattr(ocr, 'subprocess', SimpleNamespace(run=run))
    return lookup, run


def test_tesseract_version_does_not_launch_when_binary_is_missing(ocr, tesseract):
    lookup, run = tesseract
    lookup.return_value = None

    assert ocr.tesseract_version() is None

    lookup.assert_called_once_with('tesseract')
    run.assert_not_called()


@pytest.mark.parametrize(
    ('stdout', 'stderr', 'expected'),
    [
        ('  tesseract 5.3.0  \r\n leptonica\r\n', 'warning', 'tesseract 5.3.0'),
        ('', '  tesseract 5.2.0\nextra details\n', 'tesseract 5.2.0'),
        ('  \nsecond line\n', 'warning', 'unknown'),
        ('', '', None),
    ],
    ids=['stdout-first-line', 'stderr-fallback', 'blank-first-line', 'empty-streams'],
)
def test_tesseract_version_interprets_process_output(ocr, tesseract, stdout, stderr, expected):
    lookup, run = tesseract
    run.side_effect = None
    run.return_value = subprocess.CompletedProcess(['tesseract', '--version'], 0, stdout, stderr)

    assert ocr.tesseract_version() == expected

    lookup.assert_called_once_with('tesseract')
    run.assert_called_once_with(['tesseract', '--version'], capture_output=True, text=True, timeout=10)


def test_tesseract_version_returns_none_on_timeout(ocr, tesseract):
    _, run = tesseract
    run.side_effect = subprocess.TimeoutExpired(['tesseract', '--version'], 10)

    assert ocr.tesseract_version() is None

    run.assert_called_once_with(['tesseract', '--version'], capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize(
    ('data', 'options', 'filename', 'language'),
    [
        (b'\x89PNG\r\n\x1a\n\x00\xff', {}, 'page.png', 'eng'),
        (bytes(range(256)), {'languages': ' eng+fas ', 'suffix': '.tiff'}, 'page.tiff', 'eng+fas'),
        (b'', {}, 'page.png', 'eng'),
    ],
    ids=['default-png', 'custom-suffix-and-language', 'empty-input-forwarded'],
)
def test_ocr_image_bytes_stages_exact_bytes_and_returns_parsed_tsv(
    ocr, tesseract, data, options, filename, language
):
    lookup, run = tesseract
    staged_paths = []

    def fake_run(args, **kwargs):
        target = Path(args[1])
        staged_paths.append(target)
        assert target.name == filename
        assert target.read_bytes() == data
        assert args == ['tesseract', str(target), 'stdout', '-l', language, 'tsv']
        assert kwargs == {'capture_output': True, 'text': True, 'timeout': 60, 'shell': False}
        return subprocess.CompletedProcess(args, 0, SAMPLE_TSV, '')

    run.side_effect = fake_run

    paragraphs = ocr.ocr_image_bytes(data, **options)

    lookup.assert_called_once_with('tesseract')
    assert run.call_count == 1
    assert not staged_paths[0].parent.exists()
    assert len(paragraphs) == 1
    paragraph = paragraphs[0]
    assert paragraph.text == 'Mannitol 42.1\ngrams'
    assert paragraph.bbox == [10, 20, 65, 50]
    assert paragraph.confidence == pytest.approx(0.8)
    assert [line.bbox for line in paragraph.lines] == [[10, 20, 65, 30], [10, 40, 60, 50]]
    assert paragraph.lines[0].confidence == pytest.approx(0.8)
    assert paragraph.lines[1].confidence is None


def test_ocr_image_bytes_cleans_up_after_engine_failure(ocr, tesseract):
    _, run = tesseract
    staged_paths = []
    data = b'broken image'

    def fake_run(args, **kwargs):
        target = Path(args[1])
        staged_paths.append(target)
        assert target.read_bytes() == data
        return subprocess.CompletedProcess(args, 1, '', 'Cannot read image')

    run.side_effect = fake_run

    with pytest.raises(RuntimeError, match='^Cannot read image$'):
        ocr.ocr_image_bytes(data)

    assert run.call_count == 1
    assert not staged_paths[0].parent.exists()


def test_ocr_image_bytes_propagates_missing_binary_without_launching(ocr, tesseract):
    lookup, run = tesseract
    lookup.return_value = None

    with pytest.raises(FileNotFoundError, match='^tesseract$'):
        ocr.ocr_image_bytes(b'image')

    lookup.assert_called_once_with('tesseract')
    run.assert_not_called()
