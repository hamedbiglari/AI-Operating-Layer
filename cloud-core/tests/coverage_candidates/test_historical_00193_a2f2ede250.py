from uuid import uuid4

import pytest

from app.api.v1.ai_center import list_models
from app.models.ai_center import AIModel, AIProvider
from app.models.organization import Organization
from app.models.user import User
from app.schemas.common import PaginationParams, SortParams


@pytest.fixture
def _reset_signin_throttles():
    """Avoid the root fixture's Redis access because these tests bypass sign-in."""


@pytest.fixture
def model_catalog(db_session):
    owner_org = Organization(name="Model catalog owner", slug=f"catalog-{uuid4().hex}")
    foreign_org = Organization(name="Foreign model catalog", slug=f"catalog-{uuid4().hex}")
    db_session.add_all([owner_org, foreign_org])
    db_session.flush()

    primary = AIProvider(organization_id=owner_org.id, name="Primary", canonical_name="primary")
    secondary = AIProvider(organization_id=owner_org.id, name="Secondary", canonical_name="secondary")
    foreign = AIProvider(organization_id=foreign_org.id, name="Primary", canonical_name="primary")
    db_session.add_all([primary, secondary, foreign])
    db_session.flush()

    rows = {}
    for key, provider, name, capabilities in [
        ("zulu", primary, "Zulu-Orbit", ["text", "vision"]),
        ("beta", primary, "Beta-Orbit", ["text"]),
        ("alpha", primary, "Alpha-Orbit", ["vision"]),
        ("gamma", primary, "Gamma-Comet", ["vision"]),
        ("delta", secondary, "Delta-Orbit", ["vision"]),
        ("epsilon", secondary, "Epsilon-Orbit", ["vision-preview"]),
        ("foreign", foreign, "Alpha-Orbit", ["vision"]),
    ]:
        rows[key] = AIModel(
            organization_id=provider.organization_id,
            provider_id=provider.id,
            name=name,
            capabilities=capabilities,
            modalities=["text"],
        )
    db_session.add_all(rows.values())
    db_session.flush()
    return User(organization_id=owner_org.id), primary.id, foreign.id, rows


@pytest.mark.parametrize(
    ("provider", "capability", "search", "expected_keys"),
    [
        pytest.param(None, None, None, ["alpha", "beta", "delta", "epsilon", "gamma", "zulu"], id="unfiltered"),
        pytest.param("primary", None, None, ["alpha", "beta", "gamma", "zulu"], id="provider"),
        pytest.param(None, "vision", None, ["alpha", "delta", "gamma", "zulu"], id="array-membership"),
        pytest.param(None, None, "oRbIt", ["alpha", "beta", "delta", "epsilon", "zulu"], id="case-insensitive-substring"),
        pytest.param("primary", "vision", "oRbIt", ["alpha", "zulu"], id="intersect-filters"),
        pytest.param("foreign", None, None, [], id="foreign-provider"),
        pytest.param(None, None, "missing-model", [], id="no-search-matches"),
    ],
)
def test_list_models_filters(db_session, model_catalog, provider, capability, search, expected_keys):
    user, primary_id, foreign_id, rows = model_catalog
    provider_ids = {None: None, "primary": primary_id, "foreign": foreign_id}

    page = list_models(
        p=PaginationParams(),
        sort=SortParams(),
        provider_id=provider_ids[provider],
        capability=capability,
        search=search,
        user=user,
        db=db_session,
    )

    assert [(item.id, item.provider_id, item.name, item.capabilities) for item in page.items] == [
        (rows[key].id, rows[key].provider_id, rows[key].name, rows[key].capabilities)
        for key in expected_keys
    ]
    assert (page.total, page.limit, page.offset) == (len(expected_keys), 50, 0)


@pytest.mark.parametrize(("offset", "expected_keys"), [(0, ["alpha"]), (1, ["zulu"]), (2, [])])
def test_list_models_filtered_pagination(db_session, model_catalog, offset, expected_keys):
    user, primary_id, _, rows = model_catalog

    page = list_models(
        p=PaginationParams(limit=1, offset=offset),
        sort=SortParams(),
        provider_id=primary_id,
        capability="vision",
        search="orbit",
        user=user,
        db=db_session,
    )

    assert [item.id for item in page.items] == [rows[key].id for key in expected_keys]
    assert (page.total, page.limit, page.offset) == (2, 1, offset)
