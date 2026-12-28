"""Regression tests for upsert_commerce_mapping site-binding validation."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, status

from app.api.v1.integrations import upsert_commerce_mapping
from app.models.enums import AdapterScope
from app.schemas.integration import CommerceMappingUpsert


def _machine_identity(*, site_id, scopes):
    return SimpleNamespace(
        organization_id=uuid4(),
        installation_id=uuid4(),
        site_id=site_id,
        has_scope=lambda requested: requested in scopes,
    )


def _payload():
    return CommerceMappingUpsert.model_construct(
        product_id=uuid4(),
        woo_product_id="woo-1001",
        woo_variation_id=None,
        sku="SKU-1001",
    )


def test_upsert_commerce_mapping_rejects_installation_without_site():
    identity = _machine_identity(
        site_id=None,
        scopes={AdapterScope.COMMERCE_WRITE},
    )

    with pytest.raises(HTTPException) as exc_info:
        upsert_commerce_mapping(
            payload=_payload(),
            identity=identity,
            db=object(),
        )

    assert exc_info.value.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert exc_info.value.detail == (
        "This installation is not bound to a site; commerce mappings require a "
        "site-scoped installation."
    )


def test_upsert_commerce_mapping_checks_scope_before_site_binding():
    identity = _machine_identity(
        site_id=None,
        scopes=set(),
    )

    with pytest.raises(HTTPException) as exc_info:
        upsert_commerce_mapping(
            payload=_payload(),
            identity=identity,
            db=object(),
        )

    assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_info.value.detail == "Credential lacks required scope: commerce:write"
