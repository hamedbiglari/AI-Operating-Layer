from types import SimpleNamespace

import pytest

from app.services.entity_merge_service import _merge_conflicts


@pytest.mark.parametrize(
    ("source_type", "target_type", "source_ids", "target_ids", "expected"),
    [
        (
            "person",
            "organization",
            {},
            {},
            [
                {
                    "kind": "entity_type_mismatch",
                    "source_value": "person",
                    "target_value": "organization",
                }
            ],
        ),
        (
            "person",
            "person",
            {"z": "source-z", "shared": "source-shared", "same": "stable"},
            {"shared": "target-shared", "a": "target-a", "same": "stable"},
            [
                {
                    "kind": "external_id_conflict",
                    "namespace": "shared",
                    "source_value": "source-shared",
                    "target_value": "target-shared",
                }
            ],
        ),
        (
            "person",
            "person",
            None,
            {"registry": "target-value"},
            [],
        ),
    ],
)
def test_merge_conflicts_reports_only_type_and_shared_external_id_conflicts(
    source_type, target_type, source_ids, target_ids, expected
):
    source = SimpleNamespace(entity_type=source_type, external_ids=source_ids)
    target = SimpleNamespace(entity_type=target_type, external_ids=target_ids)

    assert _merge_conflicts(source, target) == expected


def test_merge_conflicts_orders_multiple_external_id_conflicts_by_namespace():
    source = SimpleNamespace(
        entity_type="person",
        external_ids={"zeta": "source-z", "alpha": "source-a"},
    )
    target = SimpleNamespace(
        entity_type="person",
        external_ids={"alpha": "target-a", "zeta": "target-z"},
    )

    assert _merge_conflicts(source, target) == [
        {
            "kind": "external_id_conflict",
            "namespace": "alpha",
            "source_value": "source-a",
            "target_value": "target-a",
        },
        {
            "kind": "external_id_conflict",
            "namespace": "zeta",
            "source_value": "source-z",
            "target_value": "target-z",
        },
    ]
