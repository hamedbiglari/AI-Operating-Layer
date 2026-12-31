"""Current contracts for unavailable vision and canonical provider origins."""

import pytest

from app.ingestion.providers.vision import FigureInterpretation, VisionInterpretationProvider
from app.integrations.llm.endpoints import ProviderEndpoint, validated_provider_root


def test_vision_provider_explicitly_reports_unavailability_and_fails_closed():
    provider = VisionInterpretationProvider()
    availability = provider.availability()
    assert availability.available is False
    assert "text-only" in availability.reason
    with pytest.raises(NotImplementedError, match="not built"):
        provider.interpret_figure(b"\x89PNG\r\n", caption="Sample")


def test_vision_interpretation_carries_all_declared_provenance_fields():
    interpretation = FigureInterpretation(
        labels=["axes"], chart_type="bar", axes={"x": "time"}, legend=None,
        data_points=[{"time": 1}], description="One bar", model="vision-test",
        model_version="test-version", confidence=0.9,
    )
    assert interpretation.labels == ["axes"]
    assert interpretation.model_version == "test-version"


@pytest.mark.parametrize("url", ["https://api.x.ai:bad/v1", "https://api.x.ai:99999/v1"])
def test_malformed_provider_ports_fail_closed(url):
    assert validated_provider_root(url, ProviderEndpoint("api.x.ai", "/v1")) is None
