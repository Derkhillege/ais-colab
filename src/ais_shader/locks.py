"""
Lock performance verdicts derived from AIS-based duration measures.

Vocabulary follows docs/GLOSSARY.md: a *lock complex* is the whole structure at one
location, a *lock chamber* is one basin within it, and every duration measure is
defined only relative to the measurement *method* that bounded its clocks --
so nothing here is ever averaged across methods.

Scope note (ADR-0001): the verdict is a lock-complex-level judgment, because
that is the level the EURIS passage lines support. Chamber-level verdicts need
the explicit chamber attribution join that ADR-0001 requires be made visible,
and are therefore reported by the KPI layer rather than assumed here.
"""

import pandas as pd

VERDICT_COLUMNS = [
    'lock_complex', 'verdict', 'quantity', 'percentile', 'norm_s',
    'mean_s_min', 'mean_s_max', 'value_s_min', 'value_s_max',
    'margin_s_min', 'margin_s_max', 'verdict_value',
    'external_ambiguity', 'internal_ambiguity',
    'value_s_by_method', 'unproxied_boundaries',
    'n_passages_min', 'n_passages_max',
]

VERDICT_DTYPES = {
    'lock_complex': 'object',
    'verdict': 'object',
    'quantity': 'object',
    'percentile': 'float64',
    'norm_s': 'float64',
    'mean_s_min': 'float64',
    'mean_s_max': 'float64',
    'value_s_min': 'float64',
    'value_s_max': 'float64',
    'margin_s_min': 'float64',
    'margin_s_max': 'float64',
    'verdict_value': 'boolean',
    'external_ambiguity': 'bool',
    'internal_ambiguity': 'bool',
    'value_s_by_method': 'object',
    'unproxied_boundaries': 'object',
    'n_passages_min': 'int64',
    'n_passages_max': 'int64',
}

VERDICT_KEY_COLS = ['lock_complex', 'method']
NORM_COLS = ['lock_complex', 'quantity', 'norm_s']


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def _measurements(group: pd.DataFrame) -> list:
    """
    Split one lock complex's rows into independent measurements.

    A measurement is one (method, passage line offset) pair, because a method
    bounds its clocks with its own kind of observable and -- for the EURIS
    method -- at its own configured offset. The NIS method is compared on
    published outputs and has no passage line, so its offset is None.
    """
    out = []
    for method in sorted(group['method'].unique()):
        rows = group[group['method'] == method]
        if 'offset_m' not in rows.columns:
            out.append((method, None, rows))
            continue
        for offset_m in sorted({float(v) for v in rows['offset_m'].dropna().unique()}):
            measured = rows[rows['offset_m'] == offset_m]
            if not measured.empty:
                out.append((method, offset_m, measured))
        without_offset = rows[rows['offset_m'].isna()]
        if not without_offset.empty:
            out.append((method, None, without_offset))
    return out


def _unproxied_for_method(records: list, method: str) -> str:
    """
    One unproxied-boundaries record per method.

    Which clock boundaries a method cannot observe from AIS is a property of
    the method, not of where its passage line sits, so disagreement across a
    method's offsets is a data error rather than something to quietly take the
    last value of.
    """
    distinct = sorted(set(records))
    if len(distinct) > 1:
        raise ValueError(
            f"method {method!r} carries conflicting unproxied-boundaries records {distinct}: "
            "the record describes the method, so it cannot differ between its own offsets"
        )
    return distinct[0] if distinct else ''


def evaluate_lock_verdicts(
    kpi_table: pd.DataFrame,
    norms: pd.DataFrame,
    percentile: float = 0.9,
) -> pd.DataFrame:
    """
    Decide, per lock complex, whether it is a capacity bottleneck against a norm.

    One row per lock complex per verdict, with the verdict itself, its margin to
    the norm, and the two ambiguity flags ADR-0002 defines:

    - `external_ambiguity`: two methods reach different verdicts for the same
      lock complex over the same period. A method that is itself unstable
      reaches no verdict, and so has nothing to disagree with.
    - `internal_ambiguity`: one method's own verdict moves as its passage line
      offset moves -- the stronger result, since it holds regardless of whose
      definition is preferred.

    `verdict_value` is NA whenever the measurements do not agree: an
    undetermined verdict is the finding, not something to default.

    The norm is an input. This function never derives one, because per-lock norm
    times are set "op basis van wachttijd en schuttijd", which is not an
    equation (ADR-0001), and `norms` names the quantity its norm applies to --
    the Dutch 30-minute service norm applies to *total waiting duration*, not to
    passing duration.

    `unproxied_boundaries` is carried through per method so that a later stage
    can separate proxy bias from definitional divergence; this function reports
    the record, it does not interpret it.
    """
    _require_columns(norms, NORM_COLS, "norms")
    if not kpi_table.empty:
        _require_columns(kpi_table, VERDICT_KEY_COLS, "kpi_table")

    rows = []
    for complex_name, group in kpi_table.groupby('lock_complex', sort=True) if not kpi_table.empty else []:
        matching = norms[norms['lock_complex'] == complex_name]
        if matching.empty:
            raise KeyError(
                f"no norm for lock complex {complex_name!r}: the norm is an input, "
                "and per-lock norm times are not derivable from the measurements"
            )
        norm_row = matching.iloc[0]
        quantity = norm_row['quantity']
        norm_s = float(norm_row['norm_s'])
        _require_columns(group, [quantity], f"kpi_table for lock complex {complex_name!r}")

        values_s, means_s, counts = [], [], []
        value_s_by_method: dict = {}
        verdicts_by_method: dict = {}
        unproxied_by_method: dict = {}
        for method, offset_m, measured in _measurements(group):
            value_s = float(measured[quantity].quantile(percentile))
            values_s.append(value_s)
            means_s.append(float(measured[quantity].mean()))
            counts.append(int(len(measured)))
            value_s_by_method.setdefault(method, {})[offset_m] = value_s
            verdicts_by_method.setdefault(method, set()).add(value_s > norm_s)
            if 'unproxied_boundaries' in measured.columns:
                unproxied_by_method.setdefault(method, []).append(measured['unproxied_boundaries'].iloc[0])

        # A method whose own verdict moves across its offsets is internally
        # unstable and therefore reaches no verdict; only the methods that do
        # reach one can disagree with each other.
        internal_ambiguity = any(len(v) > 1 for v in verdicts_by_method.values())
        determinate = {next(iter(v)) for v in verdicts_by_method.values() if len(v) == 1}
        external_ambiguity = len(determinate) > 1

        all_verdicts = {v for verdicts in verdicts_by_method.values() for v in verdicts}
        rows.append({
            'lock_complex': complex_name,
            'verdict': 'bottleneck',
            'quantity': quantity,
            'percentile': percentile,
            'norm_s': norm_s,
            'mean_s_min': min(means_s),
            'mean_s_max': max(means_s),
            'value_s_min': min(values_s),
            'value_s_max': max(values_s),
            'margin_s_min': min(values_s) - norm_s,
            'margin_s_max': max(values_s) - norm_s,
            'verdict_value': next(iter(all_verdicts)) if len(all_verdicts) == 1 else pd.NA,
            'external_ambiguity': external_ambiguity,
            'internal_ambiguity': internal_ambiguity,
            'value_s_by_method': value_s_by_method,
            'unproxied_boundaries': {
                method: _unproxied_for_method(records, method)
                for method, records in unproxied_by_method.items()
            },
            'n_passages_min': min(counts),
            'n_passages_max': max(counts),
        })

    if not rows:
        return pd.DataFrame({c: pd.Series(dtype=d) for c, d in VERDICT_DTYPES.items()})
    return pd.DataFrame(rows, columns=VERDICT_COLUMNS).astype(VERDICT_DTYPES)
