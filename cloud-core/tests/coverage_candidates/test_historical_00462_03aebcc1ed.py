from fastapi import HTTPException, status
import pytest

from app.api.v1.integrations import list_commerce_mappings_adapter


class _IdentityWithoutCommerceRead:
    def has_scope(self, scope):
        return False


def test_list_commerce_mappings_adapter_rejects_missing_commerce_read_scope():
    identity = _IdentityWithoutCommerceRead()

    with pytest.raises(HTTPException) as exc_info:
        list_commerce_mappings_adapter(
            pagination=object(),
            sort=object(),
            identity=identity,
            db=object(),
        )

    assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
    assert exc_info.value.detail == "Credential lacks required scope: commerce:read"
