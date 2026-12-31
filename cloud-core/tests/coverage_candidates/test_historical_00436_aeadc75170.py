from importlib import import_module
from uuid import UUID

import pytest
from fastapi import HTTPException


@pytest.fixture
def ai_center(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    return import_module('app.api.v1.ai_center')


@pytest.mark.parametrize('url', [None, '', 'https://provider.example/v1', 'HTTPS://provider.example/v1'])
def test_url_ok_accepts_optional_values_and_case_insensitive_https(ai_center, url):
    assert ai_center._url_ok(url) is None


@pytest.mark.parametrize('url', ['http://provider.example', '//provider.example', ' https://provider.example'])
def test_url_ok_rejects_nonempty_values_without_https_prefix(ai_center, url):
    with pytest.raises(HTTPException) as exc:
        ai_center._url_ok(url)

    assert exc.value.status_code == 422
    assert exc.value.detail == 'Provider URLs must be https:// (they are stored, never fetched by this call)'


def make_steps(ai_center, stages):
    return [
        ai_center.StepIn(account_id=UUID(int=1), model=f'model-{position}', stage=stage)
        for position, stage in enumerate(stages, start=1)
    ]


@pytest.mark.parametrize(
    ('mode', 'stages'),
    [
        ('manual_single', [None]),
        ('manual_chain', [None, None]),
        ('manual_chain', [None] * 50),
        ('stage_manual', ['research', 'draft']),
    ],
)
def test_validate_policy_accepts_valid_step_shapes(ai_center, mode, stages):
    assert ai_center._validate_policy(mode, make_steps(ai_center, stages)) is None


@pytest.mark.parametrize(
    ('mode', 'stages', 'detail'),
    [
        ('manual_single', [], 'a routing policy needs at least one step'),
        ('manual_chain', [None] * 51, 'a routing policy takes at most 50 steps'),
        ('manual_single', [None, None], 'manual_single takes exactly one step'),
        ('stage_manual', ['research', None], 'stage_manual requires a stage on every step'),
    ],
)
def test_validate_policy_rejects_invalid_step_shapes(ai_center, mode, stages, detail):
    with pytest.raises(HTTPException) as exc:
        ai_center._validate_policy(mode, make_steps(ai_center, stages))

    assert exc.value.status_code == 422
    assert exc.value.detail == detail
