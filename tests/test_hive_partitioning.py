"""
Regression tests for detect_hive_partitioning (data_loader.py): correctness of
partition-key/type detection, and that it no longer performs a full
input_path.rglob("*") walk of every leaf file (expensive on large hive
datasets with many partitions/files) to find the much shallower partition
directories.
"""
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
import pyarrow as pa
import pyarrow.dataset as pa_ds
import pyarrow.parquet as pq

from ais_shader.data_loader import detect_hive_partitioning, load_and_process_data


def _make_hive_dataset(root: Path, n_leaf_files_per_partition=5):
    for year in ("2021",):
        for month in ("03", "04"):
            part_dir = root / f"year={year}" / f"month={month}"
            part_dir.mkdir(parents=True)
            table = pa.table({"mmsi": [1, 2], "sog": [1.0, 2.0]})
            for i in range(n_leaf_files_per_partition):
                pq.write_table(table, part_dir / f"part-{i}.parquet")
    return root


def test_detects_partition_keys_and_values(tmp_path):
    _make_hive_dataset(tmp_path)
    partitioning = detect_hive_partitioning(tmp_path)
    assert partitioning is not None
    schema_names = partitioning.schema.names
    assert "year" in schema_names
    assert "month" in schema_names


def test_infers_types_matching_file_schema(tmp_path):
    # Partition values default to string so zero-padding survives the round
    # trip. This test covers the branch above that default: when the dataset's
    # own files carry the partition column, the file's type is the dataset
    # stating its intent and wins. Previously this test asserted int64 for
    # all-digit directory names, which is the heuristic that lost "03".
    part_dir = tmp_path / "year=2021"
    part_dir.mkdir(parents=True)
    pq.write_table(
        pa.table({"mmsi": [1, 2], "year": pa.array([2021, 2021], pa.int64())}),
        part_dir / "part-0.parquet",
    )

    partitioning = detect_hive_partitioning(tmp_path)

    assert pa.types.is_integer(partitioning.schema.field("year").type)


def test_non_directory_returns_none(tmp_path):
    f = tmp_path / "not_a_dir.txt"
    f.write_text("x")
    assert detect_hive_partitioning(f) is None


def test_non_hive_directory_returns_none(tmp_path):
    (tmp_path / "plainfile.parquet").write_text("not real parquet, doesn't matter for this check")
    assert detect_hive_partitioning(tmp_path) is None


def test_parquet_file_beside_partition_directories_is_rejected(tmp_path):
    # Two outputs written into one directory: a flat part file at the root next
    # to a hive tree. That root file's path carries no year/month/day, so dask
    # raises a bare KeyError from inside its parquet reader, naming neither the
    # dataset nor the file. Reject it here, where the path is still in hand.
    pq.write_table(pa.table({"mmsi": [1, 2]}), tmp_path / "part.0.parquet")
    part_dir = tmp_path / "year=2024" / "month=03" / "day=01"
    part_dir.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), part_dir / "part-0.parquet")

    with pytest.raises(ValueError) as excinfo:
        detect_hive_partitioning(tmp_path)

    message = str(excinfo.value)
    assert "part.0.parquet" in message
    assert "year" in message


@pytest.mark.parametrize("stray_name", ["part.0.parquet", "out.geoparquet"])
def test_stray_file_of_either_parquet_extension_is_rejected(tmp_path, stray_name):
    # ".geoparquet" is this project's own default output extension, so a stray
    # single-file output beside a partition tree is at least as likely as a
    # ".parquet" one. Missing it means dask silently drops that file's rows
    # instead of raising.
    pq.write_table(pa.table({"mmsi": [1, 2]}), tmp_path / stray_name)
    part_dir = tmp_path / "year=2024" / "month=03"
    part_dir.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), part_dir / "part-0.parquet")

    with pytest.raises(ValueError) as excinfo:
        detect_hive_partitioning(tmp_path)

    assert stray_name in str(excinfo.value)


def test_ragged_partition_tree_is_rejected(tmp_path):
    # The other shape of the same defect: year=2024 goes a level deeper than
    # year=2023, so files under year=2023 carry no month. Asserting on the
    # named sibling keeps this distinct from the stray-file case above.
    deep = tmp_path / "year=2024" / "month=03"
    deep.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), deep / "x.parquet")
    shallow = tmp_path / "year=2023"
    shallow.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), shallow / "x.parquet")

    with pytest.raises(ValueError) as excinfo:
        detect_hive_partitioning(tmp_path)

    message = str(excinfo.value)
    assert "year=2023" in message
    assert "month" in message


def test_zero_padded_partition_values_round_trip_unchanged(tmp_path):
    # The writers format year/month/day with strftime, so the values on disk
    # are zero-padded strings. Reading month=03 back as the integer 3 means
    # re-writing the same logical data produces month=3 -- a second directory
    # spelling for one partition, and a lost lexical ordering.
    part_dir = tmp_path / "year=2024" / "month=03" / "day=01"
    part_dir.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), part_dir / "part-0.parquet")

    partitioning = detect_hive_partitioning(tmp_path)
    table = pa_ds.dataset(tmp_path, partitioning=partitioning).to_table()

    assert table.column("year").to_pylist() == ["2024", "2024"]
    assert table.column("month").to_pylist() == ["03", "03"]
    assert table.column("day").to_pylist() == ["01", "01"]


@pytest.mark.parametrize("sub_level", ["year=2024", "year=2024/month=03", "year=2024/month=03/day=01"])
def test_pointing_at_a_sub_level_still_resolves_the_keys_above_it(tmp_path, sub_level):
    # The parent walk is gated on the input being part of a hive tree, so make
    # sure the gate did not break the case the walk exists for: an input part
    # way down the tree must still pick up the keys from its parents.
    part_dir = tmp_path / "year=2024" / "month=03" / "day=01"
    part_dir.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), part_dir / "part-0.parquet")

    partitioning = detect_hive_partitioning(tmp_path / sub_level)

    assert partitioning is not None
    assert set(partitioning.schema.names) == {"year", "month", "day"}


def test_plain_directory_under_equals_parent_returns_none(tmp_path):
    # A plain, non-hive dataset that merely happens to sit under a directory
    # with an "=" in its name must not acquire a phantom partition column.
    dataset = tmp_path / "run=42" / "plain.geoparquet"
    dataset.mkdir(parents=True)
    pq.write_table(pa.table({"mmsi": [1, 2]}), dataset / "part-0.parquet")

    assert detect_hive_partitioning(dataset) is None


def _write_points(path: Path):
    """A minimal EPSG:3857 point dataset, which load_and_process_data requires."""
    frame = pd.DataFrame({"mmsi": [1, 2], "longitude": [4.0, 4.1], "latitude": [52.0, 52.1]})
    gdf = gpd.GeoDataFrame(
        frame,
        geometry=gpd.points_from_xy(frame.longitude, frame.latitude),
        crs="EPSG:4326",
    ).to_crs("EPSG:3857")
    path.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path / "part-0.parquet")


def test_reading_a_plain_dataset_under_an_equals_parent_adds_no_column(tmp_path):
    # Returning None is not enough on its own: without an explicit partitioning
    # dask infers one from the path and adds the column straight back. This
    # reads through the loader so that reverting the call-site change fails
    # here, which asserting on detect_hive_partitioning alone does not.
    dataset = tmp_path / "source=rws" / "plain.geoparquet"
    _write_points(dataset)

    ddf = load_and_process_data(dataset)

    assert "source" not in ddf.columns
    assert list(ddf.columns) == ["mmsi", "longitude", "latitude", "geometry"]


def test_reading_a_hive_dataset_keeps_partition_columns_uncategorised(tmp_path):
    # The explicit partitioning exists so partition columns do not arrive as
    # dictionary/categorical types, which is what dask produces unaided.
    _write_points(tmp_path / "year=2024" / "month=03" / "day=01")

    ddf = load_and_process_data(tmp_path)

    for column in ("year", "month", "day"):
        assert not isinstance(ddf.dtypes[column], pd.CategoricalDtype)
    assert ddf["month"].head(1).tolist() == ["03"]


def test_partition_directory_names_survive_a_rewrite(tmp_path):
    # #20's round trip: read a partitioned dataset back and write it out
    # partitioned again; the directory names must be byte-identical, or the
    # same logical partition ends up under two spellings.
    source = tmp_path / "source"
    _write_points(source / "year=2024" / "month=03" / "day=01")
    original = sorted(p.name for p in source.rglob("*=*") if p.is_dir())

    ddf = load_and_process_data(source)
    rewritten = tmp_path / "rewritten"
    ddf.to_parquet(rewritten, partition_on=["year", "month", "day"])

    assert sorted(p.name for p in rewritten.rglob("*=*") if p.is_dir()) == original
    assert "month=03" in original


def test_does_not_recurse_into_leaf_files(tmp_path, monkeypatch):
    # The old implementation walked every leaf file via input_path.rglob("*")
    # to find partition-key directories. The fixed version only walks the
    # partition-key directory levels via Path.iterdir(), never Path.rglob().
    _make_hive_dataset(tmp_path, n_leaf_files_per_partition=50)

    original_rglob = Path.rglob

    def _fail_if_called(self, *args, **kwargs):
        raise AssertionError("detect_hive_partitioning should not call Path.rglob()")

    monkeypatch.setattr(Path, "rglob", _fail_if_called)
    try:
        partitioning = detect_hive_partitioning(tmp_path)
    finally:
        monkeypatch.setattr(Path, "rglob", original_rglob)

    assert partitioning is not None
