import pytest

from app.models.enums import RelationshipValidationStatus
from app.schemas.relationship import RelationshipReviewCreate


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        (None, None),
        ("A useful review note", "A useful review note"),
        ("  A note with surrounding whitespace \n", "A note with surrounding whitespace"),
        (" \t\n ", None),
    ],
)
def test_relationship_review_notes_are_normalized(notes, expected):
    review = RelationshipReviewCreate(
        to_status=RelationshipValidationStatus.CANDIDATE,
        notes=notes,
    )

    assert review.notes == expected
