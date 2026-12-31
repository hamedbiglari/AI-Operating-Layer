import pytest

from app.models.enums import AdapterScope
from app.models.installation import InstallationCredential


@pytest.mark.parametrize(
    ("scopes", "expected"),
    [
        (["mappings:read", "catalog:read"], {AdapterScope.MAPPINGS_READ, AdapterScope.CATALOG_READ}),
        (["mappings:read", "mappings:read"], {AdapterScope.MAPPINGS_READ}),
        (["legacy:removed", "catalog:read"], {AdapterScope.CATALOG_READ}),
        (["legacy:removed"], set()),
        ([], set()),
        (None, set()),
    ],
)
def test_granted_scopes_returns_distinct_recognized_scopes_and_ignores_unknowns(scopes, expected):
    credential = InstallationCredential(scopes=scopes)

    assert credential.granted_scopes == expected
