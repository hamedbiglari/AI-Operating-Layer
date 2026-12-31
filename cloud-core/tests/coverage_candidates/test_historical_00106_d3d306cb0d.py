from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from app.ingestion import benchmark, providers


@dataclass
class Evaluation:
    name: str
    provider: str
    metrics: dict
    notes: list


class StubProvider:
    version = "test-1"

    def __init__(self, *, available=True, reason=None, extract=None):
        self._availability = SimpleNamespace(available=available, reason=reason)
        self._extract = extract
        self.extracted_paths = []

    def availability(self):
        return self._availability

    def extract(self, path):
        self.extracted_paths.append(path)
        return self._extract(path)


def test_run_returns_unavailable_provider_without_extracting(monkeypatch, tmp_path):
    provider = StubProvider(available=False, reason="disabled for test", extract=lambda path: None)
    monkeypatch.setattr(providers, "registry", lambda: {"stub": provider})

    result = benchmark.run("stub", [(tmp_path / "unused.pdf", {})])

    assert result == {
        "provider": "stub",
        "available": False,
        "reason": "disabled for test",
        "documents": [],
    }
    assert provider.extracted_paths == []


def test_run_extracts_cases_and_serializes_evaluated_document(monkeypatch, tmp_path):
    source = tmp_path / "sample.pdf"
    truth = {"blocks": [{"text": "hello world"}]}
    document = object()
    provider = StubProvider(extract=lambda path: document)
    evaluated = Evaluation(source.name, "stub", {"metric": 1.0}, [])
    monkeypatch.setattr(providers, "registry", lambda: {"stub": provider})
    monkeypatch.setattr(benchmark, "evaluate", lambda doc, got_truth, *, name: evaluated)

    result = benchmark.run("stub", [(source, truth)])

    assert result == {
        "provider": "stub",
        "provider_version": "test-1",
        "available": True,
        "documents": [
            {"name": "sample.pdf", "provider": "stub", "metrics": {"metric": 1.0}, "notes": []}
        ],
        "note": "Per-document metrics only. No ranking, and no claim of superiority over any other provider.",
    }
    assert provider.extracted_paths == [source]


def test_run_reports_extraction_exception_and_continues_to_next_case(monkeypatch, tmp_path):
    failed = tmp_path / "bad.pdf"
    succeeding = tmp_path / "good.pdf"

    def extract(path):
        if path == failed:
            raise RuntimeError("could not parse")
        return object()

    provider = StubProvider(extract=extract)
    evaluated = Evaluation(succeeding.name, "stub", {}, [])
    monkeypatch.setattr(providers, "registry", lambda: {"stub": provider})
    monkeypatch.setattr(benchmark, "evaluate", lambda doc, truth, *, name: evaluated)

    result = benchmark.run("stub", [(failed, {}), (succeeding, {})])

    assert result["available"] is True
    assert result["documents"] == [
        {
            "name": "bad.pdf",
            "provider": "stub",
            "metrics": {},
            "notes": ["extraction failed: RuntimeError: could not parse"],
        },
        {"name": "good.pdf", "provider": "stub", "metrics": {}, "notes": []},
    ]
    assert provider.extracted_paths == [failed, succeeding]


def test_run_truncates_long_extraction_exception_note(monkeypatch, tmp_path):
    source = tmp_path / "large-error.pdf"
    provider = StubProvider(extract=lambda path: (_ for _ in ()).throw(ValueError("x" * 400)))
    monkeypatch.setattr(providers, "registry", lambda: {"stub": provider})

    result = benchmark.run("stub", [(source, {})])

    note = result["documents"][0]["notes"][0]
    assert note.startswith("extraction failed: ValueError: ")
    assert len(note) == 300
    assert result["documents"][0]["metrics"] == {}
