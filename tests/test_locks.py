import pandas as pd
import pytest
from ais_shader.locks import evaluate_lock_verdicts

# Passing durations 100..1000s. The 90th percentile by linear interpolation
# sits at index 0.9 * (10 - 1) = 8.1, i.e. 900 + 0.1 * (1000 - 900) = 910, and
# the mean is 5500 / 10 = 550. Both worked from the definition, not from the
# implementation, so these assertions can disagree with the code.
TEN_PASSAGES = [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0, 1000.0]
LOW_PASSAGES = [100.0] * 10  # percentile and mean both 100.0

# Declared independently of the module on purpose: importing the module's own
# constant would make the schema assertion tautological.
VERDICT_COLUMNS = [
    'lock_complex', 'verdict', 'quantity', 'percentile', 'norm_s',
    'mean_s_min', 'mean_s_max', 'value_s_min', 'value_s_max',
    'margin_s_min', 'margin_s_max', 'verdict_value',
    'external_ambiguity', 'internal_ambiguity',
    'value_s_by_method', 'unproxied_boundaries',
    'n_passages_min', 'n_passages_max',
]


def _kpi_rows(durations, complex_name="Volkeraksluizen", method="euris", offset_m=500.0,
              quantity="passing_duration_s", unproxied="gates_closing,all_vessels_aboard"):
    rows = []
    for i, d in enumerate(durations):
        row = {
            'lock_complex': complex_name,
            'lock_chamber': 'Westkolk',
            'direction': 'up',
            'method': method,
            'MMSI': str(200000000 + i),
            quantity: d,
            'unproxied_boundaries': unproxied,
        }
        if offset_m is not None:
            row['offset_m'] = offset_m
        rows.append(row)
    return rows


def _norms(norm_s, complex_name="Volkeraksluizen", quantity="passing_duration_s"):
    return pd.DataFrame([{'lock_complex': complex_name, 'quantity': quantity, 'norm_s': norm_s}])


def test_bottleneck_verdict_when_percentile_exceeds_norm():
    out = evaluate_lock_verdicts(pd.DataFrame(_kpi_rows(TEN_PASSAGES)), _norms(600.0))

    assert len(out) == 1
    row = out.iloc[0]
    assert row['lock_complex'] == 'Volkeraksluizen'
    assert row['verdict'] == 'bottleneck'
    assert row['quantity'] == 'passing_duration_s'
    assert row['percentile'] == 0.9
    assert row['norm_s'] == 600.0
    assert row['value_s_min'] == pytest.approx(910.0)
    assert row['value_s_max'] == pytest.approx(910.0)
    assert row['margin_s_min'] == pytest.approx(310.0)
    assert bool(row['verdict_value']) is True
    assert row['n_passages_min'] == 10


def test_mean_is_reported_alongside_the_percentile():
    out = evaluate_lock_verdicts(pd.DataFrame(_kpi_rows(TEN_PASSAGES)), _norms(600.0))

    row = out.iloc[0]
    assert row['mean_s_min'] == pytest.approx(550.0)
    assert row['value_s_max'] == pytest.approx(910.0), "percentile still reported"


def test_external_ambiguity_when_two_methods_disagree_on_the_verdict():
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris') + _kpi_rows(LOW_PASSAGES, method='nis')
    )

    out = evaluate_lock_verdicts(kpi, _norms(600.0))

    assert len(out) == 1, "still one row per lock complex per verdict"
    row = out.iloc[0]
    assert bool(row['external_ambiguity']) is True
    assert pd.isna(row['verdict_value']), "verdict is undetermined, not defaulted"
    assert row['value_s_min'] == pytest.approx(100.0)
    assert row['value_s_max'] == pytest.approx(910.0)
    assert row['margin_s_min'] == pytest.approx(-500.0)
    assert row['margin_s_max'] == pytest.approx(310.0)


def test_internally_unstable_method_alone_does_not_raise_external_ambiguity():
    # ADR-0002 defines external ambiguity as "two methods yield different
    # verdicts for the same lock over the same period". Here EURIS flips across
    # its own offsets and so reaches no verdict at all, while NIS reaches one.
    # No two methods conclude differently, so only the internal flag may fire.
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', offset_m=500.0)
        + _kpi_rows(LOW_PASSAGES, method='euris', offset_m=300.0)
        + _kpi_rows(TEN_PASSAGES, method='nis', offset_m=500.0)
    )

    out = evaluate_lock_verdicts(kpi, _norms(600.0))

    row = out.iloc[0]
    assert bool(row['internal_ambiguity']) is True
    assert bool(row['external_ambiguity']) is False, \
        "an internally unstable method has no verdict to disagree with"
    assert pd.isna(row['verdict_value'])


def test_internal_ambiguity_when_one_method_flips_across_offsets():
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', offset_m=500.0)
        + _kpi_rows(LOW_PASSAGES, method='euris', offset_m=300.0)
    )

    out = evaluate_lock_verdicts(kpi, _norms(600.0))

    row = out.iloc[0]
    assert bool(row['internal_ambiguity']) is True
    assert bool(row['external_ambiguity']) is False, "only one method was measured"
    assert pd.isna(row['verdict_value'])


def test_no_ambiguity_flags_when_methods_and_offsets_agree():
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', offset_m=500.0)
        + _kpi_rows([d * 2 for d in TEN_PASSAGES], method='euris', offset_m=300.0)
        + _kpi_rows([d * 3 for d in TEN_PASSAGES], method='nis', offset_m=500.0)
    )

    out = evaluate_lock_verdicts(kpi, _norms(50.0))

    row = out.iloc[0]
    assert bool(row['internal_ambiguity']) is False
    assert bool(row['external_ambiguity']) is False
    assert bool(row['verdict_value']) is True
    assert row['value_s_max'] == pytest.approx(2730.0), "3 x 910"


def test_durations_are_never_pooled_across_methods():
    # "a bare duration figure is uninterpretable unless the method is stated
    # with it" (docs/GLOSSARY.md, Duration measures). Averaging EURIS and NIS
    # durations together is exactly the comparison the project forbids.
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris') + _kpi_rows(LOW_PASSAGES, method='nis')
    )

    row = evaluate_lock_verdicts(kpi, _norms(600.0)).iloc[0]

    assert row['mean_s_min'] == pytest.approx(100.0), "the NIS mean"
    assert row['mean_s_max'] == pytest.approx(550.0), "the EURIS mean"
    pooled = (sum(TEN_PASSAGES) + sum(LOW_PASSAGES)) / 20.0  # 325.0
    assert row['mean_s_min'] != pytest.approx(pooled)
    assert row['mean_s_max'] != pytest.approx(pooled)
    assert row['n_passages_max'] == 10, "a per-measurement count, not a cross-method total"


def test_per_method_percentiles_stay_visible():
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', offset_m=500.0)
        + _kpi_rows(LOW_PASSAGES, method='euris', offset_m=300.0)
        + _kpi_rows(LOW_PASSAGES, method='nis', offset_m=500.0)
    )

    row = evaluate_lock_verdicts(kpi, _norms(600.0)).iloc[0]

    assert row['value_s_by_method'] == {
        'euris': {300.0: pytest.approx(100.0), 500.0: pytest.approx(910.0)},
        'nis': {500.0: pytest.approx(100.0)},
    }


def test_method_without_a_passage_line_offset_is_supported():
    # "The NIS method is compared on published outputs only" and its clocks are
    # bounded by operating signals, so it has no passage line and no offset.
    kpi = pd.DataFrame(_kpi_rows(LOW_PASSAGES, method='nis', offset_m=None))
    assert 'offset_m' not in kpi.columns

    row = evaluate_lock_verdicts(kpi, _norms(600.0)).iloc[0]

    assert bool(row['verdict_value']) is False
    assert bool(row['internal_ambiguity']) is False, "no offset to be unstable across"
    assert row['value_s_by_method'] == {'nis': {None: pytest.approx(100.0)}}


def test_unproxied_boundaries_are_carried_through_per_method():
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', unproxied='')
        + _kpi_rows(TEN_PASSAGES, method='nis', unproxied='turn_assignment,entry_signal_green')
    )

    carried = evaluate_lock_verdicts(kpi, _norms(600.0)).iloc[0]['unproxied_boundaries']

    assert carried == {'euris': '', 'nis': 'turn_assignment,entry_signal_green'}


def test_conflicting_unproxied_record_for_one_method_raises():
    # Which boundaries a method cannot observe is a property of the method, not
    # of where its passage line sits, so disagreement across offsets is a data
    # error rather than something to silently take the last value of.
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, method='euris', offset_m=500.0, unproxied='gates_closing')
        + _kpi_rows(TEN_PASSAGES, method='euris', offset_m=300.0, unproxied='all_vessels_aboard')
    )

    with pytest.raises(ValueError, match='euris'):
        evaluate_lock_verdicts(kpi, _norms(600.0))


def test_verdict_follows_the_quantity_the_norm_names():
    # The Dutch 30-minute service norm applies to *total waiting duration*, not
    # to passing duration (docs/GLOSSARY.md, RVW 4.2.3).
    rows = _kpi_rows(TEN_PASSAGES)
    for row in rows:
        row['total_waiting_duration_s'] = 60.0
    kpi = pd.DataFrame(rows)

    out = evaluate_lock_verdicts(kpi, _norms(600.0, quantity='total_waiting_duration_s'))

    row = out.iloc[0]
    assert row['quantity'] == 'total_waiting_duration_s'
    assert row['value_s_max'] == pytest.approx(60.0)
    assert bool(row['verdict_value']) is False, "passing duration must not be substituted"


def test_missing_norm_raises_rather_than_inventing_one():
    kpi = pd.DataFrame(_kpi_rows(TEN_PASSAGES, complex_name='Krammersluizen'))

    with pytest.raises(KeyError, match='Krammersluizen'):
        evaluate_lock_verdicts(kpi, _norms(600.0, complex_name='Volkeraksluizen'))


def test_missing_quantity_column_raises_a_labelled_error():
    kpi = pd.DataFrame(_kpi_rows(TEN_PASSAGES))  # carries passing duration only

    with pytest.raises(KeyError, match='total_waiting_duration_s'):
        evaluate_lock_verdicts(kpi, _norms(600.0, quantity='total_waiting_duration_s'))


def test_missing_structural_column_raises_a_labelled_error():
    kpi = pd.DataFrame(_kpi_rows(TEN_PASSAGES)).drop(columns=['method'])

    with pytest.raises(KeyError, match='method'):
        evaluate_lock_verdicts(kpi, _norms(600.0))


def test_empty_duration_table_returns_a_typed_empty_result():
    kpi = pd.DataFrame(
        columns=['lock_complex', 'method', 'offset_m', 'passing_duration_s', 'unproxied_boundaries']
    )

    out = evaluate_lock_verdicts(kpi, _norms(600.0))

    assert len(out) == 0
    assert list(out.columns) == VERDICT_COLUMNS
    # The empty path must not drift from the populated one: a batch run
    # concatenates the two.
    populated = evaluate_lock_verdicts(pd.DataFrame(_kpi_rows(TEN_PASSAGES)), _norms(600.0))
    assert out.dtypes.to_dict() == populated.dtypes.to_dict()


def test_schema_is_stable_for_a_populated_result():
    out = evaluate_lock_verdicts(pd.DataFrame(_kpi_rows(TEN_PASSAGES)), _norms(600.0))
    assert list(out.columns) == VERDICT_COLUMNS


def test_one_row_per_lock_complex_each_against_its_own_norm():
    # EuRIS models Volkerak as two complexes, which must not be collapsed.
    kpi = pd.DataFrame(
        _kpi_rows(TEN_PASSAGES, complex_name='Volkeraksluizen')
        + _kpi_rows(LOW_PASSAGES, complex_name='Volkeraksluizen Oost')
    )
    norms = pd.DataFrame([
        {'lock_complex': 'Volkeraksluizen', 'quantity': 'passing_duration_s', 'norm_s': 600.0},
        {'lock_complex': 'Volkeraksluizen Oost', 'quantity': 'passing_duration_s', 'norm_s': 200.0},
    ])

    out = evaluate_lock_verdicts(kpi, norms)

    assert len(out) == 2
    by_complex = out.set_index('lock_complex')
    assert bool(by_complex.loc['Volkeraksluizen', 'verdict_value']) is True
    assert bool(by_complex.loc['Volkeraksluizen Oost', 'verdict_value']) is False
    assert by_complex.loc['Volkeraksluizen', 'norm_s'] == 600.0
    assert by_complex.loc['Volkeraksluizen Oost', 'norm_s'] == 200.0
