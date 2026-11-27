import pandas as pd
import pytest
from ais_shader.lockages import (
    LOCKAGE_UNDER_DETECTION_BIAS,
    detect_exit_bursts,
    infer_lockages,
    score_lockage_agreement,
)

CHAMBER = 'Westkolk'


def _occupancy(rows, chamber_col='ObjectName'):
    return pd.DataFrame([
        {
            'MMSI': mmsi,
            chamber_col: chamber,
            'entry_time': pd.Timestamp(entry),
            'exit_time': pd.Timestamp(exit_time) if exit_time else pd.NaT,
        }
        for mmsi, chamber, entry, exit_time in rows
    ])


def test_vessels_with_overlapping_occupancy_share_one_lockage():
    # Both in the chamber together: they were levelled in the same operation.
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', CHAMBER, '2026-11-20 12:05:00', '2026-11-20 12:20:00'),
    ])

    out = infer_lockages(occupancy)

    assert out['lockage_id'].nunique() == 1
    assert set(out['MMSI']) == {'1', '2'}


def test_vessels_in_consecutive_cycles_get_separate_lockages():
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', CHAMBER, '2026-11-20 12:40:00', '2026-11-20 13:00:00'),
    ])

    out = infer_lockages(occupancy)

    assert out['lockage_id'].nunique() == 2


def test_lockages_are_scoped_to_one_chamber():
    # A lockage is one chamber's levelling operation, so simultaneous
    # occupancy of two different chambers is two lockages, not one.
    occupancy = _occupancy([
        ('1', 'Westkolk', '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', 'Oostkolk', '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
    ])

    out = infer_lockages(occupancy)

    assert out['lockage_id'].nunique() == 2


def test_exit_bursts_are_not_derived_from_co_occupancy():
    # These two vessels overlap in the chamber, so co-occupancy makes them one
    # lockage, yet they leave 20 minutes apart. The exit-burst signal must be
    # able to disagree -- that is the whole point of using a second signal whose
    # failure mode differs (ADR-0003).
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:10:00'),
        ('2', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:30:00'),
    ])

    lockages = infer_lockages(occupancy)
    bursts = detect_exit_bursts(occupancy, burst_gap_minutes=5.0)

    assert lockages['lockage_id'].nunique() == 1, "co-occupancy says one lockage"
    assert bursts['exit_burst_id'].nunique() == 2, "the exit signal says two"


def test_vessels_leaving_together_form_one_exit_burst():
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', CHAMBER, '2026-11-20 12:05:00', '2026-11-20 12:21:00'),
    ])

    bursts = detect_exit_bursts(occupancy, burst_gap_minutes=5.0)

    assert bursts['exit_burst_id'].nunique() == 1


def test_agreement_is_quantified_when_the_signals_concur():
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', CHAMBER, '2026-11-20 12:05:00', '2026-11-20 12:21:00'),
    ])

    agreement = score_lockage_agreement(
        infer_lockages(occupancy), detect_exit_bursts(occupancy, burst_gap_minutes=5.0)
    )

    assert agreement.n_vessel_pairs_sharing_lockage == 1
    assert agreement.n_vessel_pairs_sharing_exit_burst == 1
    assert agreement.n_vessel_pairs_sharing_both == 1
    assert agreement.agreement == pytest.approx(1.0)


def test_agreement_is_quantified_when_the_signals_disagree():
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:10:00'),
        ('2', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:30:00'),
    ])

    agreement = score_lockage_agreement(
        infer_lockages(occupancy), detect_exit_bursts(occupancy, burst_gap_minutes=5.0)
    )

    assert agreement.n_vessel_pairs_sharing_lockage == 1
    assert agreement.n_vessel_pairs_sharing_exit_burst == 0
    assert agreement.n_vessel_pairs_sharing_both == 0
    assert agreement.agreement == pytest.approx(0.0), "reported, not asserted away"


def test_the_direction_of_the_known_bias_is_stated():
    # ADR-0003: co-occupancy will UNDER-detect membership, because poor
    # in-chamber reception loses vessels rather than inventing them. A report
    # that did not say which way it errs would be unusable.
    occupancy = _occupancy([('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00')])

    agreement = score_lockage_agreement(
        infer_lockages(occupancy), detect_exit_bursts(occupancy)
    )

    assert 'under-detect' in agreement.known_bias
    assert agreement.known_bias == LOCKAGE_UNDER_DETECTION_BIAS


def test_an_unfinished_occupancy_does_not_become_a_lockage_member():
    # Still in the chamber when the data ran out: its membership is unknown, so
    # it must not be silently grouped.
    occupancy = _occupancy([
        ('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        ('2', CHAMBER, '2026-11-20 12:05:00', None),
    ])

    out = infer_lockages(occupancy)

    unfinished = out[out['MMSI'] == '2'].iloc[0]
    assert pd.isna(unfinished['lockage_id'])


def test_empty_occupancy_returns_typed_empty_results():
    occupancy = _occupancy([])
    occupancy = pd.DataFrame(columns=['MMSI', 'ObjectName', 'entry_time', 'exit_time'])

    lockages = infer_lockages(occupancy)
    bursts = detect_exit_bursts(occupancy)
    agreement = score_lockage_agreement(lockages, bursts)

    assert len(lockages) == 0
    assert len(bursts) == 0
    assert agreement.n_vessel_pairs_sharing_lockage == 0
    assert pd.isna(agreement.agreement), "no pairs means no agreement rate, not 1.0"


def test_an_exit_signal_from_line_crossings_recovers_a_member_reception_lost():
    # ADR-0003 demands a check that does not share co-occupancy's failure mode.
    # Vessel '2' was invisible inside the chamber, so it has no occupancy
    # interval at all and co-occupancy cannot see it -- but its outbound lock
    # queue line crossing was measured by line geometry and is still there.
    occupancy = _occupancy([('1', CHAMBER, '2026-11-20 12:00:00', '2026-11-20 12:20:00')])
    line_crossing_exits = pd.DataFrame([
        {'MMSI': '1', 'lock_chamber': CHAMBER, 'exit_time': pd.Timestamp('2026-11-20 12:22:00')},
        {'MMSI': '2', 'lock_chamber': CHAMBER, 'exit_time': pd.Timestamp('2026-11-20 12:23:00')},
    ])

    lockages = infer_lockages(occupancy)
    independent = detect_exit_bursts(
        line_crossing_exits, burst_gap_minutes=5.0, chamber_name_col='lock_chamber'
    )

    assert set(lockages['MMSI']) == {'1'}, "co-occupancy never saw vessel 2"
    assert independent['exit_burst_id'].nunique() == 1
    assert set(independent['MMSI']) == {'1', '2'}, "the line-crossing signal still has both"

    agreement = score_lockage_agreement(lockages, independent)
    assert agreement.n_vessel_pairs_sharing_lockage == 0
    assert agreement.n_vessel_pairs_sharing_exit_burst == 1
    assert agreement.agreement == pytest.approx(0.0), \
        "the independent signal disagrees, which is exactly what it is for"
