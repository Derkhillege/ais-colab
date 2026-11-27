"""
The Richtlijnen Vaarwegen duration decomposition, as far as AIS can supply it.

GLOSSARY.md records the decomposition this module fills in: passing duration =
waiting duration + lay-by duration + locking duration. Each quantity is defined
only relative to the method that bounded its clocks, and the boundaries this
module cannot observe are recorded rather than approximated silently.

Locking duration is a property of a *lockage*, not of a vessel, so every vessel
in a lockage shares one value. Where lockage inference failed, the value is
null: ADR-0003 fixes that fallback deliberately, because a decomposition built
on a guessed grouping would be worse than no decomposition at all.

Operating duration is NOT derived here. It is locking duration excluding the
time vessels take to leave, and AIS position data cannot separate the two.
"""

import pandas as pd

CHAMBER_NAME_COL = 'ObjectName'

LOCKING_DURATION_COLUMNS = ['lockage_id', 'locking_duration_s']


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
