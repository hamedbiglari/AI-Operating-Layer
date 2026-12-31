import pytest

from app.services.actor_signatures import SIGNATURES, match, needles


@pytest.mark.parametrize("signature", SIGNATURES)
def test_match_finds_each_signature_case_insensitively(signature):
    result = match(f"prefix {signature.needle.swapcase()} suffix")

    assert result is signature


@pytest.mark.parametrize("user_agent", ["", "   ", "\t\n"])
def test_match_returns_none_for_empty_or_whitespace_user_agent(user_agent):
    assert match(user_agent) is None


def test_match_returns_none_for_unrecognized_user_agent():
    assert match("UnlistedClient/1.0") is None


def test_match_returns_first_signature_when_multiple_needles_are_present():
    result = match("ClaudeBot GPTBot")

    assert result is next(signature for signature in SIGNATURES if signature.needle == "GPTBot")


def test_needles_returns_signature_needles_in_table_order():
    result = needles()

    assert result == [signature.needle for signature in SIGNATURES]


def test_needles_returns_a_fresh_list_each_time():
    first = needles()
    first.clear()

    assert needles() == [signature.needle for signature in SIGNATURES]
