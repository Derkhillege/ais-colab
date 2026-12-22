"""
The Richtlijnen Vaarwegen duration decomposition, as far as AIS can supply it.

docs/GLOSSARY.md records the decomposition this module fills in: passing duration =
waiting duration + lay-by duration + locking duration. Each quantity is defined
only relative to the method that bounded its clocks, and the boundaries this
module cannot observe are recorded rather than approximated silently.

Locking duration is a property of a *lockage*, not of a vessel, so every vessel
in a lockage shares one value. Where lockage inference failed, the value is
null: that fallback is deliberate, because a decomposition built
on a guessed grouping would be worse than no decomposition at all.

Operating duration is NOT derived here. It is locking duration excluding the
time vessels take to leave, and AIS position data cannot separate the two.
"""

import pandas as pd

from .lock_reference import CHAMBER_NAME_COL
from .lockages import LOCKAGE_UNDER_DETECTION_BIAS


LOCKING_DURATION_COLUMNS = ['lockage_id', 'locking_duration_s']

# The tolerance within which the decomposition is checked to add up. The parts
# are differences between recorded instants, so only float rounding separates
# their sum from the whole.
DECOMPOSITION_TOLERANCE_S = 1.0

# The requirement is that measurement boundaries be derived from observed vessel
# behaviour. Arrival here is NOT that: it is the crossing of an externally
# configured lock queue line, which is the very thing that requirement contrasts
# itself with. Flagged rather than asserted away.
ARRIVAL_IS_AN_EXTERNALLY_CONFIGURED_BOUNDARY = (
    "arrival is proxied by the crossing of EuRIS's configured lock queue line, 500 m out, not by "
    "observed vessel behaviour at the lock itself: this satisfies the requirement to detect waits under 15 minutes (waits "
    "under 15 minutes are still detected, having no mooring to key on) but NOT the requirement that boundaries come from observed behaviour, which "
    "asks for boundaries derived from behaviour rather than from a configured line"
)

# The inbound 500 m run is inside the waiting clock and cannot be separated from
# genuine waiting without a boundary at the lock itself. Proxy bias must be
# reported rather than absorbed, so the direction is stated here: the
# outbound run is quarantined as post_lockage_run_s, while the inbound one
# inflates waiting duration, and with it total waiting duration -- the quantity
# the Dutch 30-minute service norm applies to.
WAITING_INCLUDES_THE_APPROACH_RUN = (
    "waiting duration is an UPPER bound: it includes the inbound run from the lock queue line to "
    "the lock, which cannot be separated from waiting without a boundary at the lock itself. The "
    "outbound equivalent is reported separately as post_lockage_run_s, so the two ends of the "
    "proxy are treated asymmetrically by necessity, not by choice. Total waiting duration inherits "
    "the same upward bias, and the 30-minute norm applies to that quantity"
)


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def add_locking_duration(
    attributed_passages: pd.DataFrame,
    lockages: pd.DataFrame,
    chamber_name_col: str = CHAMBER_NAME_COL,
) -> pd.DataFrame:
    """
    Add each passage's lockage and the locking duration that lockage took.

    Locking duration is bounded as Richtlijnen Vaarwegen bounds it: from all
    vessels being aboard and the gates able to close -- the LAST entry into the
    chamber -- until the last vessel's stern clears the exit-side gate, the LAST
    exit from it. Every member of the lockage therefore carries the same value,
    because that is what the quantity means.

    A passage whose vessel could not be placed in a lockage gets a null
    `lockage_id` and a null `locking_duration_s`, and its passing duration is
    left untouched. That is the designed degradation: the analysis falls back to
    passing duration alone rather than reporting a decomposition it cannot
    support.
    """
    _require_columns(
        attributed_passages,
        ['MMSI', 'lock_chamber', 'chamber_entry_time'],
        "attributed_passages",
    )

    durations = _locking_duration_per_lockage(lockages)
    membership = _membership(lockages, chamber_name_col)

    lockage_ids, locking_durations = [], []
    for _, passage in attributed_passages.iterrows():
        key = (passage['MMSI'], passage['lock_chamber'], pd.Timestamp(passage['chamber_entry_time']))
        lockage_id = membership.get(key)
        lockage_ids.append(lockage_id)
        locking_durations.append(durations.get(lockage_id, float('nan')))

    out = attributed_passages.copy().reset_index(drop=True)
    out['lockage_id'] = pd.Series(lockage_ids, dtype='object')
    out['locking_duration_s'] = pd.Series(locking_durations, dtype='float64')
    # The bias belongs where it is acted on, not only on the agreement
    # report: under-detected membership moves the all-aboard instant later,
    # which shortens waiting duration and lengthens locking duration.
    out['locking_caveat'] = LOCKAGE_UNDER_DETECTION_BIAS
    return out


def _membership(lockages: pd.DataFrame, chamber_name_col: str) -> dict:
    """(vessel, chamber, chamber entry instant) -> lockage id, for the inferred members."""
    if lockages.empty:
        return {}
    _require_columns(lockages, ['MMSI', chamber_name_col, 'entry_time', 'lockage_id'], "lockages")
    placed = lockages[lockages['lockage_id'].notna()]
    return {
        (row['MMSI'], row[chamber_name_col], pd.Timestamp(row['entry_time'])): row['lockage_id']
        for _, row in placed.iterrows()
    }


def _locking_duration_per_lockage(lockages: pd.DataFrame) -> dict:
    """One duration per lockage: last entry to last exit."""
    if lockages.empty:
        return {}
    _require_columns(lockages, ['entry_time', 'exit_time', 'lockage_id'], "lockages")
    placed = lockages[lockages['lockage_id'].notna()]
    durations = {}
    for lockage_id, members in placed.groupby('lockage_id', sort=True):
        if members['exit_time'].isna().any():
            # A member whose exit was never seen leaves the far boundary of the
            # lockage unknown, so the duration is not measurable.
            durations[lockage_id] = float('nan')
            continue
        all_aboard = pd.Timestamp(members['entry_time'].max())
        last_stern_clear = pd.Timestamp(members['exit_time'].max())
        durations[lockage_id] = (last_stern_clear - all_aboard).total_seconds()
    return durations


def add_waiting_duration(
    passages_with_lockage: pd.DataFrame,
    lockages: pd.DataFrame,
    chamber_name_col: str = CHAMBER_NAME_COL,
) -> pd.DataFrame:
    """
    Add waiting duration, and total waiting duration, per passage.

    Richtlijnen Vaarwegen runs the waiting clock from arrival at the lock until
    locking begins, which means the time a vessel spends entering the chamber is
    waiting, not locking.

    Arrival is the inbound lock queue line crossing that opened the passage. That
    is an externally configured boundary, NOT behaviour observed at the lock, so
    it does not meet the requirement that boundaries be derived from observed behaviour; it is chosen because RVW 4.6.8 notes
    that waits under 15 minutes produce no mooring at all, so keying on a mooring
    would systematically lose exactly the short waits that the requirement to detect waits under 15 minutes calls for. Both
    the conflict and the bias it introduces are carried on every row rather than
    left implicit -- see ARRIVAL_IS_AN_EXTERNALLY_CONFIGURED_BOUNDARY and
    WAITING_INCLUDES_THE_APPROACH_RUN.

    Locking begins when the last vessel of the lockage is aboard, the same
    boundary `add_locking_duration` uses, so the two quantities meet rather than
    overlapping or leaving a gap.

    `total_waiting_duration_s` is waiting plus lay-by duration -- the quantity
    the Dutch 30-minute service norm applies to. Until lay-by is derived (it
    needs the overligger test), it equals waiting duration for vessels that
    joined a lockage.
    """
    starts = lockage_start_times(lockages)

    waiting, total_waiting = [], []
    for _, passage in passages_with_lockage.iterrows():
        lockage_id = passage.get('lockage_id')
        arrival = passage.get('entry_time')
        start = starts.get(lockage_id)
        if lockage_id is None or pd.isna(lockage_id) or start is None or pd.isna(arrival):
            waiting.append(float('nan'))
            total_waiting.append(float('nan'))
            continue
        seconds = (start - pd.Timestamp(arrival)).total_seconds()
        existing_lay_by = passage.get('lay_by_duration_s')
        lay_by = float(existing_lay_by) if pd.notna(existing_lay_by) else 0.0
        waiting.append(seconds)
        total_waiting.append(seconds + lay_by)

    out = passages_with_lockage.copy().reset_index(drop=True)
    out['waiting_duration_s'] = pd.Series(waiting, dtype='float64')
    out['total_waiting_duration_s'] = pd.Series(total_waiting, dtype='float64')
    out['waiting_caveat'] = WAITING_INCLUDES_THE_APPROACH_RUN
    out['arrival_caveat'] = ARRIVAL_IS_AN_EXTERNALLY_CONFIGURED_BOUNDARY
    return out


def lockage_start_times(lockages: pd.DataFrame) -> dict:
    """
    When each lockage began: the instant its last vessel was aboard.

    This is the boundary Richtlijnen Vaarwegen closes the waiting clock at and
    opens the locking clock at, so both quantities read it from here.
    """
    if lockages.empty:
        return {}
    _require_columns(lockages, ['entry_time', 'lockage_id'], "lockages")
    placed = lockages[lockages['lockage_id'].notna()]
    return {
        lockage_id: pd.Timestamp(members['entry_time'].max())
        for lockage_id, members in placed.groupby('lockage_id', sort=True)
    }


def lockage_end_times(lockages: pd.DataFrame) -> dict:
    """When each lockage ended: the last vessel's stern clearing the exit gate."""
    if lockages.empty:
        return {}
    _require_columns(lockages, ['exit_time', 'lockage_id'], "lockages")
    placed = lockages[lockages['lockage_id'].notna()]
    ends = {}
    for lockage_id, members in placed.groupby('lockage_id', sort=True):
        ends[lockage_id] = (
            pd.NaT if members['exit_time'].isna().any()
            else pd.Timestamp(members['exit_time'].max())
        )
    return ends


def _chamber_of_lockage(lockages: pd.DataFrame, chamber_name_col: str) -> dict:
    placed = lockages[lockages['lockage_id'].notna()] if not lockages.empty else lockages
    if placed.empty:
        return {}
    return {
        lockage_id: members[chamber_name_col].iloc[0]
        for lockage_id, members in placed.groupby('lockage_id', sort=True)
    }


def add_lay_by_duration(
    passages_with_waiting: pd.DataFrame,
    lockages: pd.DataFrame,
    chamber_name_col: str = CHAMBER_NAME_COL,
) -> pd.DataFrame:
    """
    Identify overliggers and measure their lay-by duration.

    An *overligger* could not join the first lockage after it arrived and had to
    wait a further cycle. It is identified here as a vessel that had arrived at
    the lock before a lockage of its chamber began, yet is not a member of that
    lockage -- the gates closed in front of it. Lay-by duration then runs from
    that missed lockage's start until the lockage it does join begins, which is
    how Richtlijnen Vaarwegen bounds the quantity.

    Deriving the status from the missed lockage, rather than from which mooring
    space the vessel occupied, is deliberate: docs/GLOSSARY.md keeps the forming-up
    area and the waiting area distinct, and no area geometry is consulted here,
    so the two cannot be conflated.

    Lay-by splits the waiting interval instead of adding to it -- RVW runs the
    waiting clock until locking *or lay-by* begins -- so waiting duration is
    re-cut to end at the missed lockage and total waiting duration is unchanged.

    `post_lockage_run_s` is the proxy residual this method cannot avoid: the
    stretch from the chamber exit out to the lock queue line, which RVW's
    decomposition does not contain because its clock stops at the gate. It is
    reported rather than absorbed, so the decomposition adds up honestly and
    the proxy's contribution stays visible.

    A vessel that joined the first available lockage has a lay-by duration of
    zero -- it waited no extra cycle. A vessel whose membership is unknown has a
    null one, because nothing is known either way.
    """
    starts = lockage_start_times(lockages)
    ends = lockage_end_times(lockages)
    chambers = _chamber_of_lockage(lockages, chamber_name_col)

    is_overligger, lay_by, waiting, total_waiting, post_lockage_run = [], [], [], [], []
    for _, passage in passages_with_waiting.iterrows():
        lockage_id = passage.get('lockage_id')
        arrival = passage.get('entry_time')
        joined_start = starts.get(lockage_id)
        if lockage_id is None or pd.isna(lockage_id) or joined_start is None or pd.isna(arrival):
            is_overligger.append(pd.NA)
            lay_by.append(float('nan'))
            waiting.append(passage.get('waiting_duration_s', float('nan')))
            total_waiting.append(passage.get('total_waiting_duration_s', float('nan')))
            post_lockage_run.append(float('nan'))
            continue

        arrival_ts = pd.Timestamp(arrival)
        chamber = chambers.get(lockage_id)
        missed = sorted(
            start for other_id, start in starts.items()
            if other_id != lockage_id
            and chambers.get(other_id) == chamber
            and arrival_ts < start < joined_start
        )
        if missed:
            lay_by_start = missed[0]
            is_overligger.append(True)
            lay_by_s = (joined_start - lay_by_start).total_seconds()
            waiting_s = (lay_by_start - arrival_ts).total_seconds()
        else:
            is_overligger.append(False)
            lay_by_s = 0.0
            waiting_s = (joined_start - arrival_ts).total_seconds()

        lay_by.append(lay_by_s)
        waiting.append(waiting_s)
        total_waiting.append(waiting_s + lay_by_s)

        end = ends.get(lockage_id)
        exit_crossing = passage.get('exit_time')
        post_lockage_run.append(
            (pd.Timestamp(exit_crossing) - end).total_seconds()
            if end is not None and pd.notna(end) and pd.notna(exit_crossing)
            else float('nan')
        )

    out = passages_with_waiting.copy().reset_index(drop=True)
    out['is_overligger'] = pd.Series(is_overligger, dtype='boolean')
    out['lay_by_duration_s'] = pd.Series(lay_by, dtype='float64')
    out['waiting_duration_s'] = pd.Series(waiting, dtype='float64')
    out['total_waiting_duration_s'] = pd.Series(total_waiting, dtype='float64')
    out['post_lockage_run_s'] = pd.Series(post_lockage_run, dtype='float64')
    return out
