from types import SimpleNamespace

import pytest
from fastapi import HTTPException, status

from app.api.v1 import integrations
from app.models.enums import AdapterScope


class _DeniedIdentity:
    def __init__(self):
        self.requested_scopes = []

    def has_scope(self, scope):
        self.requested_scopes.append(scope)
        return False


def test_list_mappings_adapter_denies_credential_without_mappings_read_scope():
    identity = _DeniedIdentity()

    with pytest.raises(HTTPException) as exc_info:
        integrations.list_mappings_adapter(
            object_type=None,
            pagination=SimpleNamespace(limit=25, offset=0),
            sort=SimpleNamespace(),
            identity=identity,
            db=object(),
        )

    assert identity.requested_scopes == [AdapterScope.MAPPINGS_READ]
    assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_info.value.detail == (
        "Credential lacks required scope: mappings:read"
    )
