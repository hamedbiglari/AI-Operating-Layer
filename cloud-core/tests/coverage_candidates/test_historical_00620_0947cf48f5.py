from app.services.knowledge_graph_version_service import snapshot_conflict


def test_snapshot_conflict_returns_none_for_missing_row():
    assert snapshot_conflict(None) is None
