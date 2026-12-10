#!/usr/bin/env python3
"""
compare_lockage_inference.py

Check AIS-inferred lockages against the lock's own published passage register.

ADR-0003 names lockage inference the largest single risk in this work: locking
duration is a property of a lockage rather than of a vessel, so the Richtlijnen
Vaarwegen decomposition needs vessels grouped into shared lockages, and without
gate events that grouping must be inferred from AIS.

`ais_shader.lockages` supplies the inference and an exit-burst cross-check, but
that cross-check reads the same occupancy frame as the inference, so it cannot
fail in a way the inference does not -- its own docstring says so. The IOL/IVS
passage register gives a genuinely independent grouping instead: a row is one
vessel, and vessels sharing (chamber, event start) were locked together, recorded
by the lock's operator rather than derived from vessel positions.

This script reports both checks side by side so the weaker one can be read in
light of the stronger.

Inputs:
  --occupancy-file  chamber occupancy written by detect_euris_lock_events.py
  --register-file   IOL passage register CSV (semicolon separated)

Usage:
  uv run examples/detect_euris_lock_events.py \
      --input-file "data/ais/area=volkerak" --area-name volkerak
  uv run examples/compare_lockage_inference.py \
      --occupancy-file examples/data/volkerak_lock_events_chamber_occupancy.geoparquet \
      --register-file data/ivs/Volkerak_2026.csv
"""

from __future__ import annotations

import logging
from pathlib import Path

import click
import geopandas as gpd
import pandas as pd
from tabulate import tabulate

from ais_shader.lockages import (
    detect_exit_bursts,
    infer_lockages,
    score_lockage_agreement,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("compare_lockage_inference")

# The register writes its event instants in SAS style, e.g. 17Jan2026:16:53:00.
REGISTER_DATETIME_FORMAT = "%d%b%Y:%H:%M:%S"

REGISTER_COLUMNS = {
    "name": "naam",
    "event_start": "v05_06_Begindt_evenement",
    "chamber_code": "v10_1_Kolk",
    "vessels_in_convoy": "v14_Aantal_Schepen",
    "voyage_id": "v45_ReisID",
}


def load_occupancy(occupancy_file: Path) -> gpd.GeoDataFrame:
    """Chamber occupancy, with the column names `infer_lockages` expects.

    detect_euris_lock_events.py writes the interval bounds as first_seen and
    last_seen. They are renamed rather than aliased so that the semantic
    difference stays visible: last_seen is the final fix inside the chamber, which
    is a lower bound on the exit rather than the exit itself.
    """
    occupancy = gpd.read_parquet(occupancy_file)
    renames = {}
    if "chamber_name" not in occupancy.columns and "name" in occupancy.columns:
        renames["name"] = "chamber_name"
    if "entry_time" not in occupancy.columns and "first_seen" in occupancy.columns:
        renames["first_seen"] = "entry_time"
    if "exit_time" not in occupancy.columns and "last_seen" in occupancy.columns:
        renames["last_seen"] = "exit_time"
    return occupancy.rename(columns=renames)


def load_register(register_file: Path, utc_offset_hours: float) -> pd.DataFrame:
    """The published register, in UTC, with its lockage grouping made explicit."""
    raw = pd.read_csv(register_file, sep=";", dtype=str, encoding="utf-8-sig", low_memory=False)
    missing = [c for c in REGISTER_COLUMNS.values() if c not in raw.columns]
    if missing:
        raise click.ClickException(
            f"{register_file} is not an IOL passage register: it has no column(s) "
            f"{', '.join(missing)}. The published KPI export is a different shape "
            f"and carries no lockage grouping -- use evaluate_published_lock_kpis.py "
            f"for that one."
        )

    local = pd.to_datetime(raw[REGISTER_COLUMNS["event_start"]],
                           format=REGISTER_DATETIME_FORMAT, errors="coerce")
    frame = pd.DataFrame(
        {
            "lock": raw[REGISTER_COLUMNS["name"]],
            "chamber_code": raw[REGISTER_COLUMNS["chamber_code"]],
            "event_start_local": local,
            "event_start_utc": local - pd.Timedelta(hours=utc_offset_hours),
            "voyage_id": raw[REGISTER_COLUMNS["voyage_id"]],
        }
    )
    # A lockage is one chamber's levelling operation, so the chamber and the event
    # instant together identify it. Vessels sharing both were locked together.
    frame["lockage_id"] = (
        frame["chamber_code"].astype(str) + "@" + raw[REGISTER_COLUMNS["event_start"]].astype(str)
    )
    return frame


def _as_naive(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    return stamp.tz_localize(None) if stamp.tzinfo else stamp


def size_distribution(sizes: pd.Series, limit: int = 10) -> dict:
    counts = sizes.value_counts().sort_index()
    return {int(k): int(v) for k, v in counts.items() if k <= limit}


@click.command()
@click.option(
    "--occupancy-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Chamber occupancy GeoParquet from detect_euris_lock_events.py.",
)
@click.option(
    "--register-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="IOL passage register CSV, semicolon separated, one row per vessel.",
)
@click.option(
    "--utc-offset-hours",
    type=float,
    default=1.0,
    show_default=True,
    help="Hours to subtract from the register's local timestamps to reach UTC. "
    "The Netherlands is UTC+1 in winter and UTC+2 under summer time, and the "
    "register does not state which, so this is a deliberate input rather than "
    "a guess made on your behalf.",
)
@click.option(
    "--exclude-chamber-code",
    multiple=True,
    help="Register chamber code(s) to drop, repeatable. Use for structures the "
    "AIS run does not treat as commercial lock chambers -- at Volkeraksluizen "
    "code 4 is the Jachtensluis, a yacht lock at ~1.5 vessels per lockage.",
)
def cli(
    occupancy_file: Path,
    register_file: Path,
    utc_offset_hours: float,
    exclude_chamber_code: tuple[str, ...],
) -> None:
    """Compare AIS-inferred lockages with the published lockage grouping."""
    occupancy = load_occupancy(occupancy_file)
    inferred = infer_lockages(occupancy, chamber_name_col="chamber_name")
    grouped = inferred[inferred["lockage_id"].notna()]
    ais_sizes = grouped.groupby("lockage_id").size()

    window_start = _as_naive(pd.to_datetime(occupancy["entry_time"]).min())
    window_end = _as_naive(pd.to_datetime(occupancy["exit_time"]).max())

    logger.info("=" * 78)
    logger.info(f"AIS window (UTC): {window_start} -> {window_end}")
    logger.info("=" * 78)
    logger.info(
        f"AIS: {len(occupancy):,} occupancies -> {len(ais_sizes):,} lockages; "
        f"{int(inferred['lockage_id'].isna().sum()):,} ungrouped (no exit recorded)"
    )

    register = load_register(register_file, utc_offset_hours)
    in_window = register[
        register["event_start_utc"].between(window_start, window_end)
    ]
    if exclude_chamber_code:
        before = len(in_window)
        in_window = in_window[~in_window["chamber_code"].isin(exclude_chamber_code)]
        logger.info(
            f"Excluded chamber code(s) {', '.join(exclude_chamber_code)}: "
            f"{before - len(in_window):,} vessel rows dropped"
        )
    if in_window.empty:
        raise click.ClickException(
            f"the register holds no events between {window_start} and {window_end} "
            f"(UTC). Check --utc-offset-hours, and that the register covers the "
            f"dates the AIS does."
        )
    register_sizes = in_window.groupby("lockage_id").size()

    logger.info(
        f"Register: {len(in_window):,} vessel rows -> {len(register_sizes):,} lockages "
        f"in the same window"
    )

    comparison = [
        {
            "quantity": "lockages",
            "ais": len(ais_sizes),
            "published": len(register_sizes),
            "ais_over_published": round(len(ais_sizes) / max(len(register_sizes), 1), 2),
        },
        {
            "quantity": "vessels",
            "ais": int(ais_sizes.sum()),
            "published": len(in_window),
            "ais_over_published": round(ais_sizes.sum() / max(len(in_window), 1), 2),
        },
        {
            "quantity": "mean vessels per lockage",
            "ais": round(float(ais_sizes.mean()), 2),
            "published": round(float(register_sizes.mean()), 2),
            "ais_over_published": round(ais_sizes.mean() / max(register_sizes.mean(), 1e-9), 2),
        },
    ]
    logger.info("\nHeadline comparison:")
    print(tabulate(comparison, headers="keys", tablefmt="github"))

    logger.info("\nVessels per lockage -- the grouping itself, not just the count:")
    distribution = pd.DataFrame(
        {
            "AIS": pd.Series(size_distribution(ais_sizes)),
            "published": pd.Series(size_distribution(register_sizes)),
        }
    ).fillna(0).astype(int)
    distribution.index.name = "vessels_in_lockage"
    print(distribution.to_string())

    bursts = detect_exit_bursts(occupancy, chamber_name_col="chamber_name")
    agreement = score_lockage_agreement(inferred, bursts)
    logger.info("\nThe AIS-internal exit-burst check, for reference:")
    print(
        tabulate(
            [
                {
                    "pairs sharing a lockage": agreement.n_vessel_pairs_sharing_lockage,
                    "pairs sharing an exit burst": agreement.n_vessel_pairs_sharing_exit_burst,
                    "pairs sharing both": agreement.n_vessel_pairs_sharing_both,
                    "agreement (IoU)": round(agreement.agreement, 3),
                }
            ],
            headers="keys",
            tablefmt="github",
        )
    )
    logger.info(
        "Read that number against the published comparison above: both signals "
        "here come from one occupancy frame, so it cannot catch a vessel missing "
        "from both."
    )
    logger.info(f"Recorded bias: {agreement.known_bias}")

    if len(ais_sizes) > len(register_sizes):
        logger.info(
            "\nNOTE: AIS found MORE lockages than the register. That is "
            "fragmentation -- one levelling operation split in two when a "
            "member's occupancy interval failed to overlap the others -- and it "
            "is the opposite direction from the recorded under-detection bias, "
            "so lockage COUNT is an upper bound here even though membership "
            "remains a lower bound."
        )

    logger.info("=" * 78)
    logger.info("Done. These are inputs to ADR-0003's go/no-go, not the decision.")
    logger.info("=" * 78)


if __name__ == "__main__":
    cli()
