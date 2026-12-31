import pytest

from app.ai.context_assembly import sentences_with_units


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Override the Redis-backed suite fixture for these pure parser tests."""


@pytest.mark.parametrize("stop", [".", "!", "?", "؟"])
@pytest.mark.parametrize("separator", [" ", "\t", "\n", "\n\n"])
def test_sentences_keep_first_marker_order_and_scope(stop, separator):
    body = (
        f"First [[U7]][[U2]][[U7]]{stop} [[U2]]"
        f"{separator}Second [[U8]]{stop}"
    )

    assert sentences_with_units(body) == [
        (f"First{stop}", [7, 2]),
        (f"Second{stop}", [8]),
    ]


def test_decimal_and_post_stop_markers_preserve_sentence_boundaries():
    body = "Mannitol is 42.1 g. [[U1]] Glucose too [[U2]][[U3]]. Plain sentence."

    assert sentences_with_units(body) == [
        ("Mannitol is 42.1 g.", [1]),
        ("Glucose too.", [2, 3]),
        ("Plain sentence.", []),
    ]


def test_empty_and_marker_only_paragraphs_produce_no_sentences():
    body = "\n\nFirst [[U3]].\n\n[[U99]] [[U100]]\n\nSecond [[U4]]?\n\n"

    assert sentences_with_units(body) == [("First.", [3]), ("Second?", [4])]


def test_empty_fragments_between_literal_nuls_produce_no_sentences():
    body = "First [[U3]].\x00\x00 \t\x00Second [[U4]]!"

    assert sentences_with_units(body) == [("First.", [3]), ("Second!", [4])]
