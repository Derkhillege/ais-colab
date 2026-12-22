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
    # inferred: the fallback is a null, not a guess.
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
    # docs/GLOSSARY.md: operating duration is locking duration excluding the time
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


# --- Waiting duration -------------------------------------------

from ais_shader.lock_durations import add_waiting_duration  # noqa: E402


def _arrived(mmsi, arrival, chamber_entry, chamber_exit, exit_crossing,
             passing_duration_s=None, chamber=CHAMBER):
    arrival_ts = pd.Timestamp(arrival)
    exit_ts = pd.Timestamp(exit_crossing)
    row = _passage(mmsi, chamber_entry, chamber_exit, chamber=chamber)
    row['entry_time'] = arrival_ts
    row['exit_time'] = exit_ts
    row['passing_duration_s'] = (
        passing_duration_s if passing_duration_s is not None
        else (exit_ts - arrival_ts).total_seconds()
    )
    row['unproxied_boundaries'] = (
        'gates_closing,all_vessels_aboard,stern_clearing_exit_gate,mooring_at_mooring_structure'
    )
    return row


def test_waiting_duration_runs_from_arrival_to_the_start_of_its_lockage():
    # Arrives at the lock (crosses the queue line) at 12:00:00. The lockage it
    # joins starts when the last vessel is aboard, 12:20:00. Waiting is 1200s.
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
        _occupancy('9', '2026-11-20 12:20:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
    ])
    with_locking = add_locking_duration(passages, lockages)

    out = add_waiting_duration(with_locking, lockages)

    assert out.iloc[0]['waiting_duration_s'] == pytest.approx(1200.0)


def test_waiting_duration_includes_the_time_spent_entering_the_chamber():
    # This vessel entered the chamber at 12:10 but the lockage did not start
    # until 12:20. Richtlijnen Vaarwegen runs the waiting clock until locking
    # begins, so those 10 minutes are waiting, not locking.
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
        _occupancy('9', '2026-11-20 12:20:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
    ])

    out = add_waiting_duration(add_locking_duration(passages, lockages), lockages)

    own_chamber_entry_wait = 600.0  # 12:00 -> 12:10, the wrong boundary
    assert out.iloc[0]['waiting_duration_s'] != pytest.approx(own_chamber_entry_wait)
    assert out.iloc[0]['waiting_duration_s'] == pytest.approx(1200.0)


def test_a_wait_shorter_than_fifteen_minutes_is_still_detected():
    # RVW 4.6.8 notes such waits produce no mooring at all, so a method keyed
    # on mooring loses them entirely. 8 minutes must survive here.
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:05:00',
                 '2026-11-20 12:30:00', '2026-11-20 12:35:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:05:00', '2026-11-20 12:30:00', 'Westkolk#0001'),
        _occupancy('9', '2026-11-20 12:08:00', '2026-11-20 12:30:00', 'Westkolk#0001'),
    ])

    out = add_waiting_duration(add_locking_duration(passages, lockages), lockages)

    waiting = out.iloc[0]['waiting_duration_s']
    assert waiting == pytest.approx(480.0)
    assert 0 < waiting < 900.0, "a sub-15-minute wait is reported, not rounded away"


def test_total_waiting_duration_is_reported_as_its_own_quantity():
    # The 30-minute Dutch service norm applies to this quantity, not to
    # passing duration (docs/GLOSSARY.md).
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
    ])

    out = add_waiting_duration(add_locking_duration(passages, lockages), lockages)

    row = out.iloc[0]
    assert row['total_waiting_duration_s'] == pytest.approx(row['waiting_duration_s'])


def test_the_unproxied_boundary_record_survives_into_the_duration_stage():
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
    ])

    out = add_waiting_duration(add_locking_duration(passages, lockages), lockages)

    assert 'mooring_at_mooring_structure' in out.iloc[0]['unproxied_boundaries'], \
        "arrival is proxied by a line crossing, and the unobserved boundary stays named"


def test_an_unknown_lockage_leaves_waiting_duration_null():
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([_occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', None)])

    out = add_waiting_duration(add_locking_duration(passages, lockages), lockages)

    row = out.iloc[0]
    assert pd.isna(row['waiting_duration_s'])
    assert row['passing_duration_s'] == pytest.approx(2700.0), "passing duration survives"


# --- Lay-by duration and overliggers ----------------------------

from ais_shader.lock_durations import (  # noqa: E402
    DECOMPOSITION_TOLERANCE_S, add_lay_by_duration,
)


# An overligger: arrives 12:00, the lockage that starts at 12:20 closes its
# gates in front of it, and it joins the next one, which starts 12:45 and ends
# 13:00. It clears the outbound line at 13:05.
#   waiting  12:00 -> 12:20 = 1200s
#   lay-by   12:20 -> 12:45 = 1500s
#   locking  12:45 -> 13:00 =  900s
#   run out  13:00 -> 13:05 =  300s
#   passing  12:00 -> 13:05 = 3900s  (and 1200+1500+900+300 = 3900)
def _overligger_case():
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:40:00',
                 '2026-11-20 13:00:00', '2026-11-20 13:05:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('8', '2026-11-20 12:10:00', '2026-11-20 12:30:00', 'Westkolk#0001'),
        _occupancy('9', '2026-11-20 12:20:00', '2026-11-20 12:30:00', 'Westkolk#0001'),
        _occupancy('1', '2026-11-20 12:40:00', '2026-11-20 13:00:00', 'Westkolk#0002'),
        _occupancy('7', '2026-11-20 12:45:00', '2026-11-20 13:00:00', 'Westkolk#0002'),
    ])
    return passages, lockages


def _full_decomposition(passages, lockages):
    with_locking = add_locking_duration(passages, lockages)
    with_waiting = add_waiting_duration(with_locking, lockages)
    return add_lay_by_duration(with_waiting, lockages)


def test_an_overligger_is_identified_and_its_lay_by_measured():
    out = _full_decomposition(*_overligger_case())

    row = out.iloc[0]
    assert bool(row['is_overligger']) is True
    assert row['lay_by_duration_s'] == pytest.approx(1500.0)


def test_lay_by_splits_the_waiting_interval_rather_than_adding_to_it():
    out = _full_decomposition(*_overligger_case())

    row = out.iloc[0]
    assert row['waiting_duration_s'] == pytest.approx(1200.0), \
        "waiting now ends where lay-by begins, at the lockage it missed"
    assert row['total_waiting_duration_s'] == pytest.approx(2700.0), "1200 + 1500"


def test_the_three_named_quantities_leave_the_proxy_residual_visible():
    # docs/GLOSSARY.md decomposes passing = waiting + lay-by + locking. Our clock
    # stops at the lock queue line, 500m past the gate, so the three named
    # quantities DO NOT account for the whole passing duration here: they sum to
    # 3600s against 3900s. The 300s gap is the proxy's, and it must be
    # reported rather than absorbed into one of the named quantities.
    out = _full_decomposition(*_overligger_case())

    row = out.iloc[0]
    named = (row['waiting_duration_s'] + row['lay_by_duration_s'] + row['locking_duration_s'])
    assert named == pytest.approx(3600.0, abs=DECOMPOSITION_TOLERANCE_S)
    assert row['passing_duration_s'] == pytest.approx(3900.0, abs=DECOMPOSITION_TOLERANCE_S)
    assert named < row['passing_duration_s'], \
        "the named quantities must not silently swallow the run out to the line"
    assert row['post_lockage_run_s'] == pytest.approx(300.0, abs=DECOMPOSITION_TOLERANCE_S), \
        "and the residual is reported at its own size"
    assert named + row['post_lockage_run_s'] == pytest.approx(
        row['passing_duration_s'], abs=DECOMPOSITION_TOLERANCE_S)


def test_the_proxy_caveats_are_carried_on_every_row():
    # The requirement that boundaries come from observed behaviour is not met by a configured line, and the inbound run
    # inflates waiting duration. Both are stated on the rows, where they would
    # be acted on, not only in the module docs.
    out = _full_decomposition(*_overligger_case())

    row = out.iloc[0]
    assert 'NOT the requirement that boundaries come from observed behaviour' in row['arrival_caveat']
    assert 'UPPER bound' in row['waiting_caveat']
    assert 'under-detect' in row['locking_caveat']


def test_a_vessel_joining_the_first_available_lockage_has_zero_lay_by():
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([
        _occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', 'Westkolk#0001'),
    ])

    out = _full_decomposition(passages, lockages)

    row = out.iloc[0]
    assert row['lay_by_duration_s'] == pytest.approx(0.0), "zero, not null: it waited no extra cycle"
    assert not pd.isna(row['lay_by_duration_s'])
    assert bool(row['is_overligger']) is False


def test_unknown_lockage_membership_leaves_lay_by_null_not_zero():
    passages = pd.DataFrame([
        _arrived('1', '2026-11-20 12:00:00', '2026-11-20 12:10:00',
                 '2026-11-20 12:40:00', '2026-11-20 12:45:00'),
    ])
    lockages = pd.DataFrame([_occupancy('1', '2026-11-20 12:10:00', '2026-11-20 12:40:00', None)])

    out = _full_decomposition(passages, lockages)

    row = out.iloc[0]
    assert pd.isna(row['lay_by_duration_s']), "unknown is not zero"
    assert pd.isna(row['is_overligger'])


def test_overligger_status_needs_no_mooring_area_geometry():
    # docs/GLOSSARY.md keeps the forming-up area and the waiting area distinct:
    # occupying the latter already means a cycle was missed. Deriving
    # overligger status from the missed lockage rather than from which area the
    # vessel sat in is what keeps them from being conflated -- so no area
    # geometry is consulted at all.
    passages, lockages = _overligger_case()

    out = _full_decomposition(passages, lockages)

    assert bool(out.iloc[0]['is_overligger']) is True
    for forbidden in ['forming_up_area', 'waiting_area']:
        assert forbidden not in out.columns
