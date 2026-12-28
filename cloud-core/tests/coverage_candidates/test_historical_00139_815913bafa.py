from uuid import UUID

import pytest

from app.models.enums import EvidenceDirectness, EvidenceStatus
from app.models.evidence import Evidence
from app.models.research_federation import (
    ResearchHit,
    ResearchProviderRun,
    ResearchQuery,
    ResearchQuestion,
)
from app.models.source import Source
from app.services import federated_research_service as service


@pytest.fixture
def graph_records(db_session, register_org):
    org = register_org()
    organization_id = UUID(org['organization']['id'])
    actor = UUID(org['user']['id'])

    def seed(*, species, outcome, species_route, species_about, species_tested):
        query_text = 'Manna'
        project_id, task = service._project_and_task(
            db_session, organization_id, actor, 'Evidence graph regression',
            'Trace reviewed findings to the entities studied', query_text,
        )
        question = ResearchQuestion(
            organization_id=organization_id,
            research_project_id=project_id,
            question_text='What does the reviewed literature say about Manna?',
            subject='Manna',
            compounds=['Mannitol', 'Fructose'],
            related_species=species,
            outcome=outcome,
        )
        source = Source(
            organization_id=organization_id,
            source_type='scientific_paper',
            title='Comparative study of Manna and related materials',
            content_access='abstract_only',
        )
        db_session.add_all([question, source])
        db_session.flush()
        query = ResearchQuery(
            organization_id=organization_id,
            research_task_id=task.id,
            research_question_id=question.id,
            mode='agent',
            route='direct_subject',
            query_text=query_text,
        )
        db_session.add(query)
        db_session.flush()
        run = ResearchProviderRun(
            organization_id=organization_id,
            research_query_id=query.id,
            provider='local-fixture',
            status='ok',
            result_count=1,
        )
        db_session.add(run)
        db_session.flush()
        db_session.add(ResearchHit(
            organization_id=organization_id,
            provider_run_id=run.id,
            source_id=source.id,
            rank=1,
        ))

        def finding(route, about, tested, *, direct=False, verified=True):
            return Evidence(
                organization_id=organization_id,
                source_id=source.id,
                evidence_route=route,
                evidence_about=about,
                subject_tested=tested,
                basis='abstract',
                summary=f'Finding from the {route} comparison arm.',
                directness=EvidenceDirectness.DIRECT if direct else EvidenceDirectness.INDIRECT,
                status=EvidenceStatus.VERIFIED if verified else EvidenceStatus.DRAFT,
                human_reviewed=verified,
            )

        findings = {
            'species': finding(species_route, species_about, species_tested),
            'formulation': finding('indirect_formulation', 'Manna syrup', 'Manna syrup'),
            'compound': finding('compound_human', 'FRUCTOSE', 'Fructose'),
            'direct': finding('direct_subject', 'Manna', 'Manna', direct=True),
            'composition': finding('co_occurrence', 'Manna contains MANNITOL', None),
            'draft': finding('co_occurrence', 'Manna contains Fructose', None, verified=False),
        }
        db_session.add_all(findings.values())
        db_session.flush()
        return organization_id, question, source, findings

    return seed


@pytest.mark.parametrize(
    'species,outcome,species_route,species_about,species_tested,species_origin',
    [
        pytest.param(
            ['Astragalus', 'Fraxinus'], 'response', 'indirect_analogous_species',
            'FRAXINUS extract', 'Fraxinus extract', 'species:Fraxinus',
            id='case-insensitive-match-prefers-second-species',
        ),
        pytest.param(
            ['Astragalus', 'Fraxinus'], None, 'indirect_taxonomic',
            None, 'unlisted species', 'species:Astragalus',
            id='unmatched-species-uses-first-related-species-without-outcome',
        ),
        pytest.param(
            [], None, 'indirect_taxonomic', 'unlisted species', None, 'subject:Manna',
            id='no-related-species-uses-subject-and-stays-indirect',
        ),
    ],
)
def test_evidence_graph_preserves_the_entities_and_directness_of_reviewed_findings(
    db_session, graph_records, species, outcome, species_route, species_about,
    species_tested, species_origin,
):
    organization_id, question, source, findings = graph_records(
        species=species, outcome=outcome, species_route=species_route,
        species_about=species_about, species_tested=species_tested,
    )

    graph = service.evidence_graph(
        db_session, organization_id=organization_id, question_id=question.id,
    )

    assert graph['research_question_id'] == str(question.id)
    assert graph['related_species'] == species
    assert graph['outcome'] == outcome
    study_id = f'study:{source.id}'
    assert [node for node in graph['nodes'] if node['type'] == 'study'] == [{
        'id': study_id,
        'type': 'study',
        'label': source.title,
        'content_access': 'abstract_only',
        'full_text_read': False,
    }]
    assert {node['id'] for node in graph['nodes'] if node['type'] == 'species'} == {
        f'species:{name}' for name in species
    }

    study_edges = [edge for edge in graph['edges'] if edge['label'] == 'studied_in']
    expected_findings = [
        (findings['species'], species_origin, 'indirect'),
        (findings['formulation'], 'subject:Manna', 'indirect'),
        (findings['compound'], 'compound:Fructose', 'indirect'),
        (findings['direct'], 'subject:Manna', 'direct'),
        (findings['composition'], 'subject:Manna', 'indirect'),
    ]
    assert len(study_edges) == len(expected_findings)
    assert {edge['evidence_id']: edge for edge in study_edges} == {
        str(finding.id): {
            'from': origin,
            'to': study_id,
            'label': 'studied_in',
            'route': finding.evidence_route,
            'directness': directness,
            'about': finding.evidence_about,
            'tested': finding.subject_tested,
            'basis': 'abstract',
            'evidence_id': str(finding.id),
        }
        for finding, origin, directness in expected_findings
    }
    assert graph['direct_paths_to_subject'] == 1

    contains = {edge['to']: edge for edge in graph['edges'] if edge['label'] == 'contains'}
    assert set(contains) == {'compound:Mannitol', 'compound:Fructose'}
    assert contains['compound:Mannitol']['from'] == 'subject:Manna'
    assert contains['compound:Mannitol']['documented'] is True
    assert contains['compound:Mannitol']['evidence_ids'] == [str(findings['composition'].id)]
    assert contains['compound:Fructose']['documented'] is False
    assert contains['compound:Fructose']['evidence_ids'] == []

    outcome_nodes = [node for node in graph['nodes'] if node['type'] == 'outcome']
    report_edges = [edge for edge in graph['edges'] if edge['label'] == 'reports_outcome']
    if outcome is None:
        assert outcome_nodes == []
        assert report_edges == []
    else:
        outcome_id = f'outcome:{outcome}'
        assert outcome_nodes == [{'id': outcome_id, 'type': 'outcome', 'label': outcome}]
        assert len(report_edges) == len(expected_findings)
        assert {edge['evidence_id']: edge for edge in report_edges} == {
            str(finding.id): {
                'from': study_id,
                'to': outcome_id,
                'label': 'reports_outcome',
                'directness': directness,
                'evidence_id': str(finding.id),
            }
            for finding, _, directness in expected_findings
        }
