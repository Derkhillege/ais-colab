"""
Re-deriving lock queue lines at other offsets, and the sensitivity that follows.

The internal-ambiguity test asks whether a method's verdict survives
moving its own measurement line. For the Netherlands the configuration does not
in fact vary -- every one of the 964 Type-3 lock queue lines sits at a 500 m
offset under a single authority -- so the test is a **sensitivity analysis of
the designers' single 500 m choice**, and not evidence that locks are configured
inconsistently with one another. That framing matters: a verdict that moves when
its own line moves cannot support the judgment regardless of whose definition is
preferred, which is the stronger of the two results the evaluation can yield.

Re-deriving a line means translating it away from the lock complex along its own
normal, so it keeps its bearing -- it stays square to the fairway it crosses --
and keeps its travel direction. Distances are computed in a local UTM projection
so that a metre is a metre; Web Mercator metres are inflated by latitude and
would move a Dutch line roughly 60% too far.
"""

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import affinity

from .lock_passages import compute_complex_passages
from .lock_reference import build_lock_reference, select_lock_queue_lines
from .locks import evaluate_lock_verdicts

# The offset every Dutch lock queue line is published at
# (docs/euris_passage_lines.md).
PUBLISHED_LOCK_QUEUE_OFFSET_M = 500.0

SENSITIVITY_COLUMNS = [
    'lock_complex', 'offset_m', 'method', 'percentile', 'norm_s',
    'value_s', 'margin_s', 'verdict_value', 'n_passages',
    'internal_ambiguity', 'external_ambiguity', 'framing',
]

SENSITIVITY_FRAMING = (
    "sensitivity to the single 500 m offset the EuRIS designers chose, not evidence that lock "
    "complexes are configured inconsistently: for the Netherlands every lock queue line sits at "
    "500 m under one authority"
)


def rederive_passage_lines(
    passage_lines: gpd.GeoDataFrame,
    offsets_m,
    published_offset_m: float = PUBLISHED_LOCK_QUEUE_OFFSET_M,
) -> gpd.GeoDataFrame:
    """
    The same lock queue lines, re-placed at each requested offset.

    One pair per offset is returned, each carrying its own `Offset` value so
    results measured at different offsets stay distinguishable downstream. At
    the published offset the geometry is returned unchanged.

    Each line is translated along its own normal, directly away from the midpoint
    between the pair, so the pair opens outwards symmetrically. Because the
    translation follows the line's normal, its bearing is preserved and it stays
    square to the fairway.
    """
    lines = select_lock_queue_lines(passage_lines)
    if lines.empty:
        return lines

    metric_crs = lines.estimate_utm_crs()
    metric = lines.to_crs(metric_crs)

    frames = []
    for offset_m in offsets_m:
        delta_m = float(offset_m) - float(published_offset_m)
        for _complex_name, pair in metric.groupby('ObjectName', sort=True):
            # The centre is this pair's own midpoint, never the whole layer's.
            # A layer holds hundreds of complexes, and measuring from a shared
            # centroid would slide every pair towards or away from the others
            # instead of opening each one outwards.
            centre = pair.geometry.union_all().centroid
            moved = pair.copy()
            moved['geometry'] = [
                _translate_away(geometry, centre, delta_m) for geometry in pair.geometry
            ]
            moved['Offset'] = float(offset_m)
            frames.append(moved.to_crs(lines.crs))

    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=lines.crs)


def _translate_away(geometry, centre, delta_m: float):
    """Shift a line by `delta_m` along its own normal, directed away from `centre`."""
    if delta_m == 0.0:
        return geometry
    (x0, y0), (x1, y1) = geometry.coords[0], geometry.coords[-1]
    along = np.array([x1 - x0, y1 - y0], dtype=float)
    length = np.hypot(*along)
    if length == 0.0:
        return geometry
    normal = np.array([-along[1], along[0]]) / length

    midpoint = np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0])
    outward = midpoint - np.array([centre.x, centre.y])
    if float(np.dot(normal, outward)) < 0.0:
        normal = -normal

    return affinity.translate(geometry, xoff=normal[0] * delta_m, yoff=normal[1] * delta_m)


def run_offset_sensitivity(
    segments_gdf: gpd.GeoDataFrame,
    passage_lines: gpd.GeoDataFrame,
    norms: pd.DataFrame,
    complex_name: str,
    offsets_m,
    method: str = 'euris',
    percentile: float = 0.9,
    published_offset_m: float = PUBLISHED_LOCK_QUEUE_OFFSET_M,
) -> pd.DataFrame:
    """
    Re-run the method at each offset and report the curve, not just a flag.

    Changing the offset requires no code change here, only a different argument:
    that is what makes the sensitivity analysis a loop rather than an edit.

    Every row carries both ambiguity flags computed over the whole set of
    offsets, so a verdict that flips anywhere in the sweep is visible on each
    row alongside the value that produced it.
    """
    lines = select_lock_queue_lines(passage_lines)
    this_complex = lines[lines['ObjectName'] == complex_name]
    rederived = rederive_passage_lines(this_complex, offsets_m, published_offset_m)

    passages_per_offset = []
    rows = []
    for offset_m in offsets_m:
        at_offset = rederived[rederived['Offset'] == float(offset_m)]
        reference = build_lock_reference(complex_name, at_offset)
        passages = compute_complex_passages(segments_gdf, reference, method=method)
        passages_per_offset.append(passages)

        verdicts = evaluate_lock_verdicts(passages, norms, percentile=percentile)
        if verdicts.empty:
            continue
        verdict = verdicts.iloc[0]
        rows.append({
            'lock_complex': complex_name,
            'offset_m': float(offset_m),
            'method': method,
            'percentile': percentile,
            'norm_s': float(verdict['norm_s']),
            'value_s': float(verdict['value_s_max']),
            'margin_s': float(verdict['margin_s_max']),
            'verdict_value': verdict['verdict_value'],
            'n_passages': int(verdict['n_passages_max']),
            'framing': SENSITIVITY_FRAMING,
        })

    if not rows:
        return pd.DataFrame(columns=SENSITIVITY_COLUMNS)

    # The ambiguity flags are a property of the sweep, so they come from one
    # call over every offset at once -- the seam already defines them.
    across_offsets = evaluate_lock_verdicts(
        pd.concat(passages_per_offset, ignore_index=True), norms, percentile=percentile
    ).iloc[0]

    out = pd.DataFrame(rows)
    out['internal_ambiguity'] = bool(across_offsets['internal_ambiguity'])
    out['external_ambiguity'] = bool(across_offsets['external_ambiguity'])
    return out[SENSITIVITY_COLUMNS]
