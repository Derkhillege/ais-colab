"""
Whether a lock complex's performance has changed over time.

This is the third of the evaluation's verdicts, and the one carrying a data
dependency the other two do not: `scripts/crawl_euris.py` collects live and
cannot backfill, so how much consistent AIS history exists is a hard limit on
what can be said. That dependency is reported in the output, not only here.

The change verdict is itself verdict-based, following the evaluation's decision rule
rather than a statistical threshold nobody has agreed: performance has changed
when the capacity-bottleneck verdict differs between the first and last period.
A shift in the numbers that leaves the verdict intact is reported as the
magnitude it is, without being promoted to a finding.
"""

import pandas as pd

from .locks import evaluate_lock_verdicts

NOT_DETERMINABLE = 'not_determinable'

CHANGE_DATA_DEPENDENCY = (
    "requires long, consistent AIS history: the EuRIS crawler collects live and cannot backfill, "
    "so a shorter record limits this verdict rather than supporting a negative one"
)

# Change detection needs a record long enough for a shift to be distinguishable
# from seasonality. Both bounds are arguments, so a project with a longer
# archive can tighten them.
DEFAULT_MIN_HISTORY_DAYS = 365.0
DEFAULT_MIN_PERIODS = 2

TREND_COLUMNS = [
    'lock_complex', 'method', 'offset_m', 'period_freq', 'change_verdict',
    'first_period', 'last_period', 'first_verdict_value', 'last_verdict_value',
    'first_value_s', 'last_value_s', 'change_s',
    'n_periods', 'n_passages', 'history_days',
    'not_determinable_reason', 'data_dependency',
]


def _require_columns(df: pd.DataFrame, columns: list, label: str) -> None:
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"{label} is missing required column(s) {missing}. Available: {list(df.columns)}")


def evaluate_change_over_time(
    decomposed_passages: pd.DataFrame,
    norms: pd.DataFrame,
    period_freq: str = 'M',
    percentile: float = 0.9,
    min_history_days: float = DEFAULT_MIN_HISTORY_DAYS,
    min_periods: int = DEFAULT_MIN_PERIODS,
) -> pd.DataFrame:
    """
    Has this lock complex's performance changed over the record available?

    Passages are bucketed into periods, each period gets its own
    capacity-bottleneck verdict from the shared seam, and the verdict is
    `changed` when the first and last period disagree. Insufficient record
    yields `not_determinable` with the reason stated -- never `unchanged`, which
    would present a false negative as a result.

    Every period must be measured the same way. Mixed methods or mixed passage
    line offsets are refused outright: comparing a period measured one way with
    a period measured another reports our own configuration change as a change
    in the lock.
    """
    _require_columns(decomposed_passages, ['lock_complex', 'entry_time'], "decomposed_passages")
    if decomposed_passages.empty:
        return pd.DataFrame(columns=TREND_COLUMNS)

    _refuse_incomparable_periods(decomposed_passages, period_freq)

    passages = decomposed_passages.copy()
    passages['_period'] = pd.PeriodIndex(pd.to_datetime(passages['entry_time']), freq=period_freq)

    rows = []
    for complex_name, group in passages.groupby('lock_complex', sort=True):
        periods = sorted(group['_period'].unique())
        span_days = (
            pd.to_datetime(group['entry_time']).max() - pd.to_datetime(group['entry_time']).min()
        ).total_seconds() / 86400.0

        per_period = {}
        for period in periods:
            verdicts = evaluate_lock_verdicts(
                group[group['_period'] == period], norms, percentile=percentile
            )
            if not verdicts.empty:
                per_period[period] = verdicts.iloc[0]

        reason = None
        if len(per_period) < min_periods:
            reason = (
                f"only {len(per_period)} comparable period(s) of history: at least {min_periods} "
                "are needed before a change can be distinguished from a single period's variation"
            )
        elif span_days < min_history_days:
            reason = (
                f"history spans {span_days:.0f} days, short of the {min_history_days:.0f} needed "
                "for a change to be distinguishable from seasonality"
            )

        first, last = (periods[0], periods[-1]) if per_period else (None, None)
        first_row = per_period.get(first)
        last_row = per_period.get(last)

        if reason is not None:
            verdict = NOT_DETERMINABLE
        else:
            first_value = first_row['verdict_value']
            last_value = last_row['verdict_value']
            if pd.isna(first_value) or pd.isna(last_value):
                verdict = NOT_DETERMINABLE
                reason = "a period's own verdict was undetermined, so no change can be read from it"
            else:
                verdict = 'changed' if bool(first_value) != bool(last_value) else 'unchanged'

        rows.append({
            'lock_complex': complex_name,
            'method': _first_non_null(group, 'method'),
            'offset_m': _first_non_null(group, 'offset_m'),
            'period_freq': period_freq,
            'change_verdict': verdict,
            'first_period': str(first) if first is not None else None,
            'last_period': str(last) if last is not None else None,
            'first_verdict_value': first_row['verdict_value'] if first_row is not None else pd.NA,
            'last_verdict_value': last_row['verdict_value'] if last_row is not None else pd.NA,
            'first_value_s': float(first_row['value_s_max']) if first_row is not None else float('nan'),
            'last_value_s': float(last_row['value_s_max']) if last_row is not None else float('nan'),
            'change_s': (
                float(last_row['value_s_max']) - float(first_row['value_s_max'])
                if first_row is not None and last_row is not None else float('nan')
            ),
            'n_periods': len(per_period),
            'n_passages': int(len(group)),
            'history_days': span_days,
            'not_determinable_reason': reason,
            'data_dependency': CHANGE_DATA_DEPENDENCY,
        })

    return pd.DataFrame(rows)[TREND_COLUMNS]


def _refuse_incomparable_periods(passages: pd.DataFrame, period_freq: str) -> None:
    """
    Refuse periods that were not measured the same way.

    Method and offset are compared directly. Chamber attribution is compared by
    coverage: a period in which nothing could be attributed to a chamber is not
    comparable with one in which everything could, because the change reported
    would be our own attribution coverage moving rather than the lock's
    performance.
    """
    for column, label in [('method', 'method'), ('offset_m', 'offset')]:
        if column not in passages.columns:
            continue
        distinct = sorted({v for v in passages[column].dropna().unique()})
        if len(distinct) > 1:
            raise ValueError(
                f"passages span more than one {label} ({distinct}): a change over time can only be "
                f"read from periods measured the same way, or our own {label} change is reported as "
                "a change in the lock"
            )

    if 'attribution_status' not in passages.columns:
        return
    periods = pd.PeriodIndex(pd.to_datetime(passages['entry_time']), freq=period_freq)
    attributed_anywhere = set()
    for period, rows in passages.groupby(periods, sort=True):
        attributed_anywhere.add(bool((rows['attribution_status'] == 'attributed').any()))
    if len(attributed_anywhere) > 1:
        raise ValueError(
            "chamber attribution coverage differs between periods: some periods attributed "
            "passages to a lock chamber and others attributed none, so a change read across them "
            "would be our own attribution coverage moving rather than the lock's performance"
        )


def _first_non_null(passages: pd.DataFrame, column: str):
    if column not in passages.columns:
        return None
    values = passages[column].dropna().unique()
    return values[0] if len(values) else None
