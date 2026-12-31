import pytest
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException, status

from app.api.v1 import integrations
from app.models.enums import AdapterScope


class _Response:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _FakeScalars:
    def __init__(self, offer):
        self._offer = offer

    def first(self):
        return self._offer


class _FakeResult:
    def __init__(self, offer):
        self._offer = offer

    def scalars(self):
        return _FakeScalars(self._offer)


class _FakeDb:
    def __init__(self, existing_offer=None):
        self.existing_offer = existing_offer
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        return _FakeResult(self.existing_offer)


@pytest.fixture(autouse=True)
def _response_model(monkeypatch):
    monkeypatch.setattr(integrations, "OfferSyncResponse", _Response)


def _identity(scopes):
    return SimpleNamespace(
        organization_id=uuid4(),
        site_id=uuid4(),
        has_scope=lambda scope: scope in scopes,
    )


def _payload(**overrides):
    data = {
        "price": Decimal("12.50"),
        "currency": "USD",
        "availability": SimpleNamespace(value="in_stock"),
        "stock_quantity": 7,
        "external_id": "wc-42",
        "idempotency_key": "idem-42",
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _install_service(
    monkeypatch,
    *,
    mapping,
    job,
    job_created,
    offer=None,
    apply_error=None,
):
    calls = {
        "get_mapping": [],
        "enqueue_job": [],
        "mark_running": [],
        "apply_offer_sync": [],
        "mark_succeeded": [],
        "mark_failed": [],
    }

    def get_commerce_mapping_or_404(db, mapping_id, organization_id):
        calls["get_mapping"].append((db, mapping_id, organization_id))
        return mapping

    def enqueue_job(db, **kwargs):
        calls["enqueue_job"].append(kwargs)
        return job, job_created

    def mark_running(db, job):
        calls["mark_running"].append(job)

    def apply_offer_sync(db, **kwargs):
        calls["apply_offer_sync"].append(kwargs)
        if apply_error is not None:
            raise apply_error
        return offer

    def mark_succeeded(db, job):
        calls["mark_succeeded"].append(job)

    def mark_failed(db, job, error):
        calls["mark_failed"].append((job, error))

    service = integrations.commerce_sync_service
    monkeypatch.setattr(service, "get_commerce_mapping_or_404", get_commerce_mapping_or_404)
    monkeypatch.setattr(service, "enqueue_job", enqueue_job)
    monkeypatch.setattr(service, "mark_running", mark_running)
    monkeypatch.setattr(service, "apply_offer_sync", apply_offer_sync)
    monkeypatch.setattr(service, "mark_succeeded", mark_succeeded)
    monkeypatch.setattr(service, "mark_failed", mark_failed)
    return calls


def test_sync_offer_requires_commerce_write_scope(monkeypatch):
    identity = _identity(set())
    db = _FakeDb()

    monkeypatch.setattr(
        integrations.commerce_sync_service,
        "get_commerce_mapping_or_404",
        lambda *args, **kwargs: pytest.fail("mapping lookup must not run without scope"),
    )

    with pytest.raises(HTTPException) as exc_info:
        integrations.sync_offer(uuid4(), _payload(), identity=identity, db=db)

    assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_info.value.detail == "Credential lacks required scope: commerce:write"


def test_sync_offer_duplicate_idempotency_returns_existing_offer(monkeypatch):
    identity = _identity({AdapterScope.COMMERCE_WRITE})
    mapping = SimpleNamespace(id=uuid4(), product_id=uuid4())
    job = SimpleNamespace(id=uuid4())
    existing_offer = SimpleNamespace(
        id=uuid4(),
        price=Decimal("9.99"),
        currency="EUR",
        availability="in_stock",
        stock_quantity=3,
    )
    db = _FakeDb(existing_offer=existing_offer)
    calls = _install_service(
        monkeypatch,
        mapping=mapping,
        job=job,
        job_created=False,
        offer=SimpleNamespace(id=uuid4()),
    )

    result = integrations.sync_offer(uuid4(), _payload(), identity=identity, db=db)

    assert result.offer_id == existing_offer.id
    assert result.product_id == mapping.product_id
    assert result.price == 9.99
    assert result.currency == "EUR"
    assert result.availability == "in_stock"
    assert result.stock_quantity == 3
    assert result.job_id == job.id
    assert result.job_created is False
    assert calls["mark_running"] == []
    assert calls["apply_offer_sync"] == []
    assert len(db.statements) == 1


def test_sync_offer_duplicate_idempotency_without_existing_offer_applies_sync(monkeypatch):
    identity = _identity({AdapterScope.COMMERCE_WRITE})
    mapping_id = uuid4()
    mapping = SimpleNamespace(id=mapping_id, product_id=uuid4())
    job = SimpleNamespace(id=uuid4())
    new_offer = SimpleNamespace(
        id=uuid4(),
        price=Decimal("12.50"),
        currency="USD",
        availability="in_stock",
        stock_quantity=7,
    )
    db = _FakeDb(existing_offer=None)
    payload = _payload()
    calls = _install_service(
        monkeypatch,
        mapping=mapping,
        job=job,
        job_created=False,
        offer=new_offer,
    )

    result = integrations.sync_offer(mapping_id, payload, identity=identity, db=db)

    assert result.offer_id == new_offer.id
    assert result.product_id == mapping.product_id
    assert result.job_id == job.id
    assert result.job_created is False
    assert calls["mark_running"] == [job]
    assert calls["mark_succeeded"] == [job]
    assert calls["mark_failed"] == []
    assert calls["apply_offer_sync"][0]["mapping"] is mapping
    assert calls["apply_offer_sync"][0]["price"] == payload.price
    assert calls["apply_offer_sync"][0]["availability"] is payload.availability
    assert calls["enqueue_job"][0]["idempotency_key"] == "idem-42"
    assert calls["enqueue_job"][0]["payload"] == {
        "mapping_id": str(mapping_id),
        "availability": "in_stock",
    }
    assert len(db.statements) == 1


def test_sync_offer_marks_job_failed_when_apply_raises_http_exception(monkeypatch):
    identity = _identity({AdapterScope.COMMERCE_WRITE})
    mapping_id = uuid4()
    mapping = SimpleNamespace(id=mapping_id, product_id=uuid4())
    job = SimpleNamespace(id=uuid4())
    failure = HTTPException(status_code=422, detail="invalid stock")
    db = _FakeDb()
    calls = _install_service(
        monkeypatch,
        mapping=mapping,
        job=job,
        job_created=True,
        apply_error=failure,
    )

    with pytest.raises(HTTPException) as exc_info:
        integrations.sync_offer(mapping_id, _payload(), identity=identity, db=db)

    assert exc_info.value is failure
    assert calls["mark_running"] == [job]
    assert calls["mark_failed"] == [(job, "invalid stock")]
    assert calls["mark_succeeded"] == []


def test_sync_offer_applies_offer_and_marks_job_succeeded(monkeypatch):
    identity = _identity({AdapterScope.COMMERCE_WRITE})
    mapping_id = uuid4()
    mapping = SimpleNamespace(id=mapping_id, product_id=uuid4())
    job = SimpleNamespace(id=uuid4())
    offer = SimpleNamespace(
        id=uuid4(),
        price=Decimal("12.50"),
        currency="USD",
        availability="in_stock",
        stock_quantity=7,
    )
    db = _FakeDb()
    calls = _install_service(
        monkeypatch,
        mapping=mapping,
        job=job,
        job_created=True,
        offer=offer,
    )

    result = integrations.sync_offer(mapping_id, _payload(), identity=identity, db=db)

    assert result.offer_id == offer.id
    assert result.product_id == mapping.product_id
    assert result.price == 12.5
    assert result.currency == "USD"
    assert result.availability == "in_stock"
    assert result.stock_quantity == 7
    assert result.job_id == job.id
    assert result.job_created is True
    assert calls["mark_running"] == [job]
    assert calls["mark_succeeded"] == [job]
    assert calls["mark_failed"] == []
