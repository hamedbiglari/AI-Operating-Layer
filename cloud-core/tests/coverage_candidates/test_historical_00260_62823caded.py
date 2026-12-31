import pytest

from app.ai.context_assembly import estimate_tokens
from app.services.knowledge_transfer_job_service import _split_text


@pytest.mark.parametrize(
    ('text', 'token_limit', 'expected'),
    [
        pytest.param('', 0, [], id='empty-at-budget'),
        pytest.param('', -1, [], id='empty-over-negative-budget'),
        pytest.param('abcd', 2, ['abcd'], id='exact-budget'),
        pytest.param('A界\nB', 1, ['A', '界', 'B'], id='single-character-fallback'),
        pytest.param(' ' * 15 + 'abc', 3, [' abc'], id='discard-blank-fragments'),
        pytest.param(
            ' ' * 13 + 'abc', 3, [' ' * 6 + 'ab', 'bc'],
            id='keep-leading-whitespace-in-nonblank-fragment',
        ),
        pytest.param(
            'abcdefghi \nXYZ', 4, ['abcdefghi \n', '\nXYZ'],
            id='prefer-latest-whitespace-and-keep-fitting-tail',
        ),
    ],
)
def test_split_text_edge_cases(text, token_limit, expected):
    assert _split_text(text, token_limit=token_limit) == expected


@pytest.mark.parametrize('first_codepoint', [ord('A'), ord('界')], ids=['latin', 'cjk'])
@pytest.mark.parametrize('token_limit', [2, 4, 8])
def test_split_text_preserves_unbroken_text_with_bounded_overlapping_fragments(
    first_codepoint, token_limit,
):
    text = ''.join(chr(first_codepoint + offset) for offset in range(40))

    parts = _split_text(text, token_limit=token_limit)

    assert len(parts) > 1
    assert parts[0][0] == text[0]
    assert parts[-1][-1] == text[-1]
    previous_start = -1
    previous_end = 0
    for part in parts:
        assert part
        assert estimate_tokens(part) <= token_limit
        start = text.index(part)
        end = start + len(part)
        assert previous_start < start <= previous_end < end
        if previous_start >= 0 and estimate_tokens(text[previous_start:start + 2]) <= token_limit:
            assert start < previous_end
        previous_start, previous_end = start, end
