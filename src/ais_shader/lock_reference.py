"""
The lock reference layer: EuRIS's own measurement geometry, per lock complex.

ADR-0001 settles that the operational layer is built on line-crossing geometry,
because that is the only one of the three methods AIS position data can
reproduce. This module supplies that geometry: the pair of Type-3 lock queue
passage lines a lock complex carries, together with the lock chamber areas that
serve it.

Vocabulary follows docs/GLOSSARY.md: a *lock complex* is the whole structure at one
location and a *lock chamber* is one basin within it. The distinction is load
bearing here, because the passage lines attach to complexes while EURIS reports
per chamber (docs/euris_passage_lines.md), so chamber attribution is an explicit
join rather than something this layer can assume away.
"""

from dataclasses import dataclass
from typing import Optional

import geopandas as gpd
import pandas as pd

# EuRIS line types, from docs/euris_passage_lines.md: 1 is fairway junctions,
# 2 the structure itself, 3 the lock queue lines the EURIS method clocks on.
LOCK_QUEUE_LINE_TYPE = 3

# The EuRIS PassageLine properties this layer reads.
PASSAGE_LINE_COLS = ['PassageId', 'Type', 'ISRS', 'ObjectName', 'Offset', 'TravelDirection']

# The column on a lock chamber area that names the complex it belongs to. EuRIS
# links chambers to their complex through `slslocode`; another source's chamber
# layer may spell it differently, hence the argument.
CHAMBER_COMPLEX_COL = 'slslocode'

# The column carrying a lock chamber's own name on a chamber area. Shared by
# every module that groups by chamber, so the spelling is declared once.
CHAMBER_NAME_COL = 'ObjectName'

LOCK_COMPLEX_INDEX_COLUMNS = [
    'lock_complex', 'lock_complex_isrs', 'offset_m',
    'n_chamber_areas', 'has_chamber_areas',
]

LOCK_COMPLEX_INDEX_DTYPES = {
    'lock_complex': 'object',
    'lock_complex_isrs': 'object',
    'offset_m': 'float64',
    'n_chamber_areas': 'int64',
    'has_chamber_areas': 'bool',
}


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


@dataclass(frozen=True)
class ChamberAreaCoverage:
    """
    How far the chamber attribution join can reach over a reference layer.

    ADR-0001 requires the step from a complex-level clock to a chamber-level
    report to be visible, so the analysis has to be able to state its own reach
    rather than silently analysing the complexes that happen to be attributable.
    """

    n_lock_complexes: int
    n_complexes_with_chamber_areas: int
    n_complexes_without_chamber_areas: int
    n_chamber_areas: int
    complexes_without_chamber_areas: list


@dataclass(frozen=True)
class LockReference:
    """
    One lock complex's measurement geometry.

    `lock_complex_isrs` is the key, not the name: EuRIS models Volkerak as two
    complexes whose names share a word, so keying on the locode is what keeps
    them distinct (docs/euris_passage_lines.md).

    `offset_m` is read from the lines themselves rather than assumed, because it
    is the design choice ADR-0002's internal-ambiguity test varies.
    """

    lock_complex: str
    lock_complex_isrs: str
    offset_m: float
    passage_lines: gpd.GeoDataFrame
    chamber_areas: gpd.GeoDataFrame

    @property
    def n_chamber_areas(self) -> int:
        """How many lock chamber areas serve this complex, possibly none."""
        return int(len(self.chamber_areas))

    @property
    def has_chamber_areas(self) -> bool:
        """
        Whether this complex can be attributed to a chamber at all.

        Chamber areas are published for only 405 of the 548 NL chambers
        (docs/euris_passage_lines.md), so False is a legitimate state of the
        source data and has to be reported rather than treated as an error.
        """
        return self.n_chamber_areas > 0


def select_lock_queue_lines(passage_lines: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    The lock queue lines in an EuRIS PassageLine layer, with all other types dropped.

    Only Type 3 carries a lock queue line. Type 1 lines are fairway junctions and
    Type 2 lines are the structure itself; neither bounds an EURIS passage clock.
    """
    _require_columns(passage_lines, PASSAGE_LINE_COLS, "passage_lines")
    return passage_lines[passage_lines['Type'] == LOCK_QUEUE_LINE_TYPE].copy()


def build_lock_reference(
    complex_name: str,
    passage_lines: gpd.GeoDataFrame,
    chamber_areas: Optional[gpd.GeoDataFrame] = None,
    chamber_complex_col: str = CHAMBER_COMPLEX_COL,
) -> LockReference:
    """
    The measurement geometry for one named lock complex.

    Returns its pair of Type-3 lock queue lines -- one per travel direction --
    the offset in metres those lines were configured at, read from the data, and
    the lock chamber areas that serve the complex.

    The complex is matched on its exact published name and keyed by its ISRS
    locode, because EuRIS models Volkerak as two complexes whose names share a
    word; a looser match would collapse them into one.

    A name that matches no lock queue lines raises: being asked for a complex
    the reference layer does not hold is a question about the layer, not an
    empty result to carry forward. A complex with no published chamber areas is
    not that case -- it is returned, with the absence reported.
    """
    lines = select_lock_queue_lines(passage_lines)
    matching = lines[lines['ObjectName'] == complex_name]
    if matching.empty:
        available = sorted(set(lines['ObjectName']))
        raise KeyError(
            f"no lock queue lines for lock complex {complex_name!r}: an unnamed complex is a "
            f"question about the reference layer, not an empty result. Available: {available}"
        )
    directions = sorted(matching['TravelDirection'])
    if len(matching) != 2 or len(set(directions)) != 2:
        raise ValueError(
            f"lock complex {complex_name!r} carries {len(matching)} lock queue line(s) with travel "
            f"direction(s) {directions}: EuRIS publishes exactly one pair per complex, one line per "
            "travel direction, so anything else is a reference layer this method cannot clock on"
        )

    offsets = sorted({float(v) for v in matching['Offset']})
    if len(offsets) != 1:
        raise ValueError(
            f"lock complex {complex_name!r} carries lock queue lines at offsets {offsets}: the two "
            "lines of a pair bound one measurement, so a single offset is what makes the pair "
            "comparable across directions"
        )

    complex_isrs = str(matching['ISRS'].iloc[0])
    return LockReference(
        lock_complex=complex_name,
        lock_complex_isrs=complex_isrs,
        offset_m=offsets[0],
        passage_lines=matching,
        chamber_areas=_chamber_areas_for(complex_isrs, chamber_areas, chamber_complex_col),
    )


def _chamber_areas_for(
    complex_isrs: str,
    chamber_areas: Optional[gpd.GeoDataFrame],
    chamber_complex_col: str,
) -> gpd.GeoDataFrame:
    """The chamber areas keyed to one complex, as an empty frame of the same schema if none."""
    if chamber_areas is None:
        return gpd.GeoDataFrame({CHAMBER_COMPLEX_COL: []}, geometry=[], crs="EPSG:4326")
    _require_columns(chamber_areas, [chamber_complex_col], "chamber_areas")
    return chamber_areas[chamber_areas[chamber_complex_col] == complex_isrs].copy()


def build_lock_complex_index(
    passage_lines: gpd.GeoDataFrame,
    chamber_areas: Optional[gpd.GeoDataFrame] = None,
    chamber_complex_col: str = CHAMBER_COMPLEX_COL,
) -> pd.DataFrame:
    """
    One row per lock complex in the reference layer, keyed by name and ISRS locode.

    Carries the offset its lock queue lines were configured at and how many lock
    chamber areas serve it, so a complex that cannot be attributed to a chamber
    later is visible here rather than discovered downstream.
    """
    lines = select_lock_queue_lines(passage_lines)
    rows = []
    for complex_name in sorted(set(lines['ObjectName'])):
        ref = build_lock_reference(complex_name, lines, chamber_areas, chamber_complex_col)
        rows.append({
            'lock_complex': ref.lock_complex,
            'lock_complex_isrs': ref.lock_complex_isrs,
            'offset_m': ref.offset_m,
            'n_chamber_areas': ref.n_chamber_areas,
            'has_chamber_areas': ref.has_chamber_areas,
        })

    if not rows:
        return pd.DataFrame({c: pd.Series(dtype=d) for c, d in LOCK_COMPLEX_INDEX_DTYPES.items()})
    return pd.DataFrame(rows, columns=LOCK_COMPLEX_INDEX_COLUMNS).astype(LOCK_COMPLEX_INDEX_DTYPES)


def summarise_chamber_area_coverage(lock_complex_index: pd.DataFrame) -> ChamberAreaCoverage:
    """
    Count how much of a lock complex index carries lock chamber areas.

    Reported as counts, and with the complexes that lack areas named, because
    the share of chambers whose areas are published nationally is a stated
    limit of the analysis rather than a detail (docs/euris_passage_lines.md).
    """
    _require_columns(lock_complex_index, LOCK_COMPLEX_INDEX_COLUMNS, "lock_complex_index")
    without = lock_complex_index[~lock_complex_index['has_chamber_areas'].astype(bool)]
    return ChamberAreaCoverage(
        n_lock_complexes=int(len(lock_complex_index)),
        n_complexes_with_chamber_areas=int(len(lock_complex_index) - len(without)),
        n_complexes_without_chamber_areas=int(len(without)),
        n_chamber_areas=int(lock_complex_index['n_chamber_areas'].sum()),
        complexes_without_chamber_areas=sorted(without['lock_complex']),
    )
