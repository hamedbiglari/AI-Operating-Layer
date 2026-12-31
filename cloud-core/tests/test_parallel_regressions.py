from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from app.api.v1.support import _clean_attachment_name
from app.services.account_backup_service import _safe
from app.services.knowledge_restore_service import _target_graph_state
from app.services import knowledge_web_search_service as search
from app.services import wallet_finance_service as finance


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for cls in (finance.billing.Wallet, finance.WalletReservation, search.KnowledgeWebSearchResult):
            # This local schema stores the matched query list as JSON text.
            from sqlalchemy.dialects.sqlite.base import SQLiteTypeCompiler
            from sqlalchemy.dialects.sqlite import dialect
            class LocalTypes(SQLiteTypeCompiler):
                def visit_JSONB(self, type_, **kw):
                    return "JSON"
            class LocalDialect(dialect):
                type_compiler_cls = LocalTypes
            conn.exec_driver_sql(str(CreateTable(cls.__table__).compile(dialect=LocalDialect())))
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_withdrawal_requires_exact_hold_and_owner(db):
    row = SimpleNamespace(id=uuid4(), organization_id=uuid4(), requested_by_user_id=uuid4(),
                          wallet_id=uuid4(), reservation_id=uuid4(), amount_cents=700, currency="USD")
    wallet = finance.billing.Wallet(id=row.wallet_id, owner_user_id=row.requested_by_user_id,
                                    currency=row.currency, organization_id=row.organization_id)
    hold = finance.WalletReservation(id=row.reservation_id, wallet_id=row.wallet_id,
                                    organization_id=row.organization_id, amount_cents=700, status="held",
                                    idempotency_key=f"finance-withdrawal:{row.id}")
    db.add_all([wallet, hold])
    db.flush()
    assert finance._request_wallet(db, row) is wallet
    assert finance._withdrawal_hold(db, row) is hold
    for field, bad in [("requested_by_user_id", None), ("requested_by_user_id", uuid4()),
                       ("currency", "EUR"), ("organization_id", uuid4())]:
        with pytest.raises(HTTPException) as error:
            finance._request_wallet(db, SimpleNamespace(**{**vars(row), field: bad}))
        assert error.value.status_code == 409
    for field in ("id", "organization_id", "wallet_id", "amount_cents", "reservation_id"):
        with pytest.raises(HTTPException) as error:
            finance._withdrawal_hold(db, SimpleNamespace(**{**vars(row), field: 701 if field == "amount_cents" else uuid4()}))
        assert error.value.status_code == 409
    hold.status = "released"
    db.flush()
    with pytest.raises(HTTPException):
        finance._withdrawal_hold(db, row)


def test_backup_preserves_content_without_nested_credentials():
    assert _safe({"items": [{"apiKey": "a", "Authorization": "b", "accessToken": "c",
                             "Set-Cookie": "d", "privateKey": "e", "title": "keep"}]}) == {"items": [{"title": "keep"}]}


@pytest.mark.parametrize("bad", [None, {}, {"kind": "entity", "record_id": "1", "before": {}}])
def test_restore_rejects_incomplete_history(bad):
    with pytest.raises(HTTPException) as error:
        _target_graph_state([SimpleNamespace(version=1, changes=[bad])], 1)
    assert error.value.status_code == 409


def test_explicit_delete_is_reversible():
    rev = SimpleNamespace(version=1, changes=[dict(kind="entity", record_id="1", before={"name": "a"}, after=None)])
    assert _target_graph_state([rev], 0)[("entity", "1")] == {"name": "a"}
    assert _target_graph_state([rev], 1)[("entity", "1")] is None


def test_attachment_and_url():
    assert _clean_attachment_name("../..") == "attachment"
    assert _clean_attachment_name("folder/report.pdf") == "report.pdf"
    assert search.normalize_url("https://[::1]:443/a?q=1#part") == "https://[::1]/a?q=1"
    assert search.normalize_url("https://[::1]:8443/") == "https://[::1]:8443/"


def test_bulk_selection_is_ranked_across_all_pages(db):
    run = SimpleNamespace(id=uuid4(), organization_id=uuid4())
    model = search.KnowledgeWebSearchResult
    for i in range(1008):
        url = f"https://example.org/{i}"
        db.add(model(run_id=run.id if i else uuid4(), organization_id=run.organization_id,
                     position=i, url=url, normalized_url=url, url_hash=search.url_hash(url)))
    db.commit()
    for count in (1, 17, 83, 246, 931, 1007, None, 37):
        result = search.set_selection(db, run=run, result_ids=[], selected=None,
                                      select_all=True if count is None else None, select_top_n=count)
        expected = count or 1007
        assert result["selected_count"] == expected
        assert db.scalars(select(model.position).where(model.selected).order_by(model.position)).all() == list(range(1, expected+1))
    for invalid in (-1, 0, 1008, 999999):
        with pytest.raises(HTTPException) as error:
            search.set_selection(db, run=run, result_ids=[], selected=None, select_all=None, select_top_n=invalid)
        assert error.value.status_code == 422
        assert search.list_results(db, run=run, limit=1, offset=0)["selected_count"] == 37
    ids = db.scalars(select(model.id).where(model.position.in_([5, 32]))).all()
    assert search.set_selection(db, run=run, result_ids=ids, selected=False, select_all=None)["selected_count"] == 35
    assert search.set_selection(db, run=run, result_ids=[], selected=None, select_all=False)["selected_count"] == 0


def test_arbitrary_rank_count_schema():
    from app.api.v1.knowledge_web_search import ResultSelectionIn
    from pydantic import ValidationError
    assert ResultSelectionIn(select_top_n=82379).select_top_n == 82379
    for value in (0, -2, 1.5, True):
        with pytest.raises(ValidationError):
            ResultSelectionIn(select_top_n=value)
