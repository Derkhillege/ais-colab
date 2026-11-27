import pandas as pd
import pytest
from ais_shader.lock_durations import add_locking_duration

CHAMBER = 'Westkolk'


def _passage(mmsi, chamber_entry, chamber_exit, passing_duration_s=500.0, chamber=CHAMBER):
    return {
        'lock_complex': 'Volkeraksluizen',
        'MMSI': mmsi,
        'lock_chamber': chamber,
        'attribution_status': 'attributed' if chamber else 'unattributed',
        'chamber_entry_time': pd.Timestamp(chamber_entry) if chamber_entry else pd.NaT,
        'chamber_exit_time': pd.Timestamp(chamber_exit) if chamber_exit else pd.NaT,
        'passing_duration_s': passing_duration_s,
    }


def _occupancy(mmsi, entry, exit_time, lockage_id, chamber=CHAMBER):
    return {
        'MMSI': mmsi,
        'ObjectName': chamber,
        'entry_time': pd.Timestamp(entry),
        'exit_time': pd.Timestamp(exit_time) if exit_time else pd.NaT,
        'lockage_id': lockage_id,
    }


def test_vessels_sharing_a_lockage_share_one_locking_duration():
    # Locking duration runs from all vessels being aboard (the last entry,
    # 12:05:00) until the last stern clears the exit gate (the last exit,
    # 12:25:00): 1200s, and it is a property of the lockage, so both vessels
    # carry the same value.
    passages = pd.DataFrame([
        _passage('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        _passage('2', '2026-11-20 12:05:00', '2026-11-20 12:25:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00', 'Westkolk#0001'),
        _occupancy('2', '2026-11-20 12:05:00', '2026-11-20 12:25:00', 'Westkolk#0001'),
    ])

    out = add_locking_duration(passages, lockages)

    assert set(out['lockage_id']) == {'Westkolk#0001'}
    assert out['locking_duration_s'].nunique() == 1
    assert out['locking_duration_s'].iloc[0] == pytest.approx(1200.0)


def test_vessels_in_different_lockages_get_different_durations():
    passages = pd.DataFrame([
        _passage('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00'),
        _passage('2', '2026-11-20 13:00:00', '2026-11-20 13:10:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00', 'Westkolk#0001'),
        _occupancy('2', '2026-11-20 13:00:00', '2026-11-20 13:10:00', 'Westkolk#0002'),
    ])

    out = add_locking_duration(passages, lockages)

    assert out['lockage_id'].nunique() == 2
    by_mmsi = out.set_index('MMSI')
    assert by_mmsi.loc['1', 'locking_duration_s'] == pytest.approx(1200.0)
    assert by_mmsi.loc['2', 'locking_duration_s'] == pytest.approx(600.0)


def test_failed_inference_yields_null_lockage_and_null_locking_duration():
    # The vessel was attributed to a chamber but its membership could not be
    # inferred: ADR-0003's fallback is a null, not a guess.
    passages = pd.DataFrame([_passage('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00')])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00', None),
    ])

    out = add_locking_duration(passages, lockages)

    row = out.iloc[0]
    assert pd.isna(row['lockage_id'])
    assert pd.isna(row['locking_duration_s'])


def test_a_null_lockage_never_invalidates_the_passing_duration():
    passages = pd.DataFrame([_passage('1', None, None, passing_duration_s=500.0, chamber=None)])
    lockages = pd.DataFrame(columns=['MMSI', 'ObjectName', 'entry_time', 'exit_time', 'lockage_id'])

    out = add_locking_duration(passages, lockages)

    row = out.iloc[0]
    assert pd.isna(row['locking_duration_s'])
    assert row['passing_duration_s'] == pytest.approx(500.0), \
        "the decomposition degrades to passing duration alone, it does not vanish"


def test_operating_duration_is_not_claimed():
    # GLOSSARY.md: operating duration is locking duration excluding the time
    # vessels take to leave, and AIS cannot separate the two. Reporting it
    # would be inventing a quantity.
    passages = pd.DataFrame([_passage('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00')])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:00:00', '2026-11-20 12:20:00', 'Westkolk#0001'),
    ])

    out = add_locking_duration(passages, lockages)

    assert 'operating_duration_s' not in out.columns


def test_empty_input_returns_a_typed_empty_result():
    passages = pd.DataFrame(columns=['lock_complex', 'MMSI', 'lock_chamber', 'attribution_status',
                                     'chamber_entry_time', 'chamber_exit_time', 'passing_duration_s'])
    lockages = pd.DataFrame(columns=['MMSI', 'ObjectName', 'entry_time', 'exit_time', 'lockage_id'])

    out = add_locking_duration(passages, lockages)

    assert len(out) == 0
    assert 'lockage_id' in out.columns
    assert 'locking_duration_s' in out.columns
