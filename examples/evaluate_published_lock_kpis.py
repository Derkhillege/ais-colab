#!/usr/bin/env python3
"""
evaluate_published_lock_kpis.py

Evaluate the published (IVS/NIS) lock KPIs for one lock complex, and check that
they can be reproduced from the boundary timestamps published alongside them.

ADR-0002 evaluates a KPI by whether it *determines* a verdict rather than by
whether two methods disagree, so this script reports the Richtlijnen Vaarwegen
4.2.5 reliability measure -- the 90th percentile of passing duration against the
lock's own norm -- under several exclusions, and says whether the verdict moves.

What it establishes, per ADR-0002's requirement to separate measurement defects
from method divergence:

1. **Reconstruction.** Whether `Wachttijd` and `Passeertijd` can be rebuilt from
   the published signal instants. If they can, the published series is auditable;
   if not, it has to be taken on trust.
2. **Clock contamination.** Records where turn assignment postdates entry-green
   carry a negative waiting time, and the same bad instant starts `Passeertijd`.
   Their rate is reported overall and per month, because a rate that varies by
   month puts a trend partly in the data quality rather than in the lock.
3. **Verdict stability.** p90 against the norm, per chamber and per month, with
   and without the contaminated records.

Usage:
  uv run examples/evaluate_published_lock_kpis.py \
      --ivs-file "data/ivs/Gestapelde kolom met lijn - Aantal passages binnen .csv"

  # keep the per-passage table for further work
  uv run examples/evaluate_published_lock_kpis.py \
      --ivs-file "data/ivs/Sluis Eefde KPI.csv" --output-csv out/eefde_kpi.csv
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import click
import pandas as pd
from tabulate import tabulate

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("evaluate_published_lock_kpis")

# The IVS export writes its "Datumtijd ..." instants in this form.
IVS_DATETIME_FORMAT = "%B %d, %Y, %I:%M:%S %p"

# Columns this script relies on. Named here so a different export fails with a
# list of what is missing rather than a KeyError from deep inside pandas.
REQUIRED_COLUMNS = [
    "Objectnaam",
    "Kolknaam",
    "Jaar-Maand",
    "Wachttijd",
    "Schuttijd",
    "Passeertijd",
    "Normpasseertijd per object",
    "Overschrijding norm",
    "IndicatorPassageBinnenNorm",
    "Datumtijd toerbeurt",
    "Datumtijd invaar groen",
    "Datumtijd uitvaar groen",
]


def _require_columns(frame: pd.DataFrame, path: Path) -> None:
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        raise click.ClickException(
            f"{path} is not a published lock-KPI export: it has no column(s) "
            f"{', '.join(missing)}. The passage register (IOL) export carries no "
            f"durations or norm and cannot answer this question -- use "
            f"compare_lockage_inference.py for that one."
        )


def load_published_kpis(ivs_file: Path) -> pd.DataFrame:
    """Read the export and derive the quantities the verdict is measured on.

    Durations are published in seconds and the norm in minutes; both are carried
    in minutes here so every figure in the report shares one unit.
    """
    raw = pd.read_csv(ivs_file, dtype=str, encoding="utf-8-sig", low_memory=False)
    _require_columns(raw, ivs_file)

    number = lambda col: pd.to_numeric(raw[col].replace(".", pd.NA), errors="coerce")
    instant = lambda col: pd.to_datetime(raw[col], format=IVS_DATETIME_FORMAT, errors="coerce")

    frame = pd.DataFrame(
        {
            "lock": raw["Objectnaam"],
            "chamber": raw["Kolknaam"],
            "month": raw["Jaar-Maand"],
            "turn_assigned": instant("Datumtijd toerbeurt"),
            "entry_green": instant("Datumtijd invaar groen"),
            "exit_green": instant("Datumtijd uitvaar groen"),
            "waiting_min": number("Wachttijd") / 60,
            "levelling_min": number("Schuttijd") / 60,
            "passing_min": number("Passeertijd") / 60,
            "norm_min": number("Normpasseertijd per object"),
            "overrun_s": number("Overschrijding norm"),
            "within_norm": number("IndicatorPassageBinnenNorm"),
        }
    )

    # The defect that matters: the turn cannot be assigned after the vessel already
    # had entry green. Where it is, the waiting time goes negative AND the same
    # instant starts the passing duration, so both are unusable for that record.
    frame["clock_contaminated"] = frame["turn_assigned"] > frame["entry_green"]
    return frame


def check_reconstruction(frame: pd.DataFrame) -> list[dict]:
    """Can the published durations be rebuilt from the published instants?

    A duration that reconstructs exactly is auditable: a reader can check the
    figure against the instants it claims to summarise. One that does not is not
    necessarily wrong, but its boundaries are not the ones published alongside it,
    and that has to be said rather than assumed away.
    """
    minutes = lambda a, b: (frame[a] - frame[b]).dt.total_seconds() / 60
    candidates = {
        "Wachttijd = invaar groen - toerbeurt": (minutes("entry_green", "turn_assigned"), "waiting_min"),
        "Passeertijd = uitvaar groen - toerbeurt": (minutes("exit_green", "turn_assigned"), "passing_min"),
        "Schuttijd = uitvaar groen - invaar groen": (minutes("exit_green", "entry_green"), "levelling_min"),
    }
    rows = []
    for label, (rebuilt, published) in candidates.items():
        difference = (rebuilt - frame[published]).abs()
        comparable = difference.notna()
        matches = difference < 1.0
        rows.append(
            {
                "reconstruction": label,
                "n": int(comparable.sum()),
                "matches": int(matches.sum()),
                "pct": round(100 * matches.sum() / max(comparable.sum(), 1), 1),
                "median_abs_diff_min": round(float(difference.median()), 1),
            }
        )

    # The norm arithmetic is a second, independent check on the unit decoding.
    reported = frame["overrun_s"]
    implied = frame["passing_min"] * 60 - frame["norm_min"] * 60
    comparable = reported.notna()
    agree = (reported - implied).abs() < 1.5
    rows.append(
        {
            "reconstruction": "Overschrijding norm = Passeertijd - norm",
            "n": int(comparable.sum()),
            "matches": int((agree & comparable).sum()),
            "pct": round(100 * (agree & comparable).sum() / max(comparable.sum(), 1), 1),
            "median_abs_diff_min": 0.0,
        }
    )
    return rows


def verdict_table(frame: pd.DataFrame, norm_min: float) -> list[dict]:
    """RV 4.2.5 reliability under each exclusion, with the resulting verdict."""
    clean = ~frame["clock_contaminated"]
    bases = {
        "all records": pd.Series(True, index=frame.index),
        "excluding contaminated clocks": clean,
        "excluding negative passing durations": frame["passing_min"] >= 0,
        "excluding both": clean & (frame["passing_min"] >= 0),
    }
    rows = []
    for label, mask in bases.items():
        passing = frame.loc[mask, "passing_min"].dropna()
        if passing.empty:
            continue
        p90 = passing.quantile(0.90)
        rows.append(
            {
                "basis": label,
                "n": len(passing),
                "median_min": round(float(passing.median()), 1),
                "p90_min": round(float(p90), 1),
                "within_norm_pct": round(100 * float(frame.loc[mask, "within_norm"].mean()), 1),
                "verdict": "BOTTLENECK" if p90 > norm_min else "within norm",
            }
        )
    return rows


def monthly_table(frame: pd.DataFrame, norm_min: float) -> pd.DataFrame:
    """Per-month figures on the clean subset, plus the contamination rate.

    The contamination rate belongs beside the figures: if it varies by month then
    an unfiltered trend is partly a trend in how well the clock was recorded, and
    a reader needs to see both columns together to judge that.
    """
    clean = frame[~frame["clock_contaminated"]]
    grouped = clean.groupby("month").agg(
        passages=("passing_min", "size"),
        median_min=("passing_min", "median"),
        p90_min=("passing_min", lambda s: s.quantile(0.90)),
        within_norm_pct=("within_norm", lambda s: 100 * s.mean()),
        chambers=("chamber", "nunique"),
    )
    rates = frame.groupby("month")["clock_contaminated"].agg(["size", "sum", "mean"])
    grouped["contaminated_pct"] = (100 * rates["mean"]).round(1)
    grouped["verdict"] = [
        "BOTTLENECK" if value > norm_min else "within norm" for value in grouped["p90_min"]
    ]
    return grouped.round(1)


@click.command()
@click.option(
    "--ivs-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Published lock-KPI export (IVS/NIS), the one carrying Wachttijd, "
    "Schuttijd, Passeertijd and Normpasseertijd per object.",
)
@click.option(
    "--output-csv",
    type=click.Path(path_type=Path),
    default=None,
    help="Optional path for the per-passage table, with the derived minute "
    "columns and the clock_contaminated flag.",
)
def cli(ivs_file: Path, output_csv: Optional[Path]) -> None:
    """Evaluate published lock KPIs and check they reconstruct from their own instants."""
    frame = load_published_kpis(ivs_file)

    locks = sorted(frame["lock"].dropna().unique())
    norms = sorted(frame["norm_min"].dropna().unique())
    if len(norms) != 1:
        raise click.ClickException(
            f"{ivs_file} mixes passing-duration norms {norms}. The verdict is "
            "measured against one norm, so a mixed export must be split per lock "
            "before it can be evaluated."
        )
    norm_min = float(norms[0])

    logger.info("=" * 78)
    logger.info(f"Published lock KPIs: {', '.join(locks)}")
    logger.info("=" * 78)
    logger.info(f"{len(frame):,} passage records, {frame['chamber'].nunique()} chamber(s), "
                f"norm {norm_min:.0f} min")

    logger.info("\nCan the published durations be reconstructed from the published instants?")
    print(tabulate(check_reconstruction(frame), headers="keys", tablefmt="github"))

    contaminated = int(frame["clock_contaminated"].sum())
    logger.info(
        f"\nClock contamination: {contaminated:,} of {len(frame):,} records "
        f"({100 * contaminated / len(frame):.1f}%) have turn assignment AFTER "
        f"entry green, so their waiting time is negative and their passing "
        f"duration starts from a bad instant."
    )

    logger.info(f"\nRichtlijnen Vaarwegen 4.2.5 reliability vs a {norm_min:.0f} min norm:")
    print(tabulate(verdict_table(frame, norm_min), headers="keys", tablefmt="github"))

    logger.info("\nPer month (clean subset), with the contamination rate beside it:")
    print(monthly_table(frame, norm_min).to_string())

    logger.info("\nPer chamber (clean subset):")
    clean = frame[~frame["clock_contaminated"]]
    per_chamber = clean.groupby("chamber").agg(
        passages=("passing_min", "size"),
        median_min=("passing_min", "median"),
        p90_min=("passing_min", lambda s: s.quantile(0.90)),
        within_norm_pct=("within_norm", lambda s: 100 * s.mean()),
    ).round(1)
    per_chamber["verdict"] = [
        "BOTTLENECK" if value > norm_min else "within norm" for value in per_chamber["p90_min"]
    ]
    print(per_chamber.to_string())

    if output_csv:
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(output_csv, index=False)
        logger.info(f"\nWrote per-passage table to {output_csv} ({len(frame):,} rows)")

    logger.info("=" * 78)
    logger.info("Done. The verdict is the model's reading of the figures, not a decision.")
    logger.info("=" * 78)


if __name__ == "__main__":
    cli()
