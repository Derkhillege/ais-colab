import pandas as pd
import pytest
from ais_shader.lock_published import (
    NIS_WAITING_DURATION_FIELD_DISAGREEMENT,
    compare_published_verdicts,
    published_figures_to_kpi_table,
)

# Synthetic figures only: the EURIS and NIS published datasets are deliberately
# out of bounds for this run, so no value below is attributed to a real lock
# complex. "Zuidsluizen" and "Noordsluizen" are invented names.
EURIS_AGGREGATION = 'average passing duration per lock chamber and per direction'
NIS_AGGREGATION = 'per lock'

# Declared independently of the module on purpose: importing the module's own
# constants would make the schema assertions tautological.
PUBLISHED_FIGURE_COLUMNS = ['lock_complex', 'method', 'quantity', 'value_s', 'aggregation']
PUBLISHED_FIGURE_COLUMNS_OUT = [
    'lock_complex', 'verdict', 'quantity', 'norm_s',
    'verdict_value', 'external_ambiguity', 'inherited_ambiguity',
    'verdict_by_method', 'value_s_by_method', 'aggregation_by_method',
    'inherited_ambiguity_by_method',
    'value_s_min', 'value_s_max', 'margin_s_min', 'margin_s_max', 'n_figures',
]


def _figure(value_s, method='euris', complex_name='Zuidsluizen',
            quantity='passing_duration_s', aggregation=EURIS_AGGREGATION,
            aggregation_unit='Westkolk/up', inherited=''):
    return {
        'lock_complex': complex_name,
        'method': method,
        'quantity': quantity,
        'value_s': value_s,
        'aggregation': aggregation,
        'aggregation_unit': aggregation_unit,
        'inherited_ambiguity': inherited,
    }


def _norms(norm_s, complex_name='Zuidsluizen', quantity='passing_duration_s'):
    return pd.DataFrame([{'lock_complex': complex_name,
                          'quantity': quantity,
                          'norm_s': norm_s}])


def test_one_published_figure_per_method_yields_a_verdict_per_method():
    published = pd.DataFrame([
        _figure(900.0, method='euris'),
        _figure(1500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    out = compare_published_verdicts(published, _norms(600.0))

    assert len(out) == 1, "one row per lock complex"
    row = out.iloc[0]
    assert row['lock_complex'] == 'Zuidsluizen'
    assert row['verdict'] == 'bottleneck'
    assert row['quantity'] == 'passing_duration_s'
    assert row['norm_s'] == 600.0
    # 900 > 600 and 1500 > 600: both published figures exceed the norm.
    assert row['verdict_by_method'] == {'euris': True, 'nis': True}
    assert bool(row['verdict_value']) is True
    assert bool(row['external_ambiguity']) is False


def test_external_ambiguity_when_the_two_methods_reach_different_verdicts():
    # 900 > 600 is a bottleneck by the EURIS figure; 300 < 600 is not by the
    # NIS figure. The point is the disagreeing verdict, not the 600s gap.
    published = pd.DataFrame([
        _figure(900.0, method='euris'),
        _figure(300.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    row = compare_published_verdicts(published, _norms(600.0)).iloc[0]

    assert row['verdict_by_method'] == {'euris': True, 'nis': False}
    assert bool(row['external_ambiguity']) is True
    assert pd.isna(row['verdict_value']), "the verdict is undetermined, not defaulted"


def test_differing_numbers_alone_do_not_raise_external_ambiguity():
    # Both figures exceed the norm, so the methods agree on the verdict even
    # though one number is five times the other. ADR-0002 rejects value
    # divergence as the conclusion.
    published = pd.DataFrame([
        _figure(700.0, method='euris'),
        _figure(3500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    row = compare_published_verdicts(published, _norms(600.0)).iloc[0]

    assert bool(row['external_ambiguity']) is False
    assert bool(row['verdict_value']) is True


def test_each_methods_aggregation_is_recorded_alongside_its_figure():
    # The published values are inherited as-is, so the aggregation they arrive
    # with is part of the result rather than a footnote.
    published = pd.DataFrame([
        _figure(900.0, method='euris', aggregation_unit='Westkolk/up'),
        _figure(1500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    row = compare_published_verdicts(published, _norms(600.0)).iloc[0]

    assert row['aggregation_by_method'] == {
        'euris': EURIS_AGGREGATION,
        'nis': NIS_AGGREGATION,
    }
    assert row['value_s_by_method'] == {
        'euris': {'Westkolk/up': pytest.approx(900.0)},
        'nis': {'Zuidsluizen': pytest.approx(1500.0)},
    }
    assert row['n_figures'] == 2


def test_a_methods_several_published_figures_are_not_pooled_into_one_number():
    # EURIS publishes an average per lock chamber and per direction, so one
    # lock complex has several EURIS figures. They are inherited as-is: 800 and
    # 1000 both exceed the 600s norm, so EURIS reaches the verdict, and no
    # average of 900 is formed anywhere.
    published = pd.DataFrame([
        _figure(800.0, aggregation_unit='Westkolk/up'),
        _figure(1000.0, aggregation_unit='Westkolk/down'),
        _figure(1500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    row = compare_published_verdicts(published, _norms(600.0)).iloc[0]

    assert row['verdict_by_method'] == {'euris': True, 'nis': True}
    assert row['value_s_by_method']['euris'] == {
        'Westkolk/up': pytest.approx(800.0),
        'Westkolk/down': pytest.approx(1000.0),
    }
    assert bool(row['verdict_value']) is True
    assert bool(row['inherited_ambiguity']) is False
    assert row['n_figures'] == 3


def test_a_methods_own_figures_disagreeing_on_the_verdict_is_inherited_ambiguity():
    # 400 < 600 <= 1000: EURIS's own two chamber figures land on opposite sides
    # of the norm, so EURIS's publication does not determine the lock-complex
    # verdict. That ambiguity is inherited from the aggregation, not created by
    # the comparison.
    published = pd.DataFrame([
        _figure(400.0, aggregation_unit='Westkolk/up'),
        _figure(1000.0, aggregation_unit='Oostkolk/up'),
        _figure(1500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    row = compare_published_verdicts(published, _norms(600.0)).iloc[0]

    assert pd.isna(row['verdict_by_method']['euris'])
    assert row['verdict_by_method']['nis'] is True
    assert bool(row['inherited_ambiguity']) is True
    assert bool(row['external_ambiguity']) is False, \
        "a method that reaches no verdict has nothing to disagree with"
    assert pd.isna(row['verdict_value'])


def test_a_known_disagreement_inside_a_method_is_recorded_as_inherited_ambiguity():
    # NIS's own data dictionary records a disagreement between its registered
    # and calculated waiting-duration fields (issue 292). Here both fields land
    # the same verdict, so the figures agree -- but the disagreement exists in
    # the source regardless and must still be visible.
    published = pd.DataFrame([
        _figure(900.0, method='euris'),
        _figure(1400.0, method='nis', quantity='total_waiting_duration_s',
                aggregation=NIS_AGGREGATION, aggregation_unit='registered',
                inherited=NIS_WAITING_DURATION_FIELD_DISAGREEMENT),
        _figure(1500.0, method='nis', quantity='total_waiting_duration_s',
                aggregation=NIS_AGGREGATION, aggregation_unit='calculated',
                inherited=NIS_WAITING_DURATION_FIELD_DISAGREEMENT),
    ])
    published.loc[published['method'] == 'euris', 'quantity'] = 'total_waiting_duration_s'

    row = compare_published_verdicts(
        published, _norms(600.0, quantity='total_waiting_duration_s')
    ).iloc[0]

    assert row['verdict_by_method'] == {'euris': True, 'nis': True}
    assert bool(row['inherited_ambiguity']) is True, \
        "the source's own recorded disagreement is inherited ambiguity"
    assert row['inherited_ambiguity_by_method'] == {
        'euris': '',
        'nis': NIS_WAITING_DURATION_FIELD_DISAGREEMENT,
    }
    assert bool(row['external_ambiguity']) is False, "the two methods still agree"


def test_nis_is_compared_without_a_passage_line_offset():
    # ADR-0001: NIS is compared on published outputs only. It has no passage
    # line, so the table fed to the verdict seam carries no offset at all, and
    # the published comparison does not claim to test internal ambiguity.
    published = pd.DataFrame([
        _figure(1500.0, method='nis', aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    kpi = published_figures_to_kpi_table(published)

    assert 'offset_m' not in kpi.columns
    assert list(kpi['method']) == ['nis']
    assert list(kpi['passing_duration_s']) == [pytest.approx(1500.0)]
    assert len(kpi) == 1, "one row per published figure, so nothing is re-aggregated"

    out = compare_published_verdicts(published, _norms(600.0))

    assert 'internal_ambiguity' not in out.columns
    assert bool(out.iloc[0]['verdict_value']) is True


def test_figures_naming_different_quantities_are_not_comparable():
    # A passing duration and a total waiting duration are different quantities,
    # and the published values are inherited as-is, so there is no conversion
    # that would make them comparable.
    published = pd.DataFrame([
        _figure(900.0, method='euris', quantity='passing_duration_s'),
        _figure(1500.0, method='nis', quantity='total_waiting_duration_s',
                aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
    ])

    with pytest.raises(ValueError, match='Zuidsluizen'):
        compare_published_verdicts(published, _norms(600.0))


def test_each_lock_complex_is_compared_against_its_own_norm():
    # The published comparison runs nationally, so many lock complexes arrive in
    # one table and must not share a norm.
    published = pd.DataFrame([
        _figure(900.0, method='euris', complex_name='Zuidsluizen'),
        _figure(1500.0, method='nis', complex_name='Zuidsluizen',
                aggregation=NIS_AGGREGATION, aggregation_unit='Zuidsluizen'),
        _figure(900.0, method='euris', complex_name='Noordsluizen'),
        _figure(1500.0, method='nis', complex_name='Noordsluizen',
                aggregation=NIS_AGGREGATION, aggregation_unit='Noordsluizen'),
    ])
    norms = pd.DataFrame([
        {'lock_complex': 'Zuidsluizen', 'quantity': 'passing_duration_s', 'norm_s': 600.0},
        {'lock_complex': 'Noordsluizen', 'quantity': 'passing_duration_s', 'norm_s': 2000.0},
    ])

    out = compare_published_verdicts(published, norms)

    assert len(out) == 2
    by_complex = out.set_index('lock_complex')
    # 900 and 1500 both exceed 600 but both fall short of 2000.
    assert bool(by_complex.loc['Zuidsluizen', 'verdict_value']) is True
    assert bool(by_complex.loc['Noordsluizen', 'verdict_value']) is False
    assert by_complex.loc['Noordsluizen', 'norm_s'] == 2000.0
    assert by_complex.loc['Noordsluizen', 'margin_s_min'] == pytest.approx(-1100.0)
    assert by_complex.loc['Noordsluizen', 'margin_s_max'] == pytest.approx(-500.0)


def test_the_norm_names_the_quantity_that_must_be_published():
    # The Dutch 30-minute service norm applies to total waiting duration, not to
    # passing duration (docs/GLOSSARY.md), so a norm on one is not satisfied by
    # published figures for the other.
    published = pd.DataFrame([_figure(900.0, quantity='passing_duration_s')])

    with pytest.raises(KeyError, match='total_waiting_duration_s'):
        compare_published_verdicts(
            published, _norms(1800.0, quantity='total_waiting_duration_s')
        )


def test_a_lock_complex_without_a_norm_raises_rather_than_inventing_one():
    published = pd.DataFrame([_figure(900.0, complex_name='Noordsluizen')])

    with pytest.raises(KeyError, match='Noordsluizen'):
        compare_published_verdicts(published, _norms(600.0, complex_name='Zuidsluizen'))


def test_conflicting_aggregation_records_for_one_method_raise():
    # How a method aggregates is a property of its publication, so two records
    # for one method is a data error rather than a value to take the last of.
    published = pd.DataFrame([
        _figure(900.0, aggregation_unit='Westkolk/up', aggregation=EURIS_AGGREGATION),
        _figure(1000.0, aggregation_unit='Oostkolk/up', aggregation='per lock complex'),
    ])

    with pytest.raises(ValueError, match='euris'):
        compare_published_verdicts(published, _norms(600.0))


def test_two_figures_for_the_same_aggregation_unit_raise():
    # Otherwise one of the two published figures vanishes from the result.
    published = pd.DataFrame([
        _figure(900.0, aggregation_unit='Westkolk/up'),
        _figure(1000.0, aggregation_unit='Westkolk/up'),
    ])

    with pytest.raises(ValueError, match='Westkolk/up'):
        compare_published_verdicts(published, _norms(600.0))


def test_missing_published_column_raises_a_labelled_error():
    published = pd.DataFrame([_figure(900.0)]).drop(columns=['aggregation'])

    with pytest.raises(KeyError, match='aggregation'):
        compare_published_verdicts(published, _norms(600.0))


def test_empty_published_table_returns_a_typed_empty_result():
    empty = pd.DataFrame(columns=PUBLISHED_FIGURE_COLUMNS + ['aggregation_unit'])

    out = compare_published_verdicts(empty, _norms(600.0))

    assert len(out) == 0
    assert list(out.columns) == PUBLISHED_FIGURE_COLUMNS_OUT
    # A national run concatenates the empty and populated paths, so their dtypes
    # must not drift apart.
    populated = compare_published_verdicts(pd.DataFrame([_figure(900.0)]), _norms(600.0))
    assert out.dtypes.to_dict() == populated.dtypes.to_dict()


def test_schema_is_stable_for_a_populated_result():
    out = compare_published_verdicts(pd.DataFrame([_figure(900.0)]), _norms(600.0))
    assert list(out.columns) == PUBLISHED_FIGURE_COLUMNS_OUT
