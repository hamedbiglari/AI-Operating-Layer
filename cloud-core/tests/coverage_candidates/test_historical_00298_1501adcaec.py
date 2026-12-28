'''Regression tests for app.contracts.commerce.get_trust_summaries.

These tests exercise the two uncovered branches directly against the real
SQLAlchemy session fixture: the empty-subject fast path and the pending-review
bucket. The Evidence row is created with a real Source row resolved through the
Evidence.source_id foreign key so database constraints remain enforced.
'''

import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from app.contracts.commerce import (
    Evidence,
    EvidenceStatus,
    TrustRecord,
    TrustSubjectType,
    VerificationStatus,
    get_trust_summaries,
)


def _org_id(register_org_result: Mapping[str, Any]) -> uuid.UUID:
    for key in ('organization_id', 'org_id', 'id'):
        candidate = register_org_result.get(key)
        if candidate is not None:
            return candidate if isinstance(candidate, uuid.UUID) else uuid.UUID(str(candidate))

    for key in ('organization', 'org'):
        nested = register_org_result.get(key)
        if isinstance(nested, Mapping):
            return _org_id(nested)

    raise AssertionError('register_org fixture did not expose an organization id')


def _enum_first(column) -> Any:
    enum_cls = getattr(column.type, 'enum_class', None)
    if enum_cls is not None:
        return next(iter(enum_cls))

    enums = getattr(column.type, 'enums', None)
    if enums:
        return enums[0]

    return None


def _coerce_for_column(column, value: Any) -> Any:
    enum_cls = getattr(column.type, 'enum_class', None)
    if enum_cls is not None:
        if isinstance(value, enum_cls):
            return value
        if hasattr(value, 'name') and value.name in enum_cls.__members__:
            return enum_cls[value.name]
        return value

    enums = getattr(column.type, 'enums', None)
    if enums:
        if hasattr(value, 'value'):
            return value.value
        if hasattr(value, 'name') and value.name in enums:
            return value.name

    return value


def _default_for_column(column) -> Any:
    type_name = type(column.type).__name__.lower()

    if 'uuid' in type_name:
        return uuid.uuid4()
    if 'bool' in type_name:
        return False
    if 'int' in type_name:
        return 0
    if any(token in type_name for token in ('float', 'numeric', 'decimal')):
        return 0
    if any(token in type_name for token in ('date', 'time')):
        return datetime.now(timezone.utc)
    if 'json' in type_name:
        return {}

    enum_value = _enum_first(column)
    if enum_value is not None:
        return enum_value

    name = column.name.lower()
    if name.endswith('_id') or name == 'id':
        return uuid.uuid4()
    if 'email' in name:
        return 'test@example.test'
    if 'url' in name or 'uri' in name:
        return 'https://example.test/resource'
    return 'test'


def _build_row(model, overrides: Mapping[str, Any]):
    values: dict[str, Any] = {}

    for column in model.__table__.columns:
        type_name = type(column.type).__name__.lower()

        if column.name in overrides:
            values[column.name] = _coerce_for_column(column, overrides[column.name])
            continue

        if column.primary_key:
            if column.default is None and column.server_default is None and 'uuid' in type_name:
                values[column.name] = uuid.uuid4()
            continue

        if column.default is not None or column.server_default is not None or column.nullable:
            continue

        values[column.name] = _default_for_column(column)

    return model(**values)


def _pk_needs_explicit_value(column) -> bool:
    type_name = type(column.type).__name__.lower()
    if 'uuid' in type_name:
        return True
    if 'int' in type_name:
        if column.autoincrement in (True, 'auto'):
            return False
    if column.default is not None or column.server_default is not None:
        return False
    return True


def _insert_required_row(
    db_session,
    table,
    organization_id: uuid.UUID,
    overrides: Mapping[str, Any] | None = None,
    seen: set[str] | None = None,
):
    overrides = dict(overrides or {})
    seen = set(seen or ())
    if table.name in seen:
        raise AssertionError(f'cyclic required foreign key while creating {table.name}')
    seen.add(table.name)

    values: dict[str, Any] = {}
    for column in table.columns:
        if column.name in overrides:
            values[column.name] = _coerce_for_column(column, overrides[column.name])
            continue

        if column.primary_key:
            if _pk_needs_explicit_value(column):
                values[column.name] = _default_for_column(column)
            continue

        if column.nullable or column.default is not None or column.server_default is not None:
            continue

        if column.foreign_keys:
            fk = next(iter(column.foreign_keys))
            target = fk.column.table
            if column.name == 'organization_id' or target.name in ('organization', 'organizations'):
                values[column.name] = organization_id
            else:
                values[column.name] = _insert_required_row(
                    db_session,
                    target,
                    organization_id,
                    {},
                    seen,
                )
            continue

        values[column.name] = _default_for_column(column)

    result = db_session.execute(table.insert().values(values))
    pk_columns = list(table.primary_key.columns)
    if not pk_columns:
        raise AssertionError(f'table {table.name} has no primary key')

    pk_column = pk_columns[0]
    if pk_column.name in values:
        return values[pk_column.name]

    inserted = result.inserted_primary_key
    if inserted and inserted[0] is not None:
        return inserted[0]

    raise AssertionError(f'could not determine primary key for {table.name}')


def _insert_source_for_evidence(db_session, organization_id: uuid.UUID):
    source_fk = next(iter(Evidence.__table__.c.source_id.foreign_keys))
    source_table = source_fk.column.table
    return _insert_required_row(
        db_session,
        source_table,
        organization_id,
        {'organization_id': organization_id},
    )


def _make_evidence(db_session, organization_id: uuid.UUID, status: Any):
    source_id = _insert_source_for_evidence(db_session, organization_id)
    evidence = _build_row(
        Evidence,
        {
            'organization_id': organization_id,
            'source_id': source_id,
            'status': status,
        },
    )
    db_session.add(evidence)
    db_session.flush()
    return evidence


def _make_trust_record(
    db_session,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    evidence_id: uuid.UUID,
    verification_status: Any,
):
    record = _build_row(
        TrustRecord,
        {
            'organization_id': organization_id,
            'subject_type': TrustSubjectType.PRODUCT,
            'subject_id': subject_id,
            'evidence_id': evidence_id,
            'verification_status': verification_status,
        },
    )
    db_session.add(record)
    db_session.flush()
    return record


def _non_rejected_evidence_status():
    for status in EvidenceStatus:
        if status is not EvidenceStatus.REJECTED:
            return status
    raise AssertionError('EvidenceStatus has no non-rejected member')


def test_get_trust_summaries_returns_empty_mapping_without_subject_ids(
    db_session, register_org
) -> None:
    organization_id = _org_id(register_org())

    result = get_trust_summaries(
        db_session,
        subject_ids=[],
        organization_id=organization_id,
    )

    assert result == {}


def test_get_trust_summaries_counts_pending_review_trust_record(
    db_session, register_org
) -> None:
    organization_id = _org_id(register_org())
    subject_id = uuid.uuid4()

    evidence = _make_evidence(
        db_session,
        organization_id,
        _non_rejected_evidence_status(),
    )
    _make_trust_record(
        db_session,
        organization_id,
        subject_id,
        evidence.id,
        VerificationStatus.PENDING_REVIEW,
    )

    summaries = get_trust_summaries(
        db_session,
        subject_ids=[subject_id],
        organization_id=organization_id,
    )

    summary = summaries[subject_id]
    assert summary.subject_id == subject_id
    assert summary.pending_review == 1
    assert summary.verified == 0
    assert summary.unverified == 0
    assert summary.rejected == 0
    assert summary.verified_trust_types == []
