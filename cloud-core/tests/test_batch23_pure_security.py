"""Batch 23 targeted behavioral coverage for pure security/prompt-safety paths."""
from app.ai import prompt_safety as ps
from app.ai.pricing import ConfiguredPricing
from app.security.machine_identity import _parse_token


def test_hidden_character_count_is_summed() -> None:
    sanitized = ps.sanitize("a\u200bb\u200b")
    assert sanitized.hidden_characters == 2


def test_assessment_as_dict_keeps_risk_signals_and_hidden_counts() -> None:
    assessment = ps.Assessment(risk="high", signals=[{"category": "x"}], hidden_characters={"zero_width": 2})
    assert assessment.as_dict() == {
        "risk": "high",
        "signals": [{"category": "x"}],
        "hidden_characters": {"zero_width": 2},
    }


def test_outbound_accepts_none() -> None:
    assert ps.outbound(None) is None


def test_check_output_records_hidden_characters_in_output() -> None:
    result = ps.check_output("answer\u200b", canary=None)
    assert any(item["category"] == "hidden_characters_in_output" for item in result.findings)


def test_empty_pricing_is_unknown_not_zero() -> None:
    assert ConfiguredPricing("").price("anthropic", "model") is None


def test_machine_token_parser_rejects_malformed_prefixed_tokens() -> None:
    assert _parse_token("aiol_") is None
    assert _parse_token("aiol__secret") is None


def test_sanitize_accepts_none() -> None:
    assert ps.sanitize(None).text == ""


def test_require_scope_returns_403_when_scope_is_missing() -> None:
    import uuid

    import pytest
    from fastapi import HTTPException

    from app.models.enums import AdapterScope
    from app.security.machine_identity import MachineIdentity, require_scope

    identity = MachineIdentity(
        installation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        site_id=None,
        credential_id=uuid.uuid4(),
        adapter_type="wordpress",
        scopes=frozenset({AdapterScope.MAPPINGS_READ}),
    )
    dependency = require_scope(AdapterScope.MAPPINGS_WRITE)
    with pytest.raises(HTTPException) as exc_info:
        dependency(identity=identity)
    assert exc_info.value.status_code == 403


def test_require_scope_returns_identity_when_scope_is_present() -> None:
    import uuid

    from app.models.enums import AdapterScope
    from app.security.machine_identity import MachineIdentity, require_scope

    identity = MachineIdentity(
        installation_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        site_id=None,
        credential_id=uuid.uuid4(),
        adapter_type="wordpress",
        scopes=frozenset({AdapterScope.MAPPINGS_READ}),
    )
    dependency = require_scope(AdapterScope.MAPPINGS_READ)
    assert dependency(identity=identity) is identity


def test_strip_active_content_removes_hidden_images_and_html_but_keeps_urls() -> None:
    output = ps.strip_active_content("a\u200b ![img](https://x/y) <script>bad()</script> https://keep.example")
    assert "\u200b" not in output
    assert "[image removed]" in output
    assert "script" not in output
    assert "https://keep.example" in output
