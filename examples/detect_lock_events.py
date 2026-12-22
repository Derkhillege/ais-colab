#!/usr/bin/env python3
"""
detect_lock_events.py

Detects lock chamber events -- chamber entry, exit, lock dwell / lockage cycle,
and chamber occupancy -- at *any* lock complex, from AIS point data and
Rijkswaterstaat FIS VNDS lock chamber geometries (sluiskolk_v, MapServer layer
65). Exports results as standardized GeoParquet (with explicit EPSG code).

The AIS source is not constrained: a EuRIS crawl, an anonymised operator export
or any other point dataset GeoPandas reads will do, provided it carries a vessel
identifier, a timestamp and a position.

Nothing here is specific to one lock. The chambers are whichever ones the RWS
layer publishes inside the *study area*, and the study area comes from one of
three sources, in this order of precedence:

  1. ``--area-file``, a polygon (GeoJSON, GeoPackage, ...) whose bounds are used;
  2. ``--bbox MINLON MINLAT MAXLON MAXLAT``, given literally;
  3. the extent of the AIS input itself, padded by ``--area-padding-m``.

Source 3 is what makes a lock the repo holds no polygon for runnable with no
extra files: point the script at that lock's AIS data and the chambers under
the data are the chambers reported.

Vocabulary follows docs/GLOSSARY.md: a *lock complex* is the whole structure at one
location, a *lock chamber* is one basin within it. This script reports per
chamber, because RWS sluiskolk_v is a chamber layer.

Usage:
  # Volkeraksluizen, from the study area polygon kept in the repo
  uv run python examples/detect_lock_events.py \
      --input-file examples/data/euris_crawl_20260925_115942.geoparquet \
      --area-file examples/data/volkerak.geojson --area-name volkerak

  # Sluis Eefde, with the study area taken from the AIS data itself
  uv run python examples/detect_lock_events.py \
      --input-file examples/data/eefde.geoparquet --area-name eefde

  # a directory of hive-partitioned parquet parts is accepted too
  uv run python examples/detect_lock_events.py \
      --input-file examples/data/area=volkerak --area-name volkerak
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

import click
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point, box
from tabulate import tabulate

from ais_shader.events import detect_polygon_entry_exit, extract_stationary_vessels
from ais_shader.preprocessing import get_vessel_group
from ais_shader.rws import fetch_rws_lock_chambers

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("detect_lock_events")

DEFAULT_OUTPUT_DIR = Path("examples/data")
DEFAULT_METRIC_CRS = "EPSG:28992"  # Amersfoort / RD New
DEFAULT_AREA_PADDING_M = 500.0

# The column on an RWS sluiskolk_v chamber carrying the chamber's own name.
# Another chamber source spells it differently -- EuRIS chamber areas use
# `ObjectName` (ais_shader.lock_reference.CHAMBER_NAME_COL) -- which is why this
# is an option rather than a constant the code reads directly.
DEFAULT_CHAMBER_NAME_COL = "name"

# Chamber attributes carried onto an occupancy row when the chamber layer
# publishes them. An absent one is simply not reported.
CHAMBER_METADATA_COLS = ("objectid", "isrsid", "length", "width")


def classify_vessel_group(shiptype: any) -> str:
    """Classify vessel into standard vessel groups."""
    return get_vessel_group(shiptype, {})


def slugify_area_name(raw: str) -> str:
    """A filename-safe lowercase slug, for naming one area's cache and outputs."""
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", str(raw)).strip("_").lower()
    return slug or "study_area"


@dataclass(frozen=True)
class StudyArea:
    """
    The window lock chambers are looked up in, and where that window came from.

    `source` is carried so the run can state which of the three sources decided
    the window: which chambers turn up -- or that none do -- is a fact about the
    window as much as about the lock, and the two are only told apart when the
    window is reported next to the result.
    """

    name: str
    bbox_4326: Tuple[float, float, float, float]
    source: str

    @property
    def slug(self) -> str:
        return slugify_area_name(self.name)


def padded_bounds_4326(
    gdf_4326: gpd.GeoDataFrame,
    pad_m: float,
    metric_crs: str = DEFAULT_METRIC_CRS,
) -> Tuple[float, float, float, float]:
    """
    The extent of `gdf_4326`, grown by `pad_m` metres on every side.

    The padding is applied in a metric CRS and only then converted back to
    degrees, so it is the same distance north and east rather than the same
    number of degrees.
    """
    if gdf_4326.empty:
        raise ValueError("cannot derive a study area from an empty AIS dataset")
    minx, miny, maxx, maxy = gdf_4326.to_crs(metric_crs).total_bounds
    padded = box(minx - pad_m, miny - pad_m, maxx + pad_m, maxy + pad_m)
    back = gpd.GeoSeries([padded], crs=metric_crs).to_crs("EPSG:4326")
    return tuple(float(v) for v in back.total_bounds)


def resolve_study_area(
    points_4326: gpd.GeoDataFrame,
    area_file: Optional[Path] = None,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    area_name: Optional[str] = None,
    fallback_name: str = "study_area",
    pad_m: float = DEFAULT_AREA_PADDING_M,
    metric_crs: str = DEFAULT_METRIC_CRS,
) -> StudyArea:
    """
    The study area to look lock chambers up in: a polygon, a bbox, or the data.

    Giving both a polygon and a bbox raises. A study area has one source, and
    silently preferring one of two explicitly stated windows would make the
    chambers found depend on an invisible precedence rule.
    """
    if area_file is not None and bbox is not None:
        raise click.UsageError(
            "--area-file and --bbox were both given; a study area has one source. "
            "Pass the polygon, or the bbox, or neither to use the AIS extent."
        )

    if area_file is not None:
        gdf_area = gpd.read_file(area_file)
        if gdf_area.empty:
            raise click.ClickException(
                f"study area file {area_file} holds no features, so it defines no window."
            )
        if gdf_area.crs is None:
            gdf_area = gdf_area.set_crs("EPSG:4326")
        bounds = gdf_area.to_crs("EPSG:4326").total_bounds
        return StudyArea(
            name=area_name or area_file.stem,
            bbox_4326=tuple(float(v) for v in bounds),
            source=f"study area polygon {area_file}",
        )

    if bbox is not None:
        minx, miny, maxx, maxy = (float(v) for v in bbox)
        if minx >= maxx or miny >= maxy:
            raise click.UsageError(
                f"--bbox {minx} {miny} {maxx} {maxy} is empty; expected "
                "MINLON MINLAT MAXLON MAXLAT in EPSG:4326."
            )
        return StudyArea(
            name=area_name or fallback_name,
            bbox_4326=(minx, miny, maxx, maxy),
            source="--bbox",
        )

    return StudyArea(
        name=area_name or fallback_name,
        bbox_4326=padded_bounds_4326(points_4326, pad_m, metric_crs),
        source=f"extent of the AIS input, padded by {pad_m:.0f} m",
    )


def load_ais_points(input_file: Path) -> gpd.GeoDataFrame:
    """
    AIS point fixes from a parquet file, a directory of parquet parts, or any
    other format GeoPandas reads.

    A directory is read whole, hive-partitioned layouts such as
    `area=.../year=.../month=.../day=...` included, because that is the layout
    this toolchain writes.
    """
    if input_file.is_dir():
        parts = sorted(input_file.rglob("*.parquet"))
        if not parts:
            raise click.ClickException(
                f"no .parquet parts found under {input_file}; pass a parquet file, or a "
                "directory holding parquet parts."
            )
        logger.info(f"Reading {len(parts):,} parquet part file(s) under {input_file}...")
        frames = [gpd.read_parquet(p) for p in parts]
        crs = next((f.crs for f in frames if f.crs is not None), None)
        gdf = gpd.GeoDataFrame(
            pd.concat(frames, ignore_index=True), geometry="geometry", crs=crs
        )
    elif input_file.suffix in {".geoparquet", ".parquet"}:
        gdf = gpd.read_parquet(input_file)
    else:
        gdf = gpd.read_file(input_file)

    if gdf.empty:
        raise click.ClickException(f"AIS input {input_file} holds no point fixes.")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    return gdf.to_crs("EPSG:4326")


def load_or_fetch_lock_chambers(
    lock_file: Path,
    bbox_4326: Tuple[float, float, float, float],
    metric_crs: str = DEFAULT_METRIC_CRS,
    refresh: bool = False,
) -> gpd.GeoDataFrame:
    """
    Lock chamber geometries, from a cached GeoParquet or fetched live from the
    RWS MapServer sluiskolk_v layer for `bbox_4326` and then cached.

    The cache path is derived from the study area by the caller, so a cached
    file is only ever reused for the area it was fetched for; `refresh`
    re-fetches over an existing one.
    """
    if lock_file.exists() and not refresh:
        logger.info(f"Loading lock chambers from cached file: {lock_file}")
        if lock_file.suffix in {".geoparquet", ".parquet"}:
            gdf = gpd.read_parquet(lock_file)
        else:
            gdf = gpd.read_file(lock_file)
    else:
        logger.info(
            f"Querying RWS MapServer Layer 65 (sluiskolk_v) for bbox: {bbox_4326}"
        )
        gdf = fetch_rws_lock_chambers(bbox=bbox_4326, out_crs="EPSG:4326")
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        gdf.to_parquet(lock_file)
        logger.info(f"Cached {len(gdf)} lock chambers to {lock_file}")

    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    return gdf.to_crs(metric_crs)


def make_segments_from_points(
    gdf_pts: gpd.GeoDataFrame,
    metric_crs: str = DEFAULT_METRIC_CRS,
    max_duration_s: float = 300.0,
) -> Tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """
    Construct 2-point line segments from sorted point fixes per trip_id.

    Returns:
        (gdf_pts_metric, gdf_segs_metric)
    """
    if gdf_pts.empty:
        raise ValueError("Input AIS points GeoDataFrame is empty.")
    if gdf_pts.crs is None:
        raise ValueError("Input AIS points must have a defined CRS.")

    time_col = "base_date_time" if "base_date_time" in gdf_pts.columns else "timestamp"
    if time_col not in gdf_pts.columns:
        raise KeyError(
            "Input AIS data must contain 'base_date_time' or 'timestamp' column."
        )

    vessel_col = "mmsi" if "mmsi" in gdf_pts.columns else "MMSI"
    if vessel_col not in gdf_pts.columns:
        raise KeyError("Input AIS data must contain 'mmsi' or 'MMSI' column.")

    logger.info(f"Projecting {len(gdf_pts):,} point fixes to {metric_crs}...")
    gdf_metric = gdf_pts.to_crs(metric_crs).copy()
    gdf_metric[time_col] = pd.to_datetime(gdf_metric[time_col])

    if "trip_id" not in gdf_metric.columns:
        gdf_metric["trip_id"] = gdf_metric[vessel_col].astype(str) + "_voyage1"

    sorted_df = gdf_metric.sort_values(by=["trip_id", time_col]).reset_index(drop=True)

    # Deduplicate consecutive identical coordinates for moving vessels
    coords_all = np.column_stack(
        [sorted_df.geometry.x.values, sorted_df.geometry.y.values]
    )
    trips_all = sorted_df["trip_id"].values
    sogs_all = (
        sorted_df["sog"].values
        if "sog" in sorted_df.columns
        else np.zeros(len(sorted_df))
    )

    same_trip = trips_all[1:] == trips_all[:-1]
    same_coord = (coords_all[1:, 0] == coords_all[:-1, 0]) & (
        coords_all[1:, 1] == coords_all[:-1, 1]
    )
    is_moving = sogs_all[1:] >= 0.5
    drop_mask = np.zeros(len(sorted_df), dtype=bool)
    drop_mask[1:] = same_trip & same_coord & is_moving
    n_dedup = int(drop_mask.sum())
    if n_dedup > 0:
        logger.info(f"Deduplicated {n_dedup:,} repeated GPS pings on moving vessels.")
        sorted_df = sorted_df[~drop_mask].copy().reset_index(drop=True)

    shifted = sorted_df.groupby("trip_id").shift(-1)
    mask = shifted[time_col].notna()

    p1 = sorted_df[mask]
    p2 = shifted[mask]

    coords1 = np.column_stack([p1.geometry.x.values, p1.geometry.y.values])
    coords2 = np.column_stack([p2.geometry.x.values, p2.geometry.y.values])
    identical = (coords1 == coords2).all(axis=1)
    if np.any(identical):
        coords2[identical] = coords1[identical] + [0.05, 0.05]
    geoms = [LineString([c1, c2]) for c1, c2 in zip(coords1, coords2)]

    t1 = pd.to_datetime(p1[time_col]).values
    t2 = pd.to_datetime(p2[time_col]).values
    durations = (t2 - t1) / np.timedelta64(1, "s")

    valid = (durations > 0) & (durations <= max_duration_s)
    v_lens = np.array([g.length for g in geoms])
    speeds_mps = v_lens / np.maximum(durations, 1e-3)

    lengths = (
        p1["length"].values if "length" in p1.columns else np.full(len(p1), np.nan)
    )
    widths = p1["beam"].values if "beam" in p1.columns else np.full(len(p1), np.nan)
    drafts = p1["draft"].values if "draft" in p1.columns else np.zeros(len(p1))
    shiptypes = (
        p1["shiptypeAIS"].values if "shiptypeAIS" in p1.columns else np.full(len(p1), 0)
    )
    vessel_groups = [classify_vessel_group(st) for st in shiptypes[valid]]

    to_bows = (
        p1["to_bow"].values if "to_bow" in p1.columns else np.full(len(p1), np.nan)
    )
    to_sterns = (
        p1["to_stern"].values if "to_stern" in p1.columns else np.full(len(p1), np.nan)
    )
    to_ports = (
        p1["to_port"].values if "to_port" in p1.columns else np.full(len(p1), np.nan)
    )
    to_starboards = (
        p1["to_starboard"].values
        if "to_starboard" in p1.columns
        else np.full(len(p1), np.nan)
    )

    df_segs = pd.DataFrame(
        {
            "MMSI": p1[vessel_col].values[valid].astype(str),
            "trip_id": p1["trip_id"].values[valid],
            "VesselType": shiptypes[valid],
            "VesselGroup": vessel_groups,
            "Length": lengths[valid],
            "Width": widths[valid],
            "to_bow": to_bows[valid],
            "to_stern": to_sterns[valid],
            "to_port": to_ports[valid],
            "to_starboard": to_starboards[valid],
            "Draft": drafts[valid],
            "segment_start_time": pd.to_datetime(t1[valid]),
            "segment_end_time": pd.to_datetime(t2[valid]),
            "DurationMinutes": np.round(durations[valid] / 60.0, 2),
            "speed_mps": speeds_mps[valid],
            "sog": p1["sog"].values[valid] if "sog" in p1.columns else np.nan,
            "segment_duration_s": durations[valid],
        }
    )

    geoms_valid = [g for g, v in zip(geoms, valid) if v]
    gdf_segs = gpd.GeoDataFrame(df_segs, geometry=geoms_valid, crs=metric_crs)
    logger.info(f"Generated {len(gdf_segs):,} metric line segments.")
    return gdf_metric, gdf_segs


def make_trajectories_from_points(
    gdf_pts: gpd.GeoDataFrame,
    metric_crs: str = DEFAULT_METRIC_CRS,
) -> gpd.GeoDataFrame:
    """Construct continuous voyage LineStrings from sorted point fixes grouped by trip_id."""
    time_col = "base_date_time" if "base_date_time" in gdf_pts.columns else "timestamp"
    vessel_col = "mmsi" if "mmsi" in gdf_pts.columns else "MMSI"
    sorted_df = gdf_pts.sort_values(by=["trip_id", time_col])

    geoms, records = [], []
    for trip_id, grp in sorted_df.groupby("trip_id"):
        coords = np.column_stack([grp.geometry.x.values, grp.geometry.y.values])
        if len(coords) < 2:
            geom = Point(coords[0])
        else:
            geom = LineString(coords)

        first_row = grp.iloc[0]
        records.append(
            {
                "trip_id": trip_id,
                "MMSI": str(first_row[vessel_col]),
                "VesselGroup": classify_vessel_group(first_row.get("shiptypeAIS", 0)),
                "Length": first_row.get("length", np.nan),
                "Width": first_row.get("beam", np.nan),
                "to_bow": first_row.get("to_bow", np.nan),
                "to_stern": first_row.get("to_stern", np.nan),
                "to_port": first_row.get("to_port", np.nan),
                "to_starboard": first_row.get("to_starboard", np.nan),
                "TrackStartTime": grp[time_col].min(),
                "TrackEndTime": grp[time_col].max(),
                "PointCount": len(grp),
            }
        )
        geoms.append(geom)

    return gpd.GeoDataFrame(pd.DataFrame(records), geometry=geoms, crs=metric_crs)


def chamber_join_frame(
    locks_metric: gpd.GeoDataFrame,
    chamber_name_col: str = DEFAULT_CHAMBER_NAME_COL,
) -> gpd.GeoDataFrame:
    """
    The chamber columns to carry into a spatial join, each prefixed `chamber_`.

    Prefixing is what keeps a chamber's own `length` and `width` distinguishable
    from the vessel's: `gpd.sjoin` otherwise suffixes whichever names the two
    frames share, so the result would depend on which attributes a given chamber
    layer happens to publish. Only the columns actually present are taken.
    """
    if chamber_name_col not in locks_metric.columns:
        raise click.ClickException(
            f"lock chamber layer has no column {chamber_name_col!r} to name chambers by; "
            f"pass --chamber-name-col. Available: {sorted(locks_metric.columns)}"
        )
    keep = [chamber_name_col] + [
        c
        for c in CHAMBER_METADATA_COLS
        if c in locks_metric.columns and c != chamber_name_col
    ]
    renamed = {c: f"chamber_{c}" for c in keep}
    return locks_metric[keep + ["geometry"]].rename(columns=renamed)


def detect_chamber_occupancy(
    pts_metric: gpd.GeoDataFrame,
    locks_metric: gpd.GeoDataFrame,
    chamber_name_col: str = DEFAULT_CHAMBER_NAME_COL,
) -> gpd.GeoDataFrame:
    """Identify vessels currently inside lock chambers with latest status and speed."""
    vessel_col = "mmsi" if "mmsi" in pts_metric.columns else "MMSI"
    time_col = (
        "base_date_time" if "base_date_time" in pts_metric.columns else "timestamp"
    )

    chambers = chamber_join_frame(locks_metric, chamber_name_col)
    name_col = f"chamber_{chamber_name_col}"
    joined = gpd.sjoin(pts_metric, chambers, predicate="within")
    if joined.empty:
        return gpd.GeoDataFrame(
            columns=[
                "MMSI",
                "chamber_name",
                "chamber_id",
                "isrsid",
                "sog",
                "cog",
                "observation_time",
                "status",
                "geometry",
            ],
            geometry=[],
            crs=pts_metric.crs,
        )

    records = []
    geoms = []
    for (mmsi, chamber_name), grp in joined.groupby([vessel_col, name_col]):
        latest = grp.sort_values(by=time_col).iloc[-1]
        mean_sog = float(grp["sog"].mean()) if "sog" in grp.columns else 0.0
        dwell_seconds = (grp[time_col].max() - grp[time_col].min()).total_seconds()
        status_str = "moored_in_chamber" if mean_sog < 0.5 else "transiting_chamber"

        records.append(
            {
                "MMSI": str(mmsi),
                "chamber_name": chamber_name,
                "chamber_id": latest.get("chamber_objectid"),
                "isrsid": latest.get("chamber_isrsid"),
                "chamber_length": latest.get("chamber_length"),
                "chamber_width": latest.get("chamber_width"),
                "vessel_length": latest.get("length"),
                "vessel_beam": latest.get("beam"),
                "to_bow": latest.get("to_bow"),
                "to_stern": latest.get("to_stern"),
                "to_port": latest.get("to_port"),
                "to_starboard": latest.get("to_starboard"),
                "sog": float(latest.get("sog", 0.0)),
                "cog": float(latest.get("cog", 0.0)),
                "status": status_str,
                "pings_inside": len(grp),
                "first_seen": grp[time_col].min(),
                "last_seen": grp[time_col].max(),
                "dwell_duration_m": round(dwell_seconds / 60.0, 2),
            }
        )
        geoms.append(latest.geometry)

    return gpd.GeoDataFrame(pd.DataFrame(records), geometry=geoms, crs=pts_metric.crs)


def _fmt_metres(value: any) -> str:
    """A chamber dimension as metres, or a dash when the layer does not publish it."""
    try:
        if value is None or pd.isna(value):
            return "-"
        return f"{float(value):.1f} m"
    except (TypeError, ValueError):
        return "-"


@click.command()
@click.option(
    "--input-file",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Input AIS points dataset: a .geoparquet/.parquet file, a directory of "
    "parquet parts, or any other format GeoPandas reads.",
)
@click.option(
    "--area-file",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Study area polygon (GeoJSON, GeoPackage, ...). Its bounds decide which lock "
    "chambers are looked up. Omit to use --bbox, or the AIS extent.",
)
@click.option(
    "--bbox",
    nargs=4,
    type=float,
    default=None,
    help="Study area as MINLON MINLAT MAXLON MAXLAT in EPSG:4326, instead of --area-file.",
)
@click.option(
    "--area-name",
    default=None,
    help="Name for the study area, used in the report and to name the default cache and "
    "output files. Defaults to the --area-file stem, else the input file stem.",
)
@click.option(
    "--area-padding-m",
    type=float,
    default=DEFAULT_AREA_PADDING_M,
    show_default=True,
    help="Padding applied when the study area is derived from the AIS extent.",
)
@click.option(
    "--lock-chambers-file",
    type=click.Path(path_type=Path),
    default=None,
    help="Lock chamber polygons GeoParquet, cached or live queried. "
    "Defaults to examples/data/<area>_lock_chambers.geoparquet.",
)
@click.option(
    "--refresh-chambers",
    is_flag=True,
    default=False,
    help="Re-query the RWS chamber layer even when the cache file already exists.",
)
@click.option(
    "--chamber-name-col",
    default=DEFAULT_CHAMBER_NAME_COL,
    show_default=True,
    help="Column naming each chamber in the chamber layer (EuRIS chamber areas use "
    "'ObjectName').",
)
@click.option(
    "--metric-crs",
    default=DEFAULT_METRIC_CRS,
    show_default=True,
    help="Projected CRS the geometry work and the outputs are in.",
)
@click.option(
    "--output-parquet",
    type=click.Path(path_type=Path),
    default=None,
    help="Output lock events GeoParquet (.geoparquet). "
    "Defaults to examples/data/<area>_lock_events.geoparquet.",
)
@click.option(
    "--merge-gap-minutes",
    type=float,
    default=5.0,
    show_default=True,
    help="Merge gap in minutes for brief entry/exit jitter inside lock chambers.",
)
def cli(
    input_file: Path,
    area_file: Optional[Path],
    bbox: Optional[Tuple[float, float, float, float]],
    area_name: Optional[str],
    area_padding_m: float,
    lock_chambers_file: Optional[Path],
    refresh_chambers: bool,
    chamber_name_col: str,
    metric_crs: str,
    output_parquet: Optional[Path],
    merge_gap_minutes: float,
):
    """Detect lock chamber events and chamber occupancy at any lock, to GeoParquet."""
    logger.info("=" * 80)
    logger.info("Lock Events Detection Pipeline")
    logger.info("=" * 80)

    # click gives an unset multi-value option as an empty tuple, not None.
    bbox = tuple(bbox) if bbox else None

    # 1. Load AIS Points -- first, because the study area may be derived from them
    logger.info(f"Loading AIS point fixes from {input_file}...")
    gdf_raw = load_ais_points(input_file)

    # 2. Resolve the study area and the paths named after it
    area = resolve_study_area(
        gdf_raw,
        area_file=area_file,
        bbox=bbox,
        area_name=area_name,
        fallback_name=input_file.stem,
        pad_m=area_padding_m,
        metric_crs=metric_crs,
    )
    minx, miny, maxx, maxy = area.bbox_4326
    logger.info(f"Study area {area.name!r} from {area.source}")
    logger.info(
        f"Study area bounding box (EPSG:4326): Lon [{minx:.4f}, {maxx:.4f}], "
        f"Lat [{miny:.4f}, {maxy:.4f}]"
    )

    if lock_chambers_file is None:
        lock_chambers_file = DEFAULT_OUTPUT_DIR / f"{area.slug}_lock_chambers.geoparquet"
    if output_parquet is None:
        output_parquet = DEFAULT_OUTPUT_DIR / f"{area.slug}_lock_events.geoparquet"

    # 3. Load Lock Chambers
    lock_chambers_metric = load_or_fetch_lock_chambers(
        lock_chambers_file,
        area.bbox_4326,
        metric_crs=metric_crs,
        refresh=refresh_chambers,
    )
    if lock_chambers_metric.empty:
        raise click.ClickException(
            f"the RWS chamber layer publishes no lock chamber inside study area "
            f"{area.name!r} ({area.source}): bbox {area.bbox_4326}. With no chamber "
            "there is no lock event to detect -- widen the area, or check the bbox."
        )
    logger.info(
        f"Loaded {len(lock_chambers_metric)} lock chamber(s) in {area.name} "
        f"(CRS: {lock_chambers_metric.crs})."
    )

    # 4. Build Segments and Trajectories
    pts_metric, segs_metric = make_segments_from_points(gdf_raw, metric_crs=metric_crs)
    trajectories_metric = make_trajectories_from_points(
        pts_metric, metric_crs=metric_crs
    )

    # 5. Detect Lock Chamber Transitions (Entry / Exit)
    logger.info(
        "Detecting lock chamber entry and exit events with polygon transition algorithm..."
    )
    lock_events_4326 = detect_polygon_entry_exit(
        segments_gdf=segs_metric,
        polygons_gdf=lock_chambers_metric,
        polygon_id_col=chamber_name_col,
        merge_gap_minutes=merge_gap_minutes,
    )
    lock_events_metric = (
        lock_events_4326.to_crs(metric_crs)
        if not lock_events_4326.empty
        else lock_events_4326
    )

    # 6. Detect Current Chamber Occupancy (dwell / active vessels)
    logger.info("Detecting lock chamber occupancy and vessel dwell fixes...")
    occupancy_metric = detect_chamber_occupancy(
        pts_metric, lock_chambers_metric, chamber_name_col=chamber_name_col
    )

    # 7. Extract Stationary Vessels
    logger.info("Extracting stationary vessels and moored dwell fixes...")
    stationary_metric = extract_stationary_vessels(segs_metric, min_moving_speed=0.5)

    # 8. Summary Report
    heading = f"LOCK CHAMBERS IN STUDY AREA: {area.name.upper()}"
    print("\n" + "=" * 80)
    print(heading)
    print("=" * 80)
    chambers_table = []
    for _, ch in lock_chambers_metric.iterrows():
        chambers_table.append(
            [
                ch.get("objectid"),
                ch.get(chamber_name_col),
                ch.get("isrsid"),
                _fmt_metres(ch.get("length")),
                _fmt_metres(ch.get("width")),
            ]
        )
    print(
        tabulate(
            chambers_table,
            headers=["ID", "Chamber Name", "ISRS ID", "Length", "Width"],
            tablefmt="github",
        )
    )

    print("\n" + "=" * 80)
    print("CHAMBER OCCUPANCY (VESSELS CURRENTLY INSIDE CHAMBERS)")
    print("=" * 80)
    if not occupancy_metric.empty:
        occ_table = []
        for _, occ in occupancy_metric.iterrows():
            occ_table.append(
                [
                    occ.get("MMSI"),
                    occ.get("chamber_name"),
                    occ.get("status"),
                    f"{occ.get('sog', 0.0):.1f} kts",
                    occ.get("pings_inside"),
                    str(occ.get("last_seen")),
                ]
            )
        print(
            tabulate(
                occ_table,
                headers=[
                    "MMSI/Track",
                    "Chamber",
                    "Status",
                    "SOG",
                    "Pings",
                    "Last Seen",
                ],
                tablefmt="github",
            )
        )
    else:
        print("No vessels currently detected inside lock chambers.")

    print("\n" + "=" * 80)
    print("LOCK CHAMBER TRANSITION EVENTS")
    print("=" * 80)
    if not lock_events_metric.empty:
        evt_table = []
        for _, ev in lock_events_metric.iterrows():
            entry_t = ev.get("entry_time")
            exit_t = ev.get("exit_time")
            dwell_m = (
                round((exit_t - entry_t).total_seconds() / 60.0, 1)
                if pd.notna(entry_t) and pd.notna(exit_t)
                else "In Chamber"
            )
            evt_table.append(
                [
                    ev.get("MMSI"),
                    ev.get(chamber_name_col),
                    ev.get("VesselGroup"),
                    str(entry_t),
                    str(exit_t),
                    dwell_m,
                ]
            )
        print(
            tabulate(
                evt_table,
                headers=[
                    "MMSI",
                    "Chamber",
                    "Group",
                    "Entry Time",
                    "Exit Time",
                    "Dwell (min)",
                ],
                tablefmt="github",
            )
        )
    else:
        print(
            "No chamber boundary crossing transitions observed in current time window."
        )

    # 9. Save GeoParquet outputs with the explicit metric CRS
    output_parquet.parent.mkdir(parents=True, exist_ok=True)
    out_stem = output_parquet.stem.replace(".geoparquet", "")
    out_dir = output_parquet.parent

    # Save primary events or occupancy to output_parquet
    primary_output = (
        lock_events_metric if not lock_events_metric.empty else occupancy_metric
    )
    logger.info(
        f"Saving primary lock events GeoParquet ({primary_output.crs}) to {output_parquet}..."
    )
    primary_output.to_parquet(output_parquet)

    # Save companion layers to standardized GeoParquet files
    occupancy_file = out_dir / f"{out_stem}_chamber_occupancy.geoparquet"
    occupancy_metric.to_parquet(occupancy_file)
    logger.info(
        f"Saved chamber occupancy GeoParquet ({occupancy_metric.crs}) to {occupancy_file} ({occupancy_file.stat().st_size / 1024:.1f} KB)"
    )

    trajectories_file = out_dir / f"{out_stem}_trajectories.geoparquet"
    trajectories_metric.to_parquet(trajectories_file)
    logger.info(
        f"Saved trajectories GeoParquet ({trajectories_metric.crs}) to {trajectories_file} ({trajectories_file.stat().st_size / 1024:.1f} KB)"
    )

    stationary_file = out_dir / f"{out_stem}_stationary.geoparquet"
    stationary_metric.to_parquet(stationary_file)
    logger.info(
        f"Saved stationary vessels GeoParquet ({stationary_metric.crs}) to {stationary_file} ({stationary_file.stat().st_size / 1024:.1f} KB)"
    )

    logger.info("=" * 80)
    logger.info(f"Lock events detection for {area.name} completed successfully!")
    logger.info("=" * 80)


if __name__ == "__main__":
    cli()
