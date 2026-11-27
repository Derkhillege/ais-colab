"""
Attributing a vessel passage to the lock chamber that served it.

This is the join ADR-0001 insists be made explicitly. EuRIS's Type-3 lock queue
lines attach to a *lock complex* -- 482 complexes, one pair of lines each, none
matching a chamber -- while EURIS publishes an average passing duration per
*lock chamber*. Nothing upstream documents how it gets from the one to the
other, so this module reconstructs the step rather than assuming it away, and
labels what it cannot attribute instead of quietly analysing a subset.

Chamber areas are published for only 405 of 548 Dutch chambers
(docs/euris_passage_lines.md), so an unattributed passage is an expected
outcome, not an error.
"""

import geopandas as gpd
import pandas as pd

from .events import detect_polygon_entry_exit
from .lock_reference import LockReference

CHAMBER_NAME_COL = 'ObjectName'

ATTRIBUTED = 'attributed'
UNATTRIBUTED = 'unattributed'

ATTRIBUTION_COLUMNS = [
    'lock_chamber', 'attribution_status', 'n_chamber_candidates',
    'chamber_entry_time', 'chamber_exit_time',
]

ATTRIBUTION_DTYPES = {
    'lock_chamber': 'object',
    'attribution_status': 'object',
    'n_chamber_candidates': 'int64',
    'chamber_entry_time': 'datetime64[ns]',
    'chamber_exit_time': 'datetime64[ns]',
}

ATTRIBUTION_SUMMARY_DTYPES = {
    'lock_complex': 'object',
    'n_passages': 'int64',
    'n_attributed': 'int64',
    'n_unattributed': 'int64',
    'attributed_share': 'float64',
}


def attribute_passages_to_chambers(
    passages: pd.DataFrame,
    segments_gdf: gpd.GeoDataFrame,
    reference: LockReference,
    merge_gap_minutes: float = 10.0,
    chamber_name_col: str = CHAMBER_NAME_COL,
) -> pd.DataFrame:
    """
    Add the lock chamber that served each passage, or say that none could be found.

    A passage is attributed to the chamber the vessel was inside while it was
    between the complex's lock queue lines. `merge_gap_minutes` is passed
    straight to the polygon detector: AIS reception inside a chamber is poor
    enough that a stationary vessel flickers across the boundary, and without
    merging one visit reads as a burst of short ones.

    Where a vessel occupied more than one chamber inside the same passage, the
    chamber with the **longest occupancy overlapping the passage** wins, ties
    broken by chamber name so the result is deterministic and reproducible.
    `n_chamber_candidates` reports how many were in the running, so a reviewer
    can find the cases where the rule had to choose.

    Only the chambers of this complex are considered, since EuRIS models
    Volkerak as two complexes and a neighbour's chamber must not attract this
    complex's passages.
    """
    attribution = {c: [] for c in ATTRIBUTION_COLUMNS}

    occupancy = _chamber_occupancy(segments_gdf, reference, merge_gap_minutes, chamber_name_col)

    for _, passage in passages.iterrows():
        candidates = _candidates_for(passage, occupancy, chamber_name_col)
        if not candidates:
            attribution['lock_chamber'].append(None)
            attribution['attribution_status'].append(UNATTRIBUTED)
            attribution['n_chamber_candidates'].append(0)
            attribution['chamber_entry_time'].append(pd.NaT)
            attribution['chamber_exit_time'].append(pd.NaT)
            continue
        # Longest overlap first, then chamber name: deterministic either way.
        best = sorted(candidates, key=lambda c: (-c['overlap_s'], c['lock_chamber']))[0]
        attribution['lock_chamber'].append(best['lock_chamber'])
        attribution['attribution_status'].append(ATTRIBUTED)
        attribution['n_chamber_candidates'].append(len(candidates))
        attribution['chamber_entry_time'].append(best['entry_time'])
        attribution['chamber_exit_time'].append(best['exit_time'])

    out = passages.copy().reset_index(drop=True)
    for column in ATTRIBUTION_COLUMNS:
        out[column] = pd.Series(attribution[column], dtype='object')
    return out.astype(ATTRIBUTION_DTYPES)


def _chamber_occupancy(segments_gdf, reference, merge_gap_minutes, chamber_name_col):
    """Lock chamber occupancy intervals per vessel, with reception flicker merged."""
    if reference.chamber_areas.empty or segments_gdf.empty:
        return pd.DataFrame(columns=['MMSI', chamber_name_col, 'entry_time', 'exit_time'])
    if chamber_name_col not in reference.chamber_areas.columns:
        raise KeyError(
            f"chamber areas are missing the chamber name column {chamber_name_col!r}. "
            f"Available: {list(reference.chamber_areas.columns)}"
        )
    return detect_polygon_entry_exit(
        segments_gdf,
        reference.chamber_areas,
        polygon_id_col=chamber_name_col,
        merge_gap_minutes=merge_gap_minutes,
    )


def _candidates_for(passage, occupancy, chamber_name_col) -> list:
    """Chamber occupancies of this vessel that overlap this passage's window."""
    if occupancy.empty:
        return []
    start = passage['entry_time']
    # An entry_only passage has no exit crossing, so its window stays open: the
    # vessel is still between the lines as far as the data goes.
    end = passage['exit_time'] if pd.notna(passage['exit_time']) else pd.Timestamp.max

    mine = occupancy[occupancy['MMSI'] == passage['MMSI']]
    candidates = []
    for _, visit in mine.iterrows():
        visit_start = pd.Timestamp(visit['entry_time'])
        visit_end = pd.Timestamp(visit['exit_time']) if pd.notna(visit['exit_time']) else end
        overlap_s = (min(visit_end, end) - max(visit_start, start)).total_seconds()
        if overlap_s > 0:
            candidates.append({
                'lock_chamber': visit[chamber_name_col],
                'entry_time': visit_start,
                'exit_time': pd.Timestamp(visit['exit_time']) if pd.notna(visit['exit_time']) else pd.NaT,
                'overlap_s': overlap_s,
            })
    return candidates


def summarise_chamber_attribution(attributed_passages: pd.DataFrame) -> pd.DataFrame:
    """
    How much of each lock complex's traffic could be attributed to a chamber.

    The reach of any chamber-level result is exactly this share, so it is
    reported rather than left to be inferred from the row count.
    """
    rows = []
    if not attributed_passages.empty:
        for complex_name, group in attributed_passages.groupby('lock_complex', sort=True):
            n_attributed = int((group['attribution_status'] == ATTRIBUTED).sum())
            n_passages = int(len(group))
            rows.append({
                'lock_complex': complex_name,
                'n_passages': n_passages,
                'n_attributed': n_attributed,
                'n_unattributed': n_passages - n_attributed,
                'attributed_share': n_attributed / n_passages,
            })
    if not rows:
        return pd.DataFrame({c: pd.Series(dtype=d) for c, d in ATTRIBUTION_SUMMARY_DTYPES.items()})
    return pd.DataFrame(rows).astype(ATTRIBUTION_SUMMARY_DTYPES)
