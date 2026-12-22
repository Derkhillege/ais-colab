"""
National comparison of the lock figures EURIS and NIS publish themselves.

This is the breadth layer of the evaluation and uses no AIS data at all: the
published figures are compared as published, per lock complex, and the analyst
is told where two methods reach *different verdicts* rather than merely
different numbers (ADR-0002).

Scope note (ADR-0001): the NIS method is compared on published outputs only.
Its clocks are bounded by turn assignment and entry signal green, which AIS
cannot observe, so nothing here re-implements NIS and nothing here gives NIS a
passage line or an offset. Any NIS comparison inherits the aggregation of the
published figures, which is why every figure records the aggregation it came
with.

No norm arithmetic is assumed. The claim that NIS norms passing duration as
locking duration plus 30 minutes is unverified (ADR-0001), and the Dutch
30-minute service norm applies to *total waiting duration*, not to passing
duration (docs/GLOSSARY.md). The norm table is an input, and the quantity it names
is the quantity compared.

The decision rule itself lives in `evaluate_lock_verdicts` and nowhere else;
this module only feeds it.
"""

import pandas as pd

from ais_shader.locks import evaluate_lock_verdicts

PUBLISHED_FIGURE_COLS = ['lock_complex', 'method', 'quantity', 'value_s', 'aggregation']

# ADR-0001: NIS's own data dictionary records this disagreement, so a NIS
# comparison inherits it. Offered as a constant only so that the note reads the
# same wherever it is attached; attaching it to a figure is the caller's call.
NIS_WAITING_DURATION_FIELD_DISAGREEMENT = (
    'NIS data dictionary issue 292: the registered and the calculated '
    'waiting-duration fields disagree'
)

PUBLISHED_COMPARISON_COLUMNS = [
    'lock_complex', 'verdict', 'quantity', 'norm_s',
    'verdict_value', 'external_ambiguity', 'inherited_ambiguity',
    'verdict_by_method', 'value_s_by_method', 'aggregation_by_method',
    'inherited_ambiguity_by_method',
    'value_s_min', 'value_s_max', 'margin_s_min', 'margin_s_max', 'n_figures',
]

PUBLISHED_COMPARISON_DTYPES = {
    'lock_complex': 'object',
    'verdict': 'object',
    'quantity': 'object',
    'norm_s': 'float64',
    'verdict_value': 'boolean',
    'external_ambiguity': 'bool',
    'inherited_ambiguity': 'bool',
    'verdict_by_method': 'object',
    'value_s_by_method': 'object',
    'aggregation_by_method': 'object',
    'inherited_ambiguity_by_method': 'object',
    'value_s_min': 'float64',
    'value_s_max': 'float64',
    'margin_s_min': 'float64',
    'margin_s_max': 'float64',
    'n_figures': 'int64',
}


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def _aggregation_unit(figure) -> str:
    """The unit the publisher aggregated to, within one lock complex."""
    if 'aggregation_unit' not in figure.index:
        return ''
    value = figure['aggregation_unit']
    return '' if pd.isna(value) else str(value)


def _method_aggregation(figures: pd.DataFrame, method: str, complex_name: str) -> str:
    """
    One aggregation record per method, mirroring the verdict seam's handling of
    unproxied boundaries: how a method aggregates is a property of that
    method's publication, so two records for one method is a data error rather
    than something to quietly take the last value of.
    """
    distinct = sorted({str(v) for v in figures['aggregation']})
    if len(distinct) > 1:
        raise ValueError(
            f"method {method!r} carries conflicting aggregation records {distinct} for lock "
            f"complex {complex_name!r}: the aggregation describes the method's publication, "
            "so it cannot differ between that method's own figures"
        )
    return distinct[0]


def _require_one_quantity(figures: pd.DataFrame, complex_name: str) -> None:
    """
    Figures for one lock complex are only comparable if they name one quantity.

    The published values are inherited as-is, so there is no conversion between
    quantities available here -- and the decomposition means a passing duration
    and a total waiting duration are not alternative readings of one number
    (docs/GLOSSARY.md, Duration measures).
    """
    distinct = sorted({str(v) for v in figures['quantity']})
    if len(distinct) > 1:
        raise ValueError(
            f"lock complex {complex_name!r} has published figures for more than one quantity "
            f"{distinct}: figures of different quantities are not comparable, and the published "
            "values are inherited as-is rather than converted"
        )


def _require_distinct_figures(figures: pd.DataFrame, complex_name: str) -> None:
    """
    Each (method, aggregation unit) pair identifies at most one figure.

    Two figures for one unit cannot both be reported, and a published figure is
    inherited as-is rather than dropped, so the clash is raised.
    """
    seen = set()
    for _, figure in figures.iterrows():
        key = (str(figure['method']), _aggregation_unit(figure))
        if key in seen:
            raise ValueError(
                f"method {key[0]!r} publishes more than one figure for aggregation unit "
                f"{key[1]!r} at lock complex {complex_name!r}: a published figure is inherited "
                "as-is, so neither of them can be dropped"
            )
        seen.add(key)


def _figures_by_unit(figures: pd.DataFrame) -> dict:
    """One method's published figures, keyed by the unit it aggregated them to."""
    return {_aggregation_unit(f): float(f['value_s']) for _, f in figures.iterrows()}


def _method_notes(figures: pd.DataFrame) -> str:
    """Every disagreement the method's own source records, de-duplicated."""
    if 'inherited_ambiguity' not in figures.columns:
        return ''
    notes = sorted({
        str(v).strip() for v in figures['inherited_ambiguity']
        if not pd.isna(v) and str(v).strip()
    })
    return '; '.join(notes)


def _per_figure_labels(figures: pd.DataFrame) -> list:
    """A distinct method label per published figure, so each is its own measurement."""
    return [f"{f['method']}|{_aggregation_unit(f)}" for _, f in figures.iterrows()]


def _kpi_table(figures: pd.DataFrame, method_labels: list) -> pd.DataFrame:
    """
    Shape published figures like the KPI table the verdict seam consumes.

    One row per published figure, so the seam's percentile over a measurement
    is the published value itself: the figures are inherited as-is and never
    re-aggregated. No `offset_m` column is emitted, because a published figure
    carries no passage line that we placed -- the internal-ambiguity test of
    ADR-0002 belongs to the AIS re-implementation, not here.
    """
    rows = []
    for (_, figure), label in zip(figures.iterrows(), method_labels):
        rows.append({
            'lock_complex': figure['lock_complex'],
            'method': label,
            str(figure['quantity']): float(figure['value_s']),
        })
    return pd.DataFrame(rows)


def _verdict(seam_row) -> object:
    value = seam_row['verdict_value']
    return pd.NA if pd.isna(value) else bool(value)


def published_figures_to_kpi_table(published: pd.DataFrame) -> pd.DataFrame:
    """
    Shape a table of published figures like the KPI table the verdict seam takes.

    One row per published figure, labelled with the method that published it, so
    that the figures reach the verdict seam exactly as published. There is no
    `offset_m` column: a published figure carries no passage line that we
    placed, and NIS has no passage line at all (ADR-0001).
    """
    _require_columns(published, PUBLISHED_FIGURE_COLS, "published")
    return _kpi_table(published, list(published['method']))


def compare_published_verdicts(published: pd.DataFrame, norms: pd.DataFrame) -> pd.DataFrame:
    """
    Compare the published figures of several methods per lock complex.

    One row per lock complex. A verdict is derived for each method from its own
    published figures and only then compared, because two methods reporting
    different numbers is explained away as a difference of definition, while two
    methods reaching different verdicts is not (ADR-0002).

    There is no percentile parameter: a published figure is a single number that
    the publisher already aggregated, so there is nothing here to take a
    percentile of.
    """
    _require_columns(norms, ['lock_complex', 'quantity', 'norm_s'], "norms")
    _require_columns(published, PUBLISHED_FIGURE_COLS, "published")

    rows = []
    for complex_name, group in published.groupby('lock_complex', sort=True):
        _require_one_quantity(group, complex_name)
        _require_distinct_figures(group, complex_name)
        methods = sorted(group['method'].unique())
        verdict_by_method = {}
        value_s_by_method = {}
        aggregation_by_method = {}
        notes_by_method = {}
        representatives = []

        # Every published figure as its own measurement: the figures determine
        # the lock-complex verdict only if all of them do, and an undetermined
        # verdict is the finding rather than something to default. The seam
        # decides that, and also supplies the quantity the norm names and the
        # range the published figures span.
        overall = evaluate_lock_verdicts(
            _kpi_table(group, _per_figure_labels(group)), norms
        ).iloc[0]
        quantity = overall['quantity']
        norm_s = float(overall['norm_s'])
        verdict_value = _verdict(overall)

        for method in methods:
            figures = group[group['method'] == method]
            value_s_by_method[method] = _figures_by_unit(figures)
            aggregation_by_method[method] = _method_aggregation(figures, method, complex_name)
            notes_by_method[method] = _method_notes(figures)
            # Each published figure is its own measurement, so the seam decides
            # whether this method's own publication determines the verdict.
            seam_row = evaluate_lock_verdicts(
                _kpi_table(figures, _per_figure_labels(figures)), norms
            ).iloc[0]
            verdict_by_method[method] = _verdict(seam_row)
            # Any one of a method's figures stands in for it in the
            # cross-method comparison: a method that reaches a verdict reaches
            # the same one from every figure it published, or it would not have
            # reached one at all.
            representatives.append(figures.sort_values(['value_s'], kind='stable').iloc[0])

        # Ambiguity that is already in the published sources, before any
        # comparison made here: either a method's own figures land on opposite
        # sides of the norm -- which follows from the aggregation it publishes
        # at -- or the source itself records a disagreement between its own
        # fields, as NIS does for registered versus calculated waiting duration
        # (ADR-0001).
        inherited_ambiguity = (
            any(pd.isna(v) for v in verdict_by_method.values())
            or any(bool(note) for note in notes_by_method.values())
        )

        # Only the methods that reach a verdict can disagree with each other;
        # that is the seam's rule, so the cross-method comparison is handed to
        # the seam, one row per method, rather than restated here.
        determinate = [
            representative for method, representative in zip(methods, representatives)
            if not pd.isna(verdict_by_method[method])
        ]
        if determinate:
            figures = pd.DataFrame(determinate)
            external_ambiguity = bool(evaluate_lock_verdicts(
                _kpi_table(figures, list(figures['method'])), norms
            ).iloc[0]['external_ambiguity'])
        else:
            external_ambiguity = False

        rows.append({
            'lock_complex': complex_name,
            'verdict': 'bottleneck',
            'quantity': quantity,
            'norm_s': norm_s,
            'verdict_value': verdict_value,
            'external_ambiguity': external_ambiguity,
            'inherited_ambiguity': inherited_ambiguity,
            'verdict_by_method': verdict_by_method,
            'value_s_by_method': value_s_by_method,
            'aggregation_by_method': aggregation_by_method,
            'inherited_ambiguity_by_method': notes_by_method,
            'value_s_min': float(overall['value_s_min']),
            'value_s_max': float(overall['value_s_max']),
            'margin_s_min': float(overall['margin_s_min']),
            'margin_s_max': float(overall['margin_s_max']),
            'n_figures': int(len(group)),
        })

    if not rows:
        return pd.DataFrame({c: pd.Series(dtype=d) for c, d in PUBLISHED_COMPARISON_DTYPES.items()})
    return pd.DataFrame(rows, columns=PUBLISHED_COMPARISON_COLUMNS).astype(PUBLISHED_COMPARISON_DTYPES)
