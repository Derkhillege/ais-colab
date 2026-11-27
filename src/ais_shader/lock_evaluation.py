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

from .locks import evaluate_lock_verdicts

MODEL_DERIVED_BASIS = (
    "model-derived: the Richtlijnen Vaarwegen reference frame is inherited from SIVAK, a lock "
    "simulation program, so these are measures against a model and not ground truth"
)

PUBLISHED_FIGURE_COLS = ['lock_complex', 'method', 'quantity', 'value_s', 'aggregation']


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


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
            continue
        ais = match.iloc[0]
        ais_value_s = float(ais['value_s_max'])
        row = {
            'lock_complex': figure['lock_complex'],
            'published_method': figure['method'],
            'quantity': figure['quantity'],
            'published_value_s': float(figure['value_s']),
            'published_aggregation': figure['aggregation'],
            'ais_value_s': ais_value_s,
            'ais_percentile': float(ais['percentile']),
            'divergence_s': ais_value_s - float(figure['value_s']),
            'unproxied_boundaries': ais['unproxied_boundaries'],
            'basis': MODEL_DERIVED_BASIS,
        }
        if 'lock_chamber' in keys:
            row['lock_chamber'] = figure['lock_chamber']
        rows.append(row)

    return pd.DataFrame(rows)
