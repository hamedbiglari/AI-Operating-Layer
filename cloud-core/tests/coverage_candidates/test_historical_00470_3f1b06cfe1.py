import pytest
from types import SimpleNamespace
from uuid import uuid4

from app.api.v1 import knowledge_transfer as kt_api


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return self._value


class _CountSelect:
    def __init__(self):
        self.source = None

    def select_from(self, source):
        self.source = source
        return self


class _FakeQuery:
    def __init__(self, records):
        self.records = list(records)
        self.criteria = []
        self.limit_value = None
        self.offset_value = None

    def where(self, criterion):
        self.criteria.append(criterion)
        left = getattr(criterion, 'left', None)
        right = getattr(criterion, 'right', None)
        key = getattr(left, 'key', None) or getattr(left, 'name', None)
        value = getattr(right, 'value', right)
        if key is not None:
            self.records = [
                record for record in self.records
                if getattr(record, key) == value
            ]
        return self

    def subquery(self):
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def offset(self, value):
        self.offset_value = value
        return self

    def result_records(self):
        start = self.offset_value or 0
        if self.limit_value is None:
            return self.records[start:]
        return self.records[start:start + self.limit_value]


class _FakeDb:
    def execute(self, statement):
        if isinstance(statement, _CountSelect):
            return _FakeResult(len(statement.source.records))
        if isinstance(statement, _FakeQuery):
            return _FakeResult(statement.result_records())
        raise AssertionError('unexpected statement: {!r}'.format(statement))


class _FakePage:
    def __class_getitem__(cls, item):
        return cls

    def __init__(self, *, items, total, limit, offset):
        self.items = items
        self.total = total
        self.limit = limit
        self.offset = offset


class _FakePackageOut:
    @staticmethod
    def model_validate(record):
        return record


def _fake_select(*args, **kwargs):
    return _CountSelect()


def _records():
    knowledge_object_id = uuid4()
    return knowledge_object_id, [
        SimpleNamespace(
            id=uuid4(),
            status='accepted',
            knowledge_object_id=knowledge_object_id,
        ),
        SimpleNamespace(
            id=uuid4(),
            status='rejected',
            knowledge_object_id=knowledge_object_id,
        ),
    ]


def _install_doubles(monkeypatch, query):
    monkeypatch.setattr(
        kt_api,
        '_visible_packages_query',
        lambda db, user: query,
    )
    monkeypatch.setattr(
        kt_api,
        'apply_sort',
        lambda query, *args, **kwargs: query,
    )
    monkeypatch.setattr(kt_api, 'select', _fake_select)
    monkeypatch.setattr(kt_api, 'Page', _FakePage)
    monkeypatch.setattr(kt_api, 'PackageOut', _FakePackageOut)


@pytest.mark.parametrize(
    'selected_status, expected_index',
    [('accepted', 0), ('rejected', 1)],
)
def test_list_packages_filters_by_status(
    monkeypatch, selected_status, expected_index
):
    knowledge_object_id, records = _records()
    query = _FakeQuery(records)
    _install_doubles(monkeypatch, query)

    result = kt_api.list_packages(
        knowledge_object_id=knowledge_object_id,
        status=selected_status,
        p=SimpleNamespace(limit=10, offset=0),
        sort=SimpleNamespace(),
        user=SimpleNamespace(id=uuid4()),
        db=_FakeDb(),
    )

    assert result.total == 1
    assert [item.id for item in result.items] == [
        records[expected_index].id
    ]
    assert result.limit == 10
    assert result.offset == 0
    assert len(query.criteria) == 2


def test_list_packages_without_status_returns_all_visible_packages(
    monkeypatch,
):
    knowledge_object_id, records = _records()
    query = _FakeQuery(records)
    _install_doubles(monkeypatch, query)

    result = kt_api.list_packages(
        knowledge_object_id=knowledge_object_id,
        p=SimpleNamespace(limit=10, offset=0),
        sort=SimpleNamespace(),
        user=SimpleNamespace(id=uuid4()),
        db=_FakeDb(),
    )

    assert result.total == len(records)
    assert {item.id for item in result.items} == {
        record.id for record in records
    }
    assert len(query.criteria) == 1
