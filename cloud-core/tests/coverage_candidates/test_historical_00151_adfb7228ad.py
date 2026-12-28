from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers.local_pdf import (
    LocalPdfProvider,
    _Block,
    _Seg,
    _Stats,
    _plausible_unruled_table,
)


@pytest.fixture
def provider() -> LocalPdfProvider:
    return LocalPdfProvider()


def make_seg(
    text: str,
    *,
    x0: float = 12.0,
    x1: float = 100.0,
    top: float = 20.0,
    bottom: float = 30.0,
    size: float = 10.0,
    font: str = 'Test',
    upright: bool = True,
) -> _Seg:
    return _Seg(
        words=[{'text': text, 'x0': x0, 'x1': x1}],
        x0=x0,
        top=top,
        x1=x1,
        bottom=bottom,
        size=size,
        fonts=[font],
        rtl=False,
        upright=upright,
    )


def make_block(
    text: str,
    *,
    size: float = 10.0,
    font: str = 'Test',
    top: float = 20.0,
    bottom: float = 30.0,
    upright: bool = True,
) -> _Block:
    return _Block([make_seg(text, size=size, font=font, top=top, bottom=bottom, upright=upright)])


def classify(
    provider: LocalPdfProvider,
    text: str,
    *,
    size: float = 10.0,
    font: str = 'Test',
    top: float = 20.0,
    bottom: float = 30.0,
    body_size: float = 10.0,
    upright: bool = True,
):
    return provider._classify_block(
        make_block(text, size=size, font=font, top=top, bottom=bottom, upright=upright),
        Page(number=2, width=200.0, height=800.0),
        body_size,
    )


def test_classifies_large_short_block_as_heading_and_records_geometry(provider):
    element, = classify(provider, 'Methods', size=12.0, body_size=10.0)

    assert element.element_type == 'heading'
    assert element.text == 'Methods'
    assert element.confidence == 0.8
    assert element.attributes['size_ratio'] == 1.2
    assert element.attributes['classified_by'] == 'heuristic'
    assert element.bbox == [12.0, 20.0, 100.0, 30.0]
    assert element.lines == [{'text': 'Methods', 'bbox': [12.0, 20.0, 100.0, 30.0]}]


def test_classifies_small_bold_short_block_as_heading(provider):
    element, = classify(provider, 'Results', size=10.0, font='Example-Bold', body_size=10.0)

    assert element.element_type == 'heading'
    assert element.attributes['fonts'] == ['Example-Bold']
    assert element.attributes['size_ratio'] == 1.0


@pytest.mark.parametrize('marker', ['1. ', '• ', 'b) '])
def test_splits_multiline_list_block_into_items(provider, marker):
    block = _Block([
        make_seg(marker + 'first', x0=20.0, x1=60.0, top=100.0, bottom=110.0),
        make_seg(marker + 'second', x0=25.0, x1=70.0, top=115.0, bottom=125.0),
    ])

    elements = provider._classify_block(block, Page(number=1, width=200.0, height=800.0), 10.0)

    assert [element.element_type for element in elements] == ['list_item', 'list_item']
    assert [element.text for element in elements] == [marker + 'first', marker + 'second']
    assert [element.attributes['marker'] for element in elements] == [marker.strip(), marker.strip()]


def test_list_block_keeps_continuation_segment_with_previous_item(provider):
    block = _Block([
        make_seg('1. first', x0=20.0, x1=60.0, top=100.0, bottom=110.0),
        make_seg('continuation', x0=25.0, x1=80.0, top=115.0, bottom=125.0),
        make_seg('2. second', x0=30.0, x1=90.0, top=130.0, bottom=140.0),
    ])

    elements = provider._classify_block(block, Page(number=1, width=200.0, height=800.0), 10.0)

    assert [element.element_type for element in elements] == ['list_item', 'list_item']
    assert [element.text for element in elements] == ['1. first continuation', '2. second']
    assert [element.attributes['marker'] for element in elements] == ['1.', '2.']


def test_classifies_low_page_number_as_page_number(provider):
    element, = classify(provider, 'Page 12', top=5.0, bottom=12.0)

    assert element.element_type == 'page_number'
    assert element.confidence == 0.9
    assert element.page == 2


def test_page_number_text_outside_margin_is_not_classified_as_page_number(provider):
    element, = classify(provider, 'Page 12', top=100.0, bottom=110.0)

    assert element.element_type == 'paragraph'
    assert element.confidence == 0.95


def test_classifies_caption_and_preserves_its_label(provider):
    element, = classify(provider, 'Figure 3b: Growth over time')

    assert element.element_type == 'caption'
    assert element.attributes['caption_kind'] == 'figure'
    assert element.attributes['label'] == '3b'
    assert element.confidence == 0.85


def test_classifies_chemical_reaction_and_extracts_formula_tokens(provider):
    element, = classify(provider, '2H2 + O2 → 2H2O')

    assert element.element_type == 'chemical'
    assert element.attributes['chemical_formulas'] == ['H2', 'O2', 'H2O']
    assert element.confidence == 0.5


def test_classifies_display_equation_and_keeps_equation_number(provider):
    element, = classify(provider, 'x + y = z (12)', font='Cambria Math')

    assert element.element_type == 'equation_display'
    assert element.method == 'heuristic_equation_candidate'
    assert element.attributes['equation_number'] == '12'
    assert element.attributes['latex'] is None
    assert element.attributes['recognised'] is False
    assert element.confidence == 0.35


def test_display_equation_without_number_omits_equation_number(provider):
    element, = classify(provider, 'x + y = z', font='Cambria Math')

    assert element.element_type == 'equation_display'
    assert 'equation_number' not in element.attributes
    assert element.attributes['latex'] is None
    assert element.attributes['recognised'] is False


def test_classifies_bottom_margin_numbered_note_as_footnote(provider):
    element, = classify(provider, '1 Supporting detail', size=8.0, top=700.0, bottom=710.0)

    assert element.element_type == 'footnote'
    assert element.text == '1 Supporting detail'
    assert element.confidence == 0.7


def test_classifies_bottom_margin_symbol_note_as_footnote(provider):
    element, = classify(provider, '† Supporting detail', size=8.0, top=700.0, bottom=710.0)

    assert element.element_type == 'footnote'
    assert element.confidence == 0.7


def test_paragraph_retains_formula_inline_math_and_rotation_metadata(provider):
    element, = classify(provider, 'The H2O value x = 1 is reported.', font='STIXGeneral', upright=False)

    assert element.element_type == 'paragraph'
    assert element.attributes['chemical_formulas'] == ['H2O']
    assert element.attributes['contains_inline_math'] is True
    assert element.attributes['rotated'] is True
    assert element.attributes['classified_by'] == 'heuristic'


def test_long_chemical_reaction_is_not_misclassified_as_chemical(provider):
    text = 'H2 + O2 → H2O ' + ('extended explanatory prose ' * 12)
    element, = classify(provider, text)

    assert len(text) >= 240
    assert element.element_type == 'paragraph'


def test_large_block_over_heading_length_limit_remains_paragraph(provider):
    text = 'Methods ' + ('x' * 220)
    element, = classify(provider, text, size=15.0)

    assert len(text) > 220
    assert element.element_type == 'paragraph'


def test_bold_heading_with_terminal_period_remains_paragraph(provider):
    element, = classify(provider, 'Results.', size=10.0, font='Example-Bold')

    assert element.element_type == 'paragraph'
    assert 'size_ratio' not in element.attributes


def test_heading_size_ratio_is_none_when_body_size_is_zero(provider):
    element, = classify(provider, 'Title', size=12.0, body_size=0.0)

    assert element.element_type == 'heading'
    assert element.attributes['size_ratio'] is None


class FakeTable:
    def __init__(self, rows, *, bbox=(1, 2, 30, 40), geometry=None, error=None):
        self._data = rows
        self.bbox = bbox
        self.rows = geometry or []
        self.error = error

    def extract(self):
        if self.error:
            raise self.error
        return self._data


def make_page(ruled=None, text=None, *, ruled_error=None, text_error=None):
    class FakePage:
        def find_tables(self, settings=None):
            if settings is None:
                if ruled_error:
                    raise ruled_error
                return ruled or []
            if text_error:
                raise text_error
            return text or []

    return FakePage()


def test_tables_ruled_detection_drops_blank_rows_and_records_table_metadata(provider):
    table = FakeTable(
        [[' Name ', ' Value '], ['', '  '], ['A', ' 2 ']],
        geometry=[SimpleNamespace(cells=[]), SimpleNamespace(cells=[]), SimpleNamespace(cells=[])],
    )
    stats = _Stats()

    result = provider._tables(make_page([table]), Page(number=3), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.text == 'Name\tValue\nA\t2'
    assert element.block_id == 'p3-t0'
    assert element.confidence == 0.9
    assert element.method == 'pdf_table:lines'
    assert element.attributes['rows'] == [['Name', 'Value'], ['A', '2']]
    assert element.attributes['n_rows'] == 2
    assert element.attributes['n_cols'] == 2
    assert stats.table_confidences == [0.9]


def test_tables_uses_text_strategy_for_plausible_unruled_measurements(provider):
    table = FakeTable([['Treatment', 'Percent'], ['Control', '4.2%'], ['Active', '5%']])
    stats = _Stats()

    result = provider._tables(make_page(text=[table]), Page(number=1), stats)

    assert len(result) == 1
    assert result[0].element.method == 'pdf_table:text'
    assert result[0].element.confidence == 0.6
    assert result[0].element.attributes['strategy'] == 'text'
    assert stats.table_confidences == [0.6]


@pytest.mark.parametrize(
    'rows',
    [
        [['A', 'B']],
        [['A'], ['B']],
        [['This is a very long prose sentence'], ['Another long sentence']],
    ],
)
def test_tables_rejects_non_table_candidates(provider, rows):
    ruled = FakeTable(rows)
    text = FakeTable(rows)
    stats = _Stats()

    result = provider._tables(make_page([ruled], [text]), Page(number=1), stats)

    assert result == []
    assert stats.table_confidences == []


def test_tables_rejects_implausible_text_strategy_grid(provider):
    table = FakeTable([
        ['Name', 'Description'],
        ['Mannitol', 'a sugar alcohol'],
        ['Glucose', 'a simple sugar'],
    ])
    stats = _Stats()

    result = provider._tables(make_page(text=[table]), Page(number=1), stats)

    assert result == []
    assert stats.table_confidences == []


def test_tables_recovers_from_ruled_search_failure_with_text_strategy(provider):
    bad = FakeTable([['x', 'y'], ['z', '1']], error=ValueError('cannot extract'))
    valid = FakeTable([['Treatment', 'Percent'], ['Control', '4%'], ['Active', '5%']])
    stats = _Stats()

    result = provider._tables(
        make_page([bad], [valid], ruled_error=RuntimeError('ruled search failed')),
        Page(number=2),
        stats,
    )

    assert len(result) == 1
    assert result[0].element.method == 'pdf_table:text'
    assert result[0].element.text == 'Treatment\tPercent\nControl\t4%\nActive\t5%'
    assert stats.table_confidences == [0.6]


def test_tables_continues_after_candidate_extract_failure(provider):
    bad = FakeTable([['x', 'y'], ['z', '1']], error=ValueError('cannot extract'))
    good = FakeTable([['A', 'B'], ['1', '2']])
    stats = _Stats()

    result = provider._tables(make_page([bad, good]), Page(number=7), stats)

    assert len(result) == 1
    assert result[0].element.block_id == 'p7-t1'
    assert result[0].element.text == 'A\tB\n1\t2'
    assert stats.table_confidences == [0.9]


def test_tables_returns_empty_when_both_search_strategies_fail(provider):
    stats = _Stats()
    result = provider._tables(
        make_page(ruled_error=RuntimeError('lines'), text_error=RuntimeError('text')),
        Page(number=1),
        stats,
    )

    assert result == []
    assert stats.table_confidences == []


def test_tables_skips_candidate_with_no_nonblank_rows(provider):
    table = FakeTable([[None, '  '], ['', None]])
    stats = _Stats()

    result = provider._tables(make_page([table]), Page(number=4), stats)

    assert result == []
    assert stats.table_confidences == []


def test_tables_preserves_none_cells_in_rows_and_emits_text_as_empty_cell(provider):
    table = FakeTable([[None, ' Measurement '], ['Control', ' 4.2% ']])
    stats = _Stats()

    result = provider._tables(make_page([table]), Page(number=5), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.text == '\tMeasurement\nControl\t4.2%'
    assert element.attributes['rows'] == [[None, 'Measurement'], ['Control', '4.2%']]
    assert element.attributes['n_rows'] == 2
    assert element.attributes['n_cols'] == 2
    assert stats.table_confidences == [0.9]


def test_tables_infers_merged_cell_span_and_adjusts_confidence(provider):
    table = FakeTable(
        [['Merged', None], ['Other', 'Right']],
        geometry=[
            SimpleNamespace(cells=[(1, 2, 10, 8), (10, 2, 20, 8)]),
            SimpleNamespace(cells=[(1, 8, 10, 14), (10, 8, 20, 14)]),
        ],
    )
    stats = _Stats()

    result = provider._tables(make_page([table]), Page(number=6), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.attributes['spans_inferred'] is True
    assert element.confidence == 0.81
    assert element.attributes['cells'] == [
        {'row': 0, 'col': 0, 'text': 'Merged', 'rowspan': 1, 'colspan': 2,
         'bbox': [1.0, 2.0, 10.0, 8.0]},
        {'row': 1, 'col': 0, 'text': 'Other', 'rowspan': 1, 'colspan': 1,
         'bbox': [1.0, 8.0, 10.0, 14.0]},
        {'row': 1, 'col': 1, 'text': 'Right', 'rowspan': 1, 'colspan': 1,
         'bbox': [10.0, 8.0, 20.0, 14.0]},
    ]
    assert stats.table_confidences == [0.81]


def test_unruled_table_gate_rejects_prose_sparse_and_oversized_cells():
    assert _plausible_unruled_table([]) is False
    assert _plausible_unruled_table([['A', None], ['B', '']]) is False
    assert _plausible_unruled_table([['This is a very long prose sentence'], ['Another long sentence']]) is False
    assert _plausible_unruled_table([
        ['Name', 'Description'],
        ['Mannitol', 'a sugar alcohol'],
        ['Glucose', 'a simple sugar'],
    ]) is False


def test_unruled_table_rejects_dense_grid_when_average_cell_length_exceeds_limit():
    rows = [['A' * 60, 'B' * 60], ['C' * 60, '12'], ['D' * 60, '13']]

    assert sum(len(c) for row in rows for c in row) / 6 > 30
    assert _plausible_unruled_table(rows) is False


@pytest.mark.parametrize('value', ['42', '<4.2', '≈3.5', '~9', '±2', '+1', '-0.1', '1,200.5%'])
def test_unruled_table_accepts_short_dense_numeric_measurements(value):
    assert _plausible_unruled_table([
        ['Treatment', 'Percent'],
        ['Control', value],
        ['Active', '5%'],
    ]) is True


def test_unruled_table_requires_seventy_percent_numeric_in_a_column():
    mostly_numeric = [['Label', 'Value']]
    mostly_numeric += [[f'row{i}', str(i)] for i in range(7)]
    mostly_numeric += [['row7', 'n/a'], ['row8', 'n/a'], ['row9', 'n/a']]

    below_threshold = [['Label', 'Value']]
    below_threshold += [[f'row{i}', str(i)] for i in range(6)]
    below_threshold += [['row6', 'n/a'], ['row7', 'n/a'], ['row8', 'n/a'], ['row9', 'n/a']]

    assert _plausible_unruled_table(mostly_numeric) is True
    assert _plausible_unruled_table(below_threshold) is False


def test_unruled_table_accepts_exact_sixty_percent_fill_with_numeric_column():
    rows = [['Header', 'Value'], ['4%', None], [None]]

    assert _plausible_unruled_table(rows) is True
