"""
Vessel passages past a lock complex, clocked on EuRIS's own passage lines.

This is the EURIS method reproduced rather than approximated: ADR-0001 adopts
line-crossing geometry as the operational layer because it is the only one of
the three methods AIS position data can reproduce, and the Type-3 lock queue
lines ship in the EuRIS export, so the clock starts and stops exactly where
EURIS starts and stops it.

The clock here is the *lock complex* clock, which is the level the passage lines
support: they attach to complexes, never to chambers. Attributing a passage to a
lock chamber is the separate, explicit join ADR-0001 requires be made visible,
and it is not done here.

Vocabulary follows docs/GLOSSARY.md. A *passage* is a vessel's act of getting past a
lock -- not the routing-graph sense Rijkswaterstaat's fis-crawler uses for an
edge through a structure.
"""

import geopandas as gpd
import pandas as pd

from .events import detect_line_crossings
from .lock_reference import LockReference

# The Richtlijnen Vaarwegen clock boundaries that line-crossing geometry cannot
# observe. ADR-0002 requires this recorded per method so that a divergence
# attributable to our proxy is never reported as a finding about the method.
EURIS_UNPROXIED_BOUNDARIES = (
    'gates_closing,all_vessels_aboard,stern_clearing_exit_gate,mooring_at_mooring_structure'
)

PASSAGE_COLUMNS = [
    'lock_complex', 'lock_complex_isrs', 'method', 'offset_m', 'MMSI',
    'direction', 'entry_passage_id', 'exit_passage_id',
    'entry_time', 'exit_time', 'passing_duration_s',
    'passage_status', 'unproxied_boundaries',
]

PASSAGE_DTYPES = {
    'lock_complex': 'object',
    'lock_complex_isrs': 'object',
    'method': 'object',
    'offset_m': 'float64',
    'MMSI': 'object',
    'direction': 'object',
    'entry_passage_id': 'object',
    'exit_passage_id': 'object',
    'entry_time': 'datetime64[ns]',
    'exit_time': 'datetime64[ns]',
    'passing_duration_s': 'float64',
    'passage_status': 'object',
    'unproxied_boundaries': 'object',
}

# A passage whose exit crossing never arrived, because the AIS window ended
# while the vessel was still between the lines.
STATUS_COMPLETE = 'complete'
STATUS_ENTRY_ONLY = 'entry_only'


def compute_complex_passages(
    segments_gdf: gpd.GeoDataFrame,
    reference: LockReference,
    method: str = 'euris',
    unproxied_boundaries: str = EURIS_UNPROXIED_BOUNDARIES,
) -> pd.DataFrame:
    """
    One row per vessel passage past a lock complex, with its passing duration.

    A passage is a crossing of one of the complex's two lock queue lines
    followed by a crossing of the other one: the vessel got past the complex.
    Both instants are the interpolated crossing times, so the duration is
    measured where the vessel actually met the line rather than at whichever AIS
    segment happened to straddle it.

    Two cases are deliberately not passages, and are distinguished from each
    other rather than both dropped:

    - A vessel that crosses one line and then recrosses *the same* line the
      other way turned back short of the complex. It never passed the lock, so
      it yields no row at all.
    - A vessel that crosses one line and is still between them when the data
      runs out yields a row with `passage_status` `entry_only` and a null
      passing duration. Dropping it would quietly bias the distribution towards
      vessels that happened to finish inside the window.

    `offset_m` comes from the reference layer, which reads it from the published
    lines, because ADR-0002's internal-ambiguity test varies exactly that value.
    """
    crossings = detect_line_crossings(segments_gdf, reference.passage_lines)

    rows = []
    if not crossings.empty:
        ordered = crossings.sort_values('event_time')
        for mmsi, vessel_crossings in ordered.groupby('MMSI', sort=True):
            entry = None
            for _, crossing in vessel_crossings.iterrows():
                if entry is None:
                    entry = crossing
                elif crossing['PassageId'] != entry['PassageId']:
                    rows.append(_passage(mmsi, entry, crossing, reference, method, unproxied_boundaries))
                    entry = None
                elif crossing['direction'] != entry['direction']:
                    # Recrossed the same line the other way: turned back.
                    entry = None
                else:
                    entry = crossing
            if entry is not None:
                rows.append(_passage(mmsi, entry, None, reference, method, unproxied_boundaries))

    if not rows:
        return pd.DataFrame({c: pd.Series(dtype=d) for c, d in PASSAGE_DTYPES.items()})
    return pd.DataFrame(rows, columns=PASSAGE_COLUMNS).astype(PASSAGE_DTYPES)


def _passage(mmsi, entry, exit_crossing, reference: LockReference, method: str,
             unproxied_boundaries: str) -> dict:
    entry_time = pd.Timestamp(entry['event_time'])
    if exit_crossing is None:
        exit_time = pd.NaT
        passing_duration_s = float('nan')
        exit_passage_id = None
        status = STATUS_ENTRY_ONLY
    else:
        exit_time = pd.Timestamp(exit_crossing['event_time'])
        passing_duration_s = (exit_time - entry_time).total_seconds()
        exit_passage_id = exit_crossing['PassageId']
        status = STATUS_COMPLETE

    return {
        'lock_complex': reference.lock_complex,
        'lock_complex_isrs': reference.lock_complex_isrs,
        'method': method,
        'offset_m': float(reference.offset_m),
        'MMSI': mmsi,
        'direction': entry['direction'],
        'entry_passage_id': entry['PassageId'],
        'exit_passage_id': exit_passage_id,
        'entry_time': entry_time,
        'exit_time': exit_time,
        'passing_duration_s': passing_duration_s,
        'passage_status': status,
        'unproxied_boundaries': unproxied_boundaries,
    }
