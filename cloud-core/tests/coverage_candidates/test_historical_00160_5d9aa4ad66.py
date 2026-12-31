from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.audit_log import AuditLog
from app.models.commerce_mapping import CommerceMapping
from app.models.enums import CommerceSyncStatus, OfferAvailability, SyncJobStatus, SyncJobType
from app.models.offer import Offer
from app.models.organization import Organization
from app.models.product import Product
from app.models.site import Site
from app.models.sync_job import SyncJob
from app.services.commerce_sync_service import (
    apply_offer_sync,
    enqueue_job,
    list_commerce_mappings,
    list_jobs,
    upsert_commerce_mapping,
)


@pytest.fixture
def catalog(db_session):
    def create():
        slug = f'commerce-{uuid4().hex}'
        organization = Organization(name='Test merchant', slug=slug)
        db_session.add(organization)
        db_session.flush()
        site = Site(organization_id=organization.id, name='Shop', domain=f'{slug}.test')
        product = Product(organization_id=organization.id, name='Core product', slug=slug)
        db_session.add_all([site, product])
        db_session.commit()
        return organization.id, site.id, product.id

    return create


@pytest.fixture
def mapping_args(catalog):
    organization_id, site_id, product_id = catalog()
    return dict(
        organization_id=organization_id,
        site_id=site_id,
        installation_id=None,
        product_id=product_id,
        woo_product_id=101,
        woo_variation_id=None,
        sku='ORIGINAL',
        actor_user_id=None,
    )


def audit_actions(db, resource_id):
    return sorted(db.scalars(select(AuditLog.action).where(AuditLog.resource_id == resource_id)))


def test_mapping_replay_refreshes_existing_row(db_session, mapping_args):
    mapping, created = upsert_commerce_mapping(db_session, **mapping_args)
    assert created is True
    mapping_id = mapping.id
    stale_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    mapping.sync_status = CommerceSyncStatus.FAILED
    mapping.last_error = 'Previous sync failed'
    mapping.last_synced_at = stale_time
    db_session.commit()

    updated, created = upsert_commerce_mapping(db_session, **{**mapping_args, 'sku': 'UPDATED'})
    assert created is False
    assert updated.id == mapping_id
    assert updated.product_id == mapping_args['product_id']
    assert updated.sku == 'UPDATED'
    assert updated.sync_status == CommerceSyncStatus.SYNCED
    assert updated.last_error is None
    assert updated.last_synced_at > stale_time

    replay, created = upsert_commerce_mapping(db_session, **{**mapping_args, 'sku': None})
    assert created is False
    assert replay.id == mapping_id
    assert replay.sku == 'UPDATED'
    assert audit_actions(db_session, mapping_id) == ['commerce_mapping.created']


def test_mapping_conflicts_preserve_original_identity(db_session, mapping_args):
    mapping, _ = upsert_commerce_mapping(db_session, **mapping_args)
    mapping_id = mapping.id
    other = Product(organization_id=mapping_args['organization_id'], name='Other', slug='other')
    db_session.add(other)
    db_session.commit()

    with pytest.raises(HTTPException) as repoint:
        upsert_commerce_mapping(db_session, **{**mapping_args, 'product_id': other.id})
    assert repoint.value.status_code == 409
    assert 'different AI Core product' in repoint.value.detail

    with pytest.raises(HTTPException) as duplicate:
        upsert_commerce_mapping(db_session, **{**mapping_args, 'woo_product_id': 202})
    assert duplicate.value.status_code == 409
    assert duplicate.value.detail == 'This WooCommerce product is already mapped on this site.'

    rows = db_session.scalars(select(CommerceMapping).where(
        CommerceMapping.organization_id == mapping_args['organization_id'],
    )).all()
    assert [(row.id, row.product_id, row.woo_product_id) for row in rows] == [
        (mapping_id, mapping_args['product_id'], 101),
    ]
    assert audit_actions(db_session, mapping_id) == ['commerce_mapping.created']


def test_mapping_list_filters_by_site_and_status_before_paginating(db_session, mapping_args, catalog):
    organization_id = mapping_args['organization_id']
    other_site = Site(organization_id=organization_id, name='Second shop', domain=f'{uuid4().hex}.test')
    db_session.add(other_site)
    db_session.commit()
    other_org, other_site_id, other_product = catalog()
    older, _ = upsert_commerce_mapping(db_session, **mapping_args)
    newer, _ = upsert_commerce_mapping(db_session, **{**mapping_args, 'woo_variation_id': 1})
    synced, _ = upsert_commerce_mapping(db_session, **{**mapping_args, 'woo_variation_id': 2})
    offsite, _ = upsert_commerce_mapping(db_session, **{**mapping_args, 'site_id': other_site.id})
    foreign, _ = upsert_commerce_mapping(db_session, **{
        **mapping_args, 'organization_id': other_org, 'site_id': other_site_id,
        'product_id': other_product,
    })
    base_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    for index, row in enumerate((older, newer, synced, offsite, foreign)):
        row.created_at = base_time + timedelta(days=index)
    for row in (older, newer, offsite, foreign):
        row.sync_status = CommerceSyncStatus.FAILED
    db_session.commit()

    filters = dict(organization_id=organization_id, site_id=mapping_args['site_id'],
                   sync_status=CommerceSyncStatus.FAILED, limit=1)
    for offset, expected in enumerate(([newer.id], [older.id], [])):
        rows, total = list_commerce_mappings(db_session, offset=offset, **filters)
        assert total == 2
        assert [row.id for row in rows] == expected

    rows, total = list_commerce_mappings(
        db_session, organization_id=organization_id, site_id=None, sync_status=None, limit=10, offset=0,
    )
    assert total == 4
    assert [row.id for row in rows] == [offsite.id, synced.id, newer.id, older.id]


def test_offer_sync_updates_same_offer_and_clears_mapping_error(db_session, mapping_args):
    mapping, _ = upsert_commerce_mapping(db_session, **mapping_args)
    product = db_session.get(Product, mapping_args['product_id'])
    core_identity = (product.name, product.slug, product.status)
    offer = apply_offer_sync(
        db_session, mapping=mapping, price=None, currency=None,
        availability=OfferAvailability.IN_STOCK, stock_quantity=None, external_id=None, actor_user_id=None,
    )
    offer_id = offer.id
    assert offer.external_id == 'woo:101'
    assert offer.price is None
    assert offer.stock_quantity is None

    stale_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    mapping.sync_status = CommerceSyncStatus.STALE
    mapping.last_synced_at = stale_time
    mapping.last_error = 'Awaiting refresh'
    db_session.commit()

    updated = apply_offer_sync(
        db_session, mapping=mapping, price=0, currency='USD',
        availability=OfferAvailability.OUT_OF_STOCK, stock_quantity=0,
        external_id='woo:101', actor_user_id=None,
    )
    assert (updated.id, updated.organization_id, updated.product_id) == (
        offer_id, mapping_args['organization_id'], mapping_args['product_id'],
    )
    assert (updated.price, updated.currency, updated.availability, updated.stock_quantity) == (
        Decimal('0.00'), 'USD', OfferAvailability.OUT_OF_STOCK, 0,
    )
    db_session.refresh(mapping)
    assert mapping.sync_status == CommerceSyncStatus.SYNCED
    assert mapping.last_error is None
    assert mapping.last_synced_at > stale_time
    db_session.refresh(product)
    assert (product.name, product.slug, product.status) == core_identity
    assert db_session.scalars(select(Offer.id).where(Offer.product_id == product.id)).all() == [offer_id]
    assert audit_actions(db_session, offer_id) == ['commerce_offer.created', 'commerce_offer.synced']


@pytest.mark.parametrize(('price', 'quantity'), [(-0.01, 0), (0, -1)])
def test_offer_constraint_failure_rolls_back_update(db_session, mapping_args, price, quantity):
    mapping, _ = upsert_commerce_mapping(db_session, **mapping_args)
    offer = apply_offer_sync(
        db_session, mapping=mapping, price=12.50, currency='USD', availability=OfferAvailability.IN_STOCK,
        stock_quantity=3, external_id='merchant-offer', actor_user_id=None,
    )
    offer_id = offer.id
    mapping_id = mapping.id
    stale_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    mapping.sync_status = CommerceSyncStatus.FAILED
    mapping.last_error = 'Previous error'
    mapping.last_synced_at = stale_time
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        apply_offer_sync(
            db_session, mapping=mapping, price=price, currency='EUR',
            availability=OfferAvailability.OUT_OF_STOCK, stock_quantity=quantity,
            external_id='merchant-offer', actor_user_id=None,
        )
    assert exc.value.status_code == 422
    assert exc.value.detail == 'Offer rejected by a database constraint: IntegrityError'
    persisted_offer = db_session.get(Offer, offer_id, populate_existing=True)
    assert (persisted_offer.price, persisted_offer.currency, persisted_offer.stock_quantity) == (
        Decimal('12.50'), 'USD', 3,
    )
    assert persisted_offer.availability == OfferAvailability.IN_STOCK
    persisted_mapping = db_session.get(CommerceMapping, mapping_id, populate_existing=True)
    assert persisted_mapping.sync_status == CommerceSyncStatus.FAILED
    assert persisted_mapping.last_error == 'Previous error'
    assert persisted_mapping.last_synced_at == stale_time
    assert audit_actions(db_session, offer_id) == ['commerce_offer.created']


def job_args(organization_id, key):
    return dict(organization_id=organization_id, site_id=None, job_type=SyncJobType.COMMERCE_OFFER_SYNC,
                payload={'woo_product_id': 101}, idempotency_key=key, actor_user_id=None)


@pytest.mark.parametrize('key', ['delivery-101', ''])
def test_enqueue_replay_preserves_first_job(db_session, catalog, key):
    organization_id, _, _ = catalog()
    args = job_args(organization_id, key)
    first, created = enqueue_job(db_session, **args)
    assert created is True
    assert first.status == SyncJobStatus.QUEUED
    assert first.attempts == 0
    first_id = first.id

    replay, created = enqueue_job(db_session, **{**args, 'payload': {'woo_product_id': 202}})
    assert created is False
    assert replay.id == first_id
    assert replay.idempotency_key == key
    assert replay.payload == {'woo_product_id': 101}
    assert db_session.scalars(select(SyncJob.id).where(SyncJob.organization_id == organization_id)).all() == [
        first_id,
    ]
    assert audit_actions(db_session, first_id) == ['sync_job.enqueued']


def test_enqueue_rejects_foreign_site_and_allows_retry(db_session, catalog):
    organization_id, site_id, _ = catalog()
    _, foreign_site_id, _ = catalog()
    args = job_args(organization_id, 'retry-after-invalid-site')

    with pytest.raises(IntegrityError):
        enqueue_job(db_session, **{**args, 'site_id': foreign_site_id})
    assert db_session.scalars(select(SyncJob.id).where(SyncJob.organization_id == organization_id)).all() == []

    job, created = enqueue_job(db_session, **{**args, 'site_id': site_id})
    assert created is True
    assert (job.site_id, job.organization_id, job.status) == (site_id, organization_id, SyncJobStatus.QUEUED)
    assert audit_actions(db_session, job.id) == ['sync_job.enqueued']


def test_job_list_combines_filters_before_counting_and_paginating(db_session, catalog):
    organization_id, _, _ = catalog()
    foreign_org_id, _, _ = catalog()
    older, _ = enqueue_job(db_session, **job_args(organization_id, None))
    newer, _ = enqueue_job(db_session, **job_args(organization_id, None))
    wrong_status, _ = enqueue_job(db_session, **job_args(organization_id, 'delivery-101'))
    wrong_type, _ = enqueue_job(db_session, **{
        **job_args(organization_id, None), 'job_type': SyncJobType.COMMERCE_PRODUCT_SYNC,
    })
    foreign, created = enqueue_job(db_session, **job_args(foreign_org_id, 'delivery-101'))
    assert created is True
    assert foreign.id != wrong_status.id
    wrong_status.status = SyncJobStatus.SUCCEEDED
    base_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    for index, row in enumerate((older, newer, wrong_status, wrong_type, foreign)):
        row.created_at = base_time + timedelta(days=index)
    db_session.commit()

    filters = dict(organization_id=organization_id, user_id=uuid4(), status=SyncJobStatus.QUEUED,
                   job_type=SyncJobType.COMMERCE_OFFER_SYNC, limit=1)
    for offset, expected in enumerate(([newer.id], [older.id], [])):
        rows, total = list_jobs(db_session, offset=offset, **filters)
        assert total == 2
        assert [row.id for row in rows] == expected

    rows, total = list_jobs(
        db_session, organization_id=organization_id, user_id=uuid4(), status=None, job_type=None, limit=10, offset=0,
    )
    assert total == 4
    assert [row.id for row in rows] == [wrong_type.id, wrong_status.id, newer.id, older.id]
