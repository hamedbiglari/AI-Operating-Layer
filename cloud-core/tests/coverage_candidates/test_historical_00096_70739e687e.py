import pytest

from app.ingestion.providers.ocr import parse_tsv


HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def row(level=5, block=1, paragraph=1, line=1, left=0, top=0, width=10, height=5, confidence=80, text="word"):
    return f"{level}\t1\t{block}\t{paragraph}\t{line}\t1\t{left}\t{top}\t{width}\t{height}\t{confidence}\t{text}"


def test_empty_or_incomplete_tsv_returns_no_paragraphs():
    assert parse_tsv("") == []
    assert parse_tsv("level\ttext\n" + row()) == []


def test_skips_short_nonword_and_blank_rows():
    tsv = "\n".join(
        [
            HEADER,
            "5\t1\t1",  # fewer columns than the header
            row(level=4, text="block row"),
            row(text="  \t"),
            row(text=" kept "),
        ]
    )

    paragraphs = parse_tsv(tsv)

    assert len(paragraphs) == 1
    assert paragraphs[0].text == "kept"


def test_words_in_same_line_join_and_expand_bbox_and_average_valid_confidence():
    tsv = "\n".join(
        [
            HEADER,
            row(left=10, top=20, width=30, height=10, confidence=90, text="Mannitol"),
            row(left=45, top=18, width=20, height=15, confidence=70, text="42.1"),
            row(left=0, top=0, width=1, height=1, confidence=-1, text="ignored-confidence"),
        ]
    )

    paragraph = parse_tsv(tsv)[0]

    assert paragraph.lines[0].text == "Mannitol 42.1 ignored-confidence"
    assert paragraph.lines[0].bbox == [0.0, 0.0, 65.0, 33.0]
    assert paragraph.lines[0].confidence == 0.8


def test_invalid_confidence_is_ignored_and_all_missing_confidence_is_none():
    tsv = "\n".join(
        [HEADER, row(confidence="not-a-number", text="first"), row(confidence=-1, text="second")]
    )

    line = parse_tsv(tsv)[0].lines[0]

    assert line.text == "first second"
    assert line.confidence is None


@pytest.mark.parametrize(
    "rows, expected_texts",
    [
        ([row(block=2, text="later"), row(block=1, text="earlier")], ["later", "earlier"]),
        (
            [row(paragraph=2, text="second paragraph"), row(paragraph=1, text="first paragraph")],
            ["second paragraph", "first paragraph"],
        ),
        ([row(line=2, text="second line"), row(line=1, text="first line")], ["second line\nfirst line"]),
    ],
)
def test_preserves_first_seen_paragraph_and_line_order(rows, expected_texts):
    paragraphs = parse_tsv("\n".join([HEADER, *rows]))

    assert [paragraph.text for paragraph in paragraphs] == expected_texts


def test_each_paragraph_bbox_and_confidence_summarize_its_lines():
    tsv = "\n".join(
        [
            HEADER,
            row(paragraph=1, line=1, left=10, top=10, width=5, height=4, confidence=80, text="a"),
            row(paragraph=1, line=2, left=2, top=20, width=6, height=3, confidence=60, text="b"),
            row(paragraph=2, line=1, left=100, top=100, width=10, height=10, confidence=-1, text="c"),
        ]
    )

    first, second = parse_tsv(tsv)

    assert first.bbox == [2.0, 10.0, 15.0, 23.0]
    assert first.confidence == 0.7
    assert second.bbox == [100.0, 100.0, 110.0, 110.0]
    assert second.confidence is None
