import logging
from pathlib import Path

import dask_geopandas
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

logger = logging.getLogger(__name__)

# Both extensions this project's writers produce. A stray data file of either
# kind beside a partition tree means the dataset has no single partition depth.
PARQUET_SUFFIXES = frozenset({".parquet", ".geoparquet"})


def detect_hive_partitioning(input_path: Path):
    if not input_path.is_dir():
        return None

    # Walk only the partition-key directory levels (each level is exactly one
    # "key=value" dir deep, e.g. year=/month=/day=), stopping as soon as a
    # level has no more "key=value" children -- a dataset can have many
    # thousands of leaf parquet files, and input_path.rglob("*") would stat
    # every single one of them just to find the much shallower partition
    # directories above them.
    #
    # One hive schema can only describe a dataset whose files all sit at the
    # same partition depth: dask looks up every declared key in each file's
    # own path and raises a bare KeyError from inside its parquet reader when
    # one is absent, naming neither the dataset nor the offending file. The
    # walk below therefore checks each level for uniformity as it goes, while
    # the offending path is still in hand.
    partition_keys = {}
    frontier = [input_path]
    while frontier:
        next_frontier = []
        level_keys = set()
        partitioned = []
        unpartitioned = []
        for d in frontier:
            kv_children = []
            stray_parquet = None
            for child in d.iterdir():
                if child.is_dir() and "=" in child.name:
                    key, value = child.name.split("=", 1)
                    if key:
                        kv_children.append((key, value, child))
                elif stray_parquet is None and child.is_file() and child.suffix in PARQUET_SUFFIXES:
                    stray_parquet = child
            if kv_children:
                keys_here = sorted({key for key, _, _ in kv_children})
                if stray_parquet is not None:
                    raise ValueError(
                        f"{input_path} mixes partition depths and cannot be read as a "
                        f"single hive-partitioned dataset: {stray_parquet} sits directly "
                        f"beside partition directories ({', '.join(keys_here)}=), so its "
                        f"path carries no value for the partition key(s) "
                        f"{', '.join(keys_here)}. Separate the flat output from the "
                        f"partitioned one, or point at whichever of the two you meant."
                    )
                partitioned.append(d)
                level_keys.update(keys_here)
                for key, value, child in kv_children:
                    partition_keys.setdefault(key, set()).add(value)
                    next_frontier.append(child)
            else:
                unpartitioned.append(d)
        if partitioned and unpartitioned:
            missing = ", ".join(sorted(level_keys))
            raise ValueError(
                f"{input_path} mixes partition depths and cannot be read as a single "
                f"hive-partitioned dataset: {unpartitioned[0]} has no '{missing}=' "
                f"subdirectory while its sibling {partitioned[0]} does, so files under "
                f"it carry no value for the partition key(s) {missing}. Level the "
                f"dataset out, or point at a subtree that is uniform."
            )
        frontier = next_frontier

    # The parent walk below exists so that pointing at an intermediate or leaf
    # level of a hive tree (.../year=2024/month=03) still resolves the keys
    # above it. It must not fire for a plain directory that merely happens to
    # sit under a path with an "=" in some segment, which would otherwise
    # invent a partition column the dataset never had.
    part_of_hive_tree = bool(partition_keys) or "=" in input_path.name
    if part_of_hive_tree:
        curr = input_path
        while curr and curr != curr.parent:
            if "=" in curr.name:
                key, val = curr.name.split("=", 1)
                if key:
                    partition_keys.setdefault(key, set()).add(val)
            curr = curr.parent

    if not partition_keys:
        return None

    # Load file schema to match type exactly. Only one parquet file's schema
    # is ever needed, so stop at the first match (glob() is a lazy generator)
    # rather than materializing every file in the dataset via list(...).
    file_schema = None
    try:
        first_parquet = next(input_path.glob("**/*.parquet"), None)
        if first_parquet is None:
            for parent in input_path.parents:
                first_parquet = next(parent.glob("*.parquet"), None)
                if first_parquet is not None:
                    break
        if first_parquet is not None:
            file_schema = pq.read_metadata(first_parquet).schema.to_arrow_schema()
    except Exception:
        logger.warning(
            f"Could not read Parquet schema near {input_path}; falling back to "
            "inferring partition column types from directory names.",
            exc_info=True,
        )

    # Partition values are strings on disk, and this tool's writers derive
    # year/month/day with strftime, so they are zero-padded ("03", "01").
    # Typing an all-digit value as an integer loses that padding, so the same
    # logical partition would be rewritten as month=3 rather than month=03.
    # Default to string and keep the directory names byte-for-byte; a type in
    # the file's own schema still wins, since that is the dataset stating its
    # own intent.
    partition_fields = []
    for key, values in sorted(partition_keys.items()):
        if file_schema and key in file_schema.names:
            inferred_type = file_schema.field(key).type
        else:
            inferred_type = pa.string()
        partition_fields.append((key, inferred_type))

    return ds.partitioning(pa.schema(partition_fields), flavor="hive")


def hive_read_kwargs(input_path: Path) -> dict:
    """Parquet read kwargs that pin the partitioning for ``input_path``.

    Always carries an explicit ``dataset.partitioning``, including when none
    was detected. Left without one, dask infers hive partitioning from the
    path, picks up a "key=value" directory from *above* the dataset, and adds
    a dictionary-typed column the dataset never had.

    Every reader should go through here rather than assembling the kwargs
    itself, so that the explicit-``None`` rule holds at all call sites.
    Propagates the ``ValueError`` raised for a dataset of non-uniform
    partition depth.
    """
    return {"dataset": {"partitioning": detect_hive_partitioning(input_path)}}


def load_and_process_data(input_file: Path, partitions: int = None):
    """
    Load preprocessed AIS data (already has geometry and spatial partitions).
    """
    logger.info(f"Loading preprocessed data from {input_file}...")

    # Read dask_geopandas object directly
    read_kwargs = {"categories": [], **hive_read_kwargs(Path(input_file))}
    ddf_geo = dask_geopandas.read_parquet(input_file, **read_kwargs)
    
    # Subset partitions if requested
    if partitions is not None:
        logger.info(f"Using first {partitions} partitions...")
        # Slicing drops spatial_partitions, so we need to preserve them
        original_spatial_partitions = ddf_geo.spatial_partitions
        ddf_geo = ddf_geo.partitions[:partitions]
        if original_spatial_partitions is not None:
             ddf_geo.spatial_partitions = original_spatial_partitions[:partitions]

    # Spatial partitions let render_tiles() prune whole partitions per tile via
    # .cx[] -- a meaningful speedup for country-scale, multi-partition datasets,
    # but unnecessary for a small, single-region dataset preprocessed with
    # --no-spatial-index. .cx[] still filters correctly without them, just
    # without that pruning, so this is a performance note, not a hard error.
    if ddf_geo.spatial_partitions is None:
        logger.warning("Spatial partitions not found in metadata; per-tile filtering will scan all partitions.")

    # Ensure CRS is correct (should be EPSG:3857 from preprocessing)
    if ddf_geo.crs != "EPSG:3857":
        raise ValueError(f"Unexpected CRS: {ddf_geo.crs}. Expected EPSG:3857.")
    
    return ddf_geo
