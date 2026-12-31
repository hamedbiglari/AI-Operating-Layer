import pytest

from app.ingestion.providers.classify import (
    chemical_formulas,
    looks_like_display_equation,
    math_symbol_ratio,
)


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('', []),
        ('Mannitol and Glucose are sugars', []),
        ('dissolved in H2O', ['H2O']),
        ('O2 NaCl H H2O', ['H2O']),
        ('Xx2O H2O! h2o CO2', ['CO2']),
        ('[2H2O.], CO2:; (H2O) 3CO2', ['H2O', 'CO2']),
        ('C6H12O6 + 6O2 → 6CO2 + 6H2O', ['C6H12O6', 'O2', 'CO2', 'H2O']),
    ],
)
def test_chemical_formulas_filters_and_normalizes_tokens(text, expected):
    assert chemical_formulas(text) == expected


@pytest.mark.parametrize('arrow', ['→', '⟶', '⇌', '⇄', '->', '<=>', '=>'])
def test_chemical_formulas_arrow_relaxes_requirements_but_rejects_bare_element(arrow):
    assert chemical_formulas(f'H + O2 {arrow} NaCl + H2O + O2') == ['O2', 'NaCl', 'H2O']


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('', 0.0),
        (' \t\n\u00a0\u2003', 0.0),
        ('abc123', 0.0),
        ('α≤β', 1.0),
        ('x-1', 0.0),
        ('x−1', 1 / 3),
    ],
)
def test_math_symbol_ratio(text, expected):
    assert math_symbol_ratio(text) == pytest.approx(expected)


@pytest.mark.parametrize('separator', [' ', '\t', '\n', '\u00a0', '\u2003'])
def test_math_symbol_ratio_ignores_whitespace_in_mixed_text(separator):
    assert math_symbol_ratio(separator.join('x=α2')) == 0.5


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        ('', False),
        (' \t\n\u00a0', False),
        (' \t' + '=' * 240 + '\n', True),
        ('=' * 241, False),
    ],
)
def test_display_equation_checks_trimmed_length_before_font_heuristic(text, expected):
    assert looks_like_display_equation(text, ['STIX Two Math']) is expected


@pytest.mark.parametrize(
    ('text', 'fontnames', 'expected'),
    [
        ('x' * 19 + '=', ['Helvetica', 'STIX Two Math'], True),
        ('x' * 20 + '=', ['STIX Two Math'], False),
        ('x' * 19 + '=', ['Helvetica'], False),
        ('x' * 17 + '===', None, True),
        ('x' * 18 + '===', None, False),
        ('abcdefgh ijklmnop ======', [], True),
        ('abcdefgh ijklmnop qrstuvwx ======', [], False),
        ('abcdefgh ijklmnop qrstuvw ======', [], True),
        ('x = y', ['Helvetica'], True),
    ],
)
def test_display_equation_applies_density_and_long_word_limits(text, fontnames, expected):
    assert looks_like_display_equation(text, fontnames) is expected
