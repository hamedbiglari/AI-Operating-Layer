'''Regression tests for commerce_service.list_product_evidence.

The target branch adds a verification_status predicate only when the caller
supplies a truthy status. These dependency-level tests isolate persistence
with a recording session and assert the generated SQL predicate directly.
'''

from uuid import uuid4

from app.models.enums import VerificationStatus
from app.services import commerce_service


class _FakeResult:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._scalar

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _RecordingSession:
    def __init__(self, *, total, rows):
        self.total = total
        self.rows = rows
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _FakeResult(scalar=self.total)
        return _FakeResult(rows=self.rows)


def _verified_status():
    for member in VerificationStatus:
        name = member.name.upper()
        if 'VERIFIED' in name and 'UNVERIFIED' not in name:
            return member
    raise AssertionError('VerificationStatus must expose a verified state')


def _call_list_product_evidence(db, *, verification_status):
    return commerce_service.list_product_evidence(
        db,
        product_id=uuid4(),
        organization_id=uuid4(),
        verification_status=verification_status,
        sort=None,
        limit=25,
        offset=5,
    )


def test_list_product_evidence_applies_verification_status_filter(monkeypatch):
    monkeypatch.setattr(commerce_service, 'get_product_or_404', lambda *args, **kwargs: None)
    rows = [object(), object()]
    db = _RecordingSession(total=2, rows=rows)

    result_rows, total = _call_list_product_evidence(
        db, verification_status=_verified_status()
    )

    assert result_rows == rows
    assert total == 2
    assert len(db.statements) == 2
    rows_statement = db.statements[1]
    assert rows_statement.whereclause is not None
    assert 'verification_status' in str(rows_statement.whereclause)
    assert 'product_id' in str(rows_statement.whereclause)
    assert 'organization_id' in str(rows_statement.whereclause)


def test_list_product_evidence_omits_verification_status_filter_when_none(monkeypatch):
    monkeypatch.setattr(commerce_service, 'get_product_or_404', lambda *args, **kwargs: None)
    rows = [object()]
    db = _RecordingSession(total=1, rows=rows)

    result_rows, total = _call_list_product_evidence(db, verification_status=None)

    assert result_rows == rows
    assert total == 1
    assert len(db.statements) == 2
    rows_statement = db.statements[1]
    assert rows_statement.whereclause is not None
    assert 'verification_status' not in str(rows_statement.whereclause)
    assert 'product_id' in str(rows_statement.whereclause)
    assert 'organization_id' in str(rows_statement.whereclause)
