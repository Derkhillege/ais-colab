"""
Inferring lockages from lock chamber occupancy, and checking that inference.

A *lockage* is one levelling operation: the gates close, the chamber's level is
changed, the far gates open and the vessels inside leave. It carries a group of
vessels, so it is the unit any throughput measure needs -- and, as docs/GLOSSARY.md
records, it is not observable in AIS position data on its own.

ADR-0003 names this the largest single risk in the work: locking duration is a
property of a lockage rather than of a vessel, so the Richtlijnen Vaarwegen
decomposition needs vessels grouped into shared lockages, and without gate
events that grouping must be inferred. Two signals are used deliberately:

- **Co-occupancy**: vessels whose chamber occupancy intervals overlap were in
  the chamber together. This is the primary signal and it UNDER-detects, because
  poor in-chamber AIS reception loses vessels rather than inventing them.
- **Exit bursts**: vessels whose chamber exits cluster in time left together.
  This signal reads only exit instants, so it does not share co-occupancy's
  failure mode -- which is the entire reason for having it.

This module supplies the machinery and quantifies how far the two signals
agree. It does not answer ADR-0003's go/no-go question for Volkeraksluizen:
that is an empirical result, and it needs real data to be honest.
"""

from dataclasses import dataclass
from itertools import combinations
from typing import Optional

import pandas as pd

from .lock_reference import CHAMBER_NAME_COL


# ADR-0003's stated direction of error, carried with every agreement report:
# a report that did not say which way it errs could not be acted on.
LOCKAGE_UNDER_DETECTION_BIAS = (
    "co-occupancy under-detects lockage membership: AIS reception inside a lock chamber is poor "
    "enough that a vessel's occupancy interval can be missed or truncated, which drops members "
    "from a lockage rather than adding spurious ones. Treat every inferred lockage as a lower "
    "bound on its membership."
)


@dataclass(frozen=True)
class LockageAgreement:
    """
    How far co-occupancy and exit bursts agree about who shared a lockage.

    Measured over vessel *pairs* rather than groups, because a group-level
    comparison hides partial agreement: two signals can assign the same vessels
    to differently-sized groups and still agree about most pairs.

    `agreement` is the share of pairs on which the two signals concur
    (intersection over union). It is NA when neither signal found a pair, since
    there is then nothing to agree about -- not perfect agreement.
    """

    n_vessel_pairs_sharing_lockage: int
    n_vessel_pairs_sharing_exit_burst: int
    n_vessel_pairs_sharing_both: int
    agreement: float
    known_bias: str = LOCKAGE_UNDER_DETECTION_BIAS


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def infer_lockages(
    occupancy: pd.DataFrame,
    chamber_name_col: str = CHAMBER_NAME_COL,
) -> pd.DataFrame:
    """
    Group vessels into candidate lockages by overlapping lock chamber occupancy.

    Occupancies are clustered per chamber: a lockage is one chamber's levelling
    operation, so simultaneous occupancy of two chambers is two lockages. Within
    a chamber, occupancies that overlap in time join the same lockage, chained
    transitively -- A overlapping B and B overlapping C puts all three in one
    lockage, which is what a chamber filling up over several minutes looks like.

    An occupancy with no exit time is a vessel that was still in the chamber
    when the data ran out. Its membership is unknown, so it gets a null
    `lockage_id` rather than being grouped on a guess.
    """
    _require_columns(occupancy, ['MMSI', chamber_name_col, 'entry_time', 'exit_time'], "occupancy")
    out = occupancy.copy().reset_index(drop=True)
    lockage_ids: list = [None] * len(out)

    for chamber, visits in out.groupby(chamber_name_col, sort=True):
        finished = visits[visits['exit_time'].notna()].sort_values('entry_time')
        cluster_end: Optional[pd.Timestamp] = None
        cluster_index = 0
        for position, visit in finished.iterrows():
            entry = pd.Timestamp(visit['entry_time'])
            exit_time = pd.Timestamp(visit['exit_time'])
            if cluster_end is None or entry >= cluster_end:
                cluster_index += 1
                cluster_end = exit_time
            else:
                cluster_end = max(cluster_end, exit_time)
            lockage_ids[position] = f"{chamber}#{cluster_index:04d}"

    out['lockage_id'] = pd.Series(lockage_ids, dtype='object')
    return out


def detect_exit_bursts(
    exits: pd.DataFrame,
    burst_gap_minutes: float = 5.0,
    chamber_name_col: str = CHAMBER_NAME_COL,
    exit_time_col: str = 'exit_time',
) -> pd.DataFrame:
    """
    Group vessels by when they left, reading exit instants and nothing else.

    When the far gates open, the vessels aboard leave together, so their exit
    instants cluster. This reads exit times only -- never the overlap between
    occupancies -- so it can and does disagree with `infer_lockages`, and that
    disagreement is the signal.

    **Which frame you pass decides whether the check is independent.** ADR-0003
    requires a second signal that does not share co-occupancy's failure mode,
    and a vessel lost to poor in-chamber reception has no occupancy interval at
    all -- so it is missing from both signals if both are read off the same
    occupancy frame. For a genuinely independent check, pass a frame whose exit
    instants come from outside the polygon detector: the outbound lock queue
    line crossings of attributed passages (`exit_time` from `lock_passages`,
    grouped by `lock_chamber`) are measured by line geometry and survive a
    vessel being invisible inside the chamber.

    Passing the occupancy frame itself is still useful -- it catches members
    whose occupancy was recorded but whose departure did not cluster -- but it
    is a weaker check, and the limitation is this function's, not the caller's,
    to state.
    """
    _require_columns(exits, ['MMSI', chamber_name_col, exit_time_col], "exits")
    out = exits.copy().reset_index(drop=True)
    burst_ids: list = [None] * len(out)
    gap = pd.Timedelta(minutes=burst_gap_minutes)

    for chamber, visits in out.groupby(chamber_name_col, sort=True):
        left = visits[visits[exit_time_col].notna()].sort_values(exit_time_col)
        previous_exit: Optional[pd.Timestamp] = None
        burst_index = 0
        for position, visit in left.iterrows():
            exit_time = pd.Timestamp(visit[exit_time_col])
            if previous_exit is None or (exit_time - previous_exit) > gap:
                burst_index += 1
            previous_exit = exit_time
            burst_ids[position] = f"{chamber}!{burst_index:04d}"

    out['exit_burst_id'] = pd.Series(burst_ids, dtype='object')
    return out


def _pairs_sharing(frame: pd.DataFrame, group_col: str) -> set:
    pairs = set()
    if frame.empty or group_col not in frame.columns:
        return pairs
    grouped = frame[frame[group_col].notna()]
    for _, members in grouped.groupby(group_col, sort=True):
        for left, right in combinations(sorted(set(members['MMSI'])), 2):
            pairs.add((left, right))
    return pairs


def score_lockage_agreement(
    lockages: pd.DataFrame,
    exit_bursts: pd.DataFrame,
) -> LockageAgreement:
    """
    Quantify how far the two signals agree, rather than asserting that they do.

    ADR-0003 requires the check be reported: if co-occupancy and exit bursts
    disagree about who shared a lockage, that is the finding, and it is what
    decides whether the Richtlijnen Vaarwegen decomposition is satisfiable from
    AIS at all.
    """
    by_lockage = _pairs_sharing(lockages, 'lockage_id')
    by_burst = _pairs_sharing(exit_bursts, 'exit_burst_id')
    union = by_lockage | by_burst
    both = by_lockage & by_burst

    return LockageAgreement(
        n_vessel_pairs_sharing_lockage=len(by_lockage),
        n_vessel_pairs_sharing_exit_burst=len(by_burst),
        n_vessel_pairs_sharing_both=len(both),
        agreement=(len(both) / len(union)) if union else float('nan'),
    )
