import pytest

from app.integrations.research.scholarly import ScholarlyRecord
from app.services.federated_research_service import _acquisition_paths, canonical_title


@pytest.mark.parametrize('title', [None, ''], ids=['missing-title', 'empty-title'])
def test_acquisition_paths_omit_title_searches_without_a_title(title):
    record = ScholarlyRecord(
        provider='pubmed', external_id='12345', title=title, pmid='12345'
    )

    assert _acquisition_paths(record, None) == {
        'pubmed': 'https://pubmed.ncbi.nlm.nih.gov/12345/',
        'europepmc': 'https://europepmc.org/article/MED/12345',
        'open_access': [],
    }


def test_acquisition_paths_merge_locators_and_preserve_existing_metadata():
    first_open_access = 'https://reader.example/first'
    second_open_access = 'https://reader.example/second'
    existing = {
        'publisher': 'https://publisher.example/original',
        'archive': 'https://archive.example/record',
        'open_access': [first_open_access],
    }
    record = ScholarlyRecord(
        provider='europepmc',
        external_id='PMC456',
        title='Mannitol & water',
        doi='10.5555/example',
        pmid='12345',
        pmcid='PMC456',
        landing_url='https://publisher.example/replacement',
        oa_urls=[first_open_access, 'http://reader.example/insecure', second_open_access, second_open_access],
    )

    assert _acquisition_paths(record, existing) == {
        'publisher': 'https://publisher.example/original',
        'archive': 'https://archive.example/record',
        'doi': 'https://doi.org/10.5555/example',
        'pubmed': 'https://pubmed.ncbi.nlm.nih.gov/12345/',
        'europepmc': 'https://europepmc.org/article/PMC/PMC456',
        'library_search': 'https://search.worldcat.org/search?q=Mannitol+%26+water',
        'scholar_search': 'https://scholar.google.com/scholar?q=Mannitol+%26+water',
        'open_access': [first_open_access, second_open_access],
    }
    assert existing == {
        'publisher': 'https://publisher.example/original',
        'archive': 'https://archive.example/record',
        'open_access': [first_open_access],
    }


@pytest.mark.parametrize(
    ('title', 'expected'),
    [
        ('  Étude:  Mannitol—A Trial, 2024!', 'etude mannitola trial 2024'),
        ('  Mannitol: A Trial! ', 'mannitol a trial'),
        (None, None),
        ('', None),
        ('!?', None),
    ],
)
def test_canonical_title_normalizes_or_returns_no_key(title, expected):
    assert canonical_title(title) == expected
