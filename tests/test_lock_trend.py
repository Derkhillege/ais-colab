import pandas as pd
import pytest
from ais_shader.lock_trend import (
    CHANGE_DATA_DEPENDENCY, NOT_DETERMINABLE, evaluate_change_over_time,
)

COMPLEX = 'Volkeraksluizen'


def _passages(rows, method='euris', offset_m=500.0):
    return pd.DataFrame([
        {'lock_complex': COMPLEX, 'method': method, 'offset_m': offset_m,
         'MMSI': mmsi, 'entry_time': pd.Timestamp(when),
         'passing_duration_s': duration,
         'unproxied_boundaries': 'gates_closing'}
        for mmsi, when, duration in rows
    ])


def _norms(norm_s=600.0):
    return pd.DataFrame([{'lock_complex': COMPLEX, 'quantity': 'passing_duration_s',
                          'norm_s': norm_s}])


def _month(year_month, durations, start_mmsi=0):
    return [(str(start_mmsi + i), f'{year_month}-15 12:00:00', d)
            for i, d in enumerate(durations)]


UNDER = [100.0] * 10          # percentile 100s, under a 600s norm
OVER = [1000.0] * 10          # percentile 1000s, over it


def test_a_changed_verdict_is_reported_as_change():
    # Comfortably under the norm in early 2026, comfortably over it in 2027:
    # the bottleneck verdict itself moved, which is the change that matters.
    passages = _passages(_month('2026-01', UNDER) + _month('2027-03', OVER, 100))

    out = evaluate_change_over_time(passages, _norms())

    row = out.iloc[0]
    assert row['change_verdict'] == 'changed'
    assert row['n_periods'] >= 2
    assert row['first_verdict_value'] is False or not row['first_verdict_value']
    assert bool(row['last_verdict_value']) is True


def test_a_stable_verdict_is_reported_as_unchanged():
    passages = _passages(_month('2026-01', UNDER) + _month('2027-03', UNDER, 100))

    out = evaluate_change_over_time(passages, _norms())

    assert out.iloc[0]['change_verdict'] == 'unchanged'


def test_insufficient_history_is_not_determinable_rather_than_unchanged():
    # One month of data cannot show a change. Reporting "unchanged" here would
    # be a false negative dressed up as a result.
    passages = _passages(_month('2026-01', UNDER))

    out = evaluate_change_over_time(passages, _norms())

    row = out.iloc[0]
    assert row['change_verdict'] == NOT_DETERMINABLE
    assert row['change_verdict'] != 'unchanged'
    assert 'history' in row['not_determinable_reason'].lower()


def test_the_history_behind_every_verdict_is_reported():
    passages = _passages(_month('2026-01', UNDER) + _month('2027-03', OVER, 100))

    row = evaluate_change_over_time(passages, _norms()).iloc[0]

    assert row['history_days'] == pytest.approx(424.0, abs=2.0), "2026-01-15 to 2027-03-15"
    assert row['first_period'] == '2026-01'
    assert row['last_period'] == '2027-03'
    assert row['n_passages'] == 20


def test_the_data_dependency_is_stated_in_the_output():
    # ADR-0002: the crawler collects live and cannot backfill, so this verdict
    # carries a dependency the other two do not. It belongs in the output, not
    # only in the documentation.
    passages = _passages(_month('2026-01', UNDER) + _month('2027-03', OVER, 100))

    row = evaluate_change_over_time(passages, _norms()).iloc[0]

    assert row['data_dependency'] == CHANGE_DATA_DEPENDENCY
    assert 'backfill' in CHANGE_DATA_DEPENDENCY.lower()


def test_periods_measured_differently_are_refused():
    # Comparing a period measured at one offset with a period measured at
    # another would report our own configuration change as a change in the lock.
    passages = pd.concat([
        _passages(_month('2026-01', UNDER), offset_m=500.0),
        _passages(_month('2027-03', OVER, 100), offset_m=900.0),
    ], ignore_index=True)

    with pytest.raises(ValueError, match='offset'):
        evaluate_change_over_time(passages, _norms())


def test_mixed_methods_are_refused():
    passages = pd.concat([
        _passages(_month('2026-01', UNDER), method='euris'),
        _passages(_month('2027-03', OVER, 100), method='nis'),
    ], ignore_index=True)

    with pytest.raises(ValueError, match='method'):
        evaluate_change_over_time(passages, _norms())


def test_empty_input_returns_a_typed_empty_result():
    passages = _passages([])
    passages = pd.DataFrame(columns=['lock_complex', 'method', 'offset_m', 'MMSI',
                                     'entry_time', 'passing_duration_s', 'unproxied_boundaries'])

    out = evaluate_change_over_time(passages, _norms())

    assert len(out) == 0
    assert 'change_verdict' in out.columns
