import pytest

from app.services.memory_center_service import _markdown


@pytest.fixture
def empty_export():
    return {
        'counts': {'working_memory': 0, 'memory_profiles': 0, 'agent_handoffs': 0},
        'organization_id': 'org-1',
        'exported_at': '2026-12-19T00:00:00+00:00',
        'format': 'md',
        'canonical_store': 'PostgreSQL',
        'scope': {},
        'working_memory': [],
        'memory_profiles': [],
        'agent_handoffs': [],
    }


def test_empty_export_renders_sections_and_empty_states(empty_export):
    rendered = _markdown(empty_export)

    assert '# AI Operating Layer — memory export' in rendered
    assert '## Working memory\n\n_No working-memory records in this scope._' in rendered
    assert '## Memory profiles\n\n_No memory profiles in this scope._' in rendered
    assert '## Agent handoffs\n\n_No agent handoffs in this scope._' in rendered
    assert '**Records**: 0 working memory · 0 memory profiles · 0 agent handoffs' in rendered
    assert '> No credential, API key or secret is included in this export.' in rendered
    assert '- **Scope**:' not in rendered
    assert rendered.endswith('\n')


def test_scope_is_rendered_verbatim_when_present(empty_export):
    empty_export['scope'] = {'job|key': 'job\nnext', 'kind': 'profile'}

    rendered = _markdown(empty_export)

    assert '- **Scope**: job|key = `job\nnext`, kind = `profile`' in rendered


def test_working_memory_record_fields_escape_pipes_and_collapse_newlines(empty_export):
    empty_export['working_memory'] = [
        {
            'kind': 'note|kind',
            'job_key': 'job\none',
            'version': 1,
            'content': {'key|name': 'first\nsecond'},
        }
    ]

    rendered = _markdown(empty_export)

    assert r'### note\|kind · `job one` · v1' in rendered
    assert r'- **key\|name**: first second' in rendered


def test_working_memory_includes_available_provenance_and_nested_values(empty_export):
    empty_export['working_memory'] = [
        {
            'kind': 'finding',
            'job_key': 'job|one',
            'version': 2,
            'id': 'record-1',
            'created_at': '2026-12-18T12:00:00Z',
            'knowledge_object_id': 'ko-1',
            'created_by': 'user-1',
            'provenance': 'source-a',
            'source': 'upload-a',
            'checksum': 'abc123',
            'content': {
                'nested|key': {'answer': 'yes'},
                'empty': None,
                'items': ['one|two', {'detail': 'value'}],
            },
        }
    ]

    rendered = _markdown(empty_export)

    assert r'### finding · `job\|one` · v2' in rendered
    assert '- **Knowledge object**: ko-1' in rendered
    assert '- **Produced by**: user-1' in rendered
    assert '- **Provenance**: source-a' in rendered
    assert '- **Source**: upload-a' in rendered
    assert '- **Checksum**: abc123' in rendered
    assert r'- **nested\|key**' in rendered
    assert '- **empty**: _empty_' in rendered
    assert r'- one\|two' in rendered
    assert '- **detail**: value' in rendered


def test_long_and_multiline_content_strings_are_fenced(empty_export):
    long_text = 'x' * 301
    multiline = 'first line\nsecond line'
    empty_export['working_memory'] = [
        {'kind': 'note', 'job_key': 'long', 'version': 1, 'content': long_text},
        {'kind': 'note', 'job_key': 'multi', 'version': 1, 'content': multiline},
    ]

    rendered = _markdown(empty_export)

    assert f'**Content**\n\n```text\n{long_text}\n```' in rendered
    assert '**Content**\n\n```text\nfirst line\nsecond line\n```' in rendered


def test_nested_long_scalar_strings_remain_inline(empty_export):
    long_text = 'x' * 301
    empty_export['working_memory'] = [
        {
            'kind': 'note',
            'job_key': 'job',
            'version': 1,
            'content': {'long': long_text},
        }
    ]

    rendered = _markdown(empty_export)

    assert f'- **long**: {long_text}' in rendered
    assert '```text' not in rendered


@pytest.mark.parametrize(
    ('section', 'records', 'expected'),
    [
        ('memory_profiles', [{'name': 'profile', 'settings': {'enabled': True}}], '### profile'),
        ('agent_handoffs', [{'id': 'handoff-1', 'payload': ['step']}], '### `handoff-1`'),
    ],
)
def test_profiles_and_handoffs_render_record_content(empty_export, section, records, expected):
    empty_export[section] = records

    rendered = _markdown(empty_export)

    assert expected in rendered
    if section == 'memory_profiles':
        assert '- **settings**' in rendered
        assert '  - **enabled**: True' in rendered
        assert '_No memory profiles in this scope._' not in rendered
    else:
        assert '- **payload**' in rendered
        assert '  - step' in rendered
        assert '_No agent handoffs in this scope._' not in rendered


def test_missing_optional_values_and_empty_content_use_fallbacks(empty_export):
    empty_export['working_memory'] = [{'content': None}]
    empty_export['memory_profiles'] = [{'id': 'profile-id'}]
    empty_export['agent_handoffs'] = [{}]

    rendered = _markdown(empty_export)

    assert '### record · `None` · vNone' in rendered
    assert '- **Record id**: `None`' in rendered
    assert '- **Created**: None' in rendered
    assert '**Content**\n\n- None' in rendered
    assert '### profile-id' in rendered
    assert '- **id**: profile-id' in rendered
    assert '### `None`' in rendered


@pytest.mark.parametrize('content', [{}, []])
def test_empty_container_content_uses_empty_fallback(empty_export, content):
    empty_export['working_memory'] = [
        {'kind': 'note', 'job_key': 'job', 'version': 1, 'content': content}
    ]

    rendered = _markdown(empty_export)

    assert '**Content**\n\n- _empty_' in rendered