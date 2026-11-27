"""
Turning AIS-derived duration measures into lock performance verdicts.

This wires the measurement pipeline to the verdict seam in `locks.py`. It adds
nothing to the decision rule -- that lives in `evaluate_lock_verdicts` and
nowhere else -- and only supplies the two things the AIS layer needs on top:
verdicts at chamber level as well as complex level, and the published EURIS
figure shown beside the AIS-derived one so the two can be read together.

ADR-0001: the Richtlijnen Vaarwegen reference frame is inherited from SIVAK,
Rijkswaterstaat's lock *simulation* program. Every verdict here is therefore
model-derived rather than ground truth, and says so.
"""

import pandas as pd

from .lock_passages import compute_complex_passages
from .lock_chamber_attribution import attribute_passages_to_chambers
from .lock_durations import add_lay_by_duration, add_locking_duration, add_waiting_duration
from .lock_reference import CHAMBER_NAME_COL, LockReference
from .lockages import infer_lockages
from .events import detect_polygon_entry_exit
from .locks import evaluate_lock_verdicts

COMPARISON_COLUMNS = [
    'lock_complex', 'lock_chamber', 'published_method', 'quantity',
    'published_value_s', 'published_aggregation', 'ais_value_s', 'ais_statistic',
    'ais_percentile', 'match_status', 'divergence_s', 'unproxied_boundaries', 'basis',
]

MODEL_DERIVED_BASIS = (
    "model-derived: the Richtlijnen Vaarwegen reference frame is inherited from SIVAK, a lock "
    "simulation program, so these are measures against a model and not ground truth"
)

from .lock_published import PUBLISHED_FIGURE_COLS  # one declaration, in the module that owns it


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def compute_lock_kpis(
    segments_gdf,
    reference: LockReference,
    method: str = 'euris',
    merge_gap_minutes: float = 10.0,
) -> pd.DataFrame:
    """
    One row per vessel passage, decomposed as far as AIS allows.

    This is the spec's single measurement seam: AIS trajectory segments plus one
    lock complex's reference geometry in, a KPI table out, ready for
    `evaluate_lock_verdicts` without reshaping. Callers get the whole chain --
    passage clocking, chamber attribution, lockage inference and the duration
    decomposition -- rather than having to order five calls correctly.

    Lockage inference runs here rather than being a step the caller supplies, so
    ADR-0003's fallback needs no separate code path: if inference does not hold,
    `lockage_id` is null and the locking, waiting and lay-by durations are null
    with it, while the passing duration stands.
    """
    passages = compute_complex_passages(segments_gdf, reference, method=method)
    attributed = attribute_passages_to_chambers(
        passages, segments_gdf, reference, merge_gap_minutes=merge_gap_minutes
    )
    lockages = _infer_lockages_for(segments_gdf, reference, merge_gap_minutes)
    with_locking = add_locking_duration(attributed, lockages)
    with_waiting = add_waiting_duration(with_locking, lockages)
    return add_lay_by_duration(with_waiting, lockages)


def _infer_lockages_for(segments_gdf, reference: LockReference, merge_gap_minutes: float):
    """Chamber occupancy for this complex, grouped into inferred lockages."""
    empty = pd.DataFrame(
        columns=['MMSI', CHAMBER_NAME_COL, 'entry_time', 'exit_time', 'lockage_id']
    )
    if reference.chamber_areas.empty or segments_gdf.empty:
        return empty
    occupancy = detect_polygon_entry_exit(
        segments_gdf,
        reference.chamber_areas,
        polygon_id_col=CHAMBER_NAME_COL,
        merge_gap_minutes=merge_gap_minutes,
    )
    if occupancy.empty:
        return empty
    return infer_lockages(occupancy)


def evaluate_ais_verdicts(
    decomposed_passages: pd.DataFrame,
    norms: pd.DataFrame,
    percentile: float = 0.9,
    by_chamber: bool = False,
) -> pd.DataFrame:
    """
    Verdicts from the AIS measurements, at lock complex or lock chamber level.

    The duration table goes to `evaluate_lock_verdicts` unreshaped: the
    measurement pipeline already emits the columns that seam reads, which is
    what keeps one decision rule in one place.

    With `by_chamber`, the seam is applied per chamber instead, keyed on the
    chamber so each gets its own distribution and its own verdict. The complex
    is still named on every row, because a chamber figure is only interpretable
    with the complex it belongs to -- EuRIS models Volkerak as two complexes
    whose chambers would otherwise be indistinguishable.
    """
    if not by_chamber:
        out = evaluate_lock_verdicts(decomposed_passages, norms, percentile=percentile)
        out.insert(0, 'level', 'complex')
        out['lock_chamber'] = None
        out['basis'] = MODEL_DERIVED_BASIS
        return out

    _require_columns(decomposed_passages, ['lock_chamber'], "decomposed_passages")
    attributed = decomposed_passages[decomposed_passages['lock_chamber'].notna()]

    frames = []
    for (complex_name, chamber), group in attributed.groupby(
        ['lock_complex', 'lock_chamber'], sort=True
    ):
        chamber_norms = norms[norms['lock_complex'] == complex_name]
        verdicts = evaluate_lock_verdicts(group, chamber_norms, percentile=percentile)
        verdicts.insert(0, 'level', 'chamber')
        verdicts['lock_chamber'] = chamber
        verdicts['basis'] = MODEL_DERIVED_BASIS
        frames.append(verdicts)

    if not frames:
        empty = evaluate_lock_verdicts(attributed, norms, percentile=percentile)
        empty.insert(0, 'level', 'chamber')
        empty['lock_chamber'] = None
        empty['basis'] = MODEL_DERIVED_BASIS
        return empty
    return pd.concat(frames, ignore_index=True)


def compare_ais_with_published(
    ais_verdicts: pd.DataFrame,
    published: pd.DataFrame,
) -> pd.DataFrame:
    """
    Show the published figure beside the AIS-derived one for the same chambers.

    The divergence between them is reported together with the unproxied-boundary
    record for the AIS measurement and the publisher's own aggregation, because
    ADR-0002 requires proxy bias be separable from definitional divergence: a
    gap caused by boundaries we could not observe is a finding about our proxy,
    not about EURIS.

    Nothing is re-aggregated on top of the published value. It is inherited as
    published, which is why its aggregation travels with it.
    """
    _require_columns(published, PUBLISHED_FIGURE_COLS, "published")

    keys = ['lock_complex']
    if 'lock_chamber' in published.columns and 'lock_chamber' in ais_verdicts.columns:
        keys.append('lock_chamber')

    rows = []
    for _, figure in published.iterrows():
        match = ais_verdicts
        for key in keys:
            match = match[match[key] == figure[key]]
        if match.empty:
            # Reported rather than dropped: a published figure with no AIS
            # counterpart is a statement about our coverage.
            unmatched = {
                'lock_complex': figure['lock_complex'],
                'published_method': figure['method'],
                'quantity': figure['quantity'],
                'published_value_s': float(figure['value_s']),
                'published_aggregation': figure['aggregation'],
                'ais_value_s': float('nan'),
                'ais_statistic': None,
                'ais_percentile': float('nan'),
                'match_status': 'no_ais_measurement',
                'divergence_s': float('nan'),
                'unproxied_boundaries': None,
                'basis': MODEL_DERIVED_BASIS,
            }
            if 'lock_chamber' in keys:
                unmatched['lock_chamber'] = figure['lock_chamber']
            rows.append(unmatched)
            continue
        ais = match.iloc[0]
        # Compare like with like: subtracting a published mean from our 90th
        # percentile would report the difference between two statistics as a
        # divergence between two methods.
        published_aggregation = str(figure['aggregation']).lower()
        if published_aggregation == 'mean':
            ais_value_s = float(ais['mean_s_max'])
            ais_statistic = 'mean'
        else:
            ais_value_s = float(ais['value_s_max'])
            ais_statistic = f"p{int(round(float(ais['percentile']) * 100))}"
        row = {
            'lock_complex': figure['lock_complex'],
            'published_method': figure['method'],
            'quantity': figure['quantity'],
            'published_value_s': float(figure['value_s']),
            'published_aggregation': figure['aggregation'],
            'ais_value_s': ais_value_s,
            'ais_statistic': ais_statistic,
            'ais_percentile': float(ais['percentile']),
            'match_status': 'matched',
            'divergence_s': ais_value_s - float(figure['value_s']),
            'unproxied_boundaries': ais['unproxied_boundaries'],
            'basis': MODEL_DERIVED_BASIS,
        }
        if 'lock_chamber' in keys:
            row['lock_chamber'] = figure['lock_chamber']
        rows.append(row)

    return pd.DataFrame(rows)
