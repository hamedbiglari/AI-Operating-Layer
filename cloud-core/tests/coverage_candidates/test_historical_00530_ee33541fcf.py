import math

import pytest

from app.integrations.embeddings.deterministic import DeterministicHashEmbeddingProvider


@pytest.mark.parametrize("text", ["", "hello", "مرحبا", "a longer string with several words"])
def test_embed_returns_finite_unit_length_vector_for_nonzero_dimensions(text):
    provider = DeterministicHashEmbeddingProvider(dimensions=8)

    vector = provider.embed(text)

    assert len(vector) == 8
    assert all(math.isfinite(value) for value in vector)
    assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0)


def test_embed_is_deterministic_and_distinguishes_different_text():
    provider = DeterministicHashEmbeddingProvider(dimensions=8)

    first = provider.embed("same input")

    assert provider.embed("same input") == first
    assert provider.embed("different input") != first


def test_embed_returns_empty_vector_when_dimensions_are_zero():
    provider = DeterministicHashEmbeddingProvider(dimensions=8)
    provider.dimensions = 0

    vector = provider.embed("any text")

    assert vector == []


def test_embed_batch_preserves_order_and_matches_single_embeddings():
    provider = DeterministicHashEmbeddingProvider(dimensions=4)
    texts = ["first", "second", "first"]

    vectors = provider.embed_batch(texts)

    assert vectors == [provider.embed(text) for text in texts]
    assert vectors[0] == vectors[2]
    assert vectors[0] != vectors[1]
