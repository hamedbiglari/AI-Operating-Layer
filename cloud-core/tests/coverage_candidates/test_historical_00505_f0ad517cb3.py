import uuid

from sqlalchemy.orm import Session

from app.contracts.commerce import get_offers_for_products


def test_get_offers_for_products_with_empty_product_ids_returns_empty_mapping(
    db_session: Session,
) -> None:
    organization_id = uuid.uuid4()

    result = get_offers_for_products(
        db_session,
        product_ids=[],
        organization_id=organization_id,
    )

    assert result == {}
    assert isinstance(result, dict)
