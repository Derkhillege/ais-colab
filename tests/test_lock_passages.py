import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString
from ais_shader.lock_reference import build_lock_reference
from ais_shader.lock_passages import compute_complex_passages

# Two Type-3 lock queue lines bracketing the complex: the southern line at
# latitude 0.00 and the northern one at 0.10.
SOUTH_LINE_Y = 0.0
NORTH_LINE_Y = 0.10

SEGMENT_VESSEL_DEFAULTS = {
    'VesselType': '70', 'VesselGroup': 'Cargo',
    'Length': 100.0, 'Width': 20.0, 'Draft': 5.0, 'speed_mps': 5.0,
}

PASSAGE_COLUMNS = [
    'lock_complex', 'lock_complex_isrs', 'method', 'offset_m', 'MMSI',
    'direction', 'entry_passage_id', 'exit_passage_id',
    'entry_time', 'exit_time', 'passing_duration_s',
    'passage_status', 'unproxied_boundaries',
]


def _passage_lines(offset_m=500.0, complex_name='Volkeraksluizen', isrs='NLVOL001'):
    return gpd.GeoDataFrame(
        {
            'PassageId': ['VK-SOUTH', 'VK-NORTH'],
            'Type': [3, 3],
            'ISRS': [isrs, isrs],
            'ObjectName': [complex_name, complex_name],
            'Offset': [offset_m, offset_m],
            'TravelDirection': ['Upstream', 'Downstream'],
        },
        geometry=[
            LineString([(-0.05, SOUTH_LINE_Y), (0.05, SOUTH_LINE_Y)]),
            LineString([(-0.05, NORTH_LINE_Y), (0.05, NORTH_LINE_Y)]),
        ],
        crs="EPSG:4326",
    )


def _segment(mmsi, start_xy, end_xy, start_time, duration_s, trip_id=None):
    row = dict(SEGMENT_VESSEL_DEFAULTS)
    row.update({
        'MMSI': mmsi,
        'trip_id': trip_id or f'{mmsi}_1',
        'sog': 10.0,
        'segment_start_time': pd.Timestamp(start_time),
        'segment_duration_s': float(duration_s),
        'geometry': LineString([start_xy, end_xy]),
    })
    return row


def _segments(rows):
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def _reference(offset_m=500.0):
    return build_lock_reference('Volkeraksluizen', _passage_lines(offset_m))


# A northbound passage. Segment 1 runs (0, -0.02) -> (0, 0.02) over 400s from
# 12:00:00, so it crosses the southern line at its midpoint: 12:03:20. Segment 2
# runs (0, 0.09) -> (0, 0.13) over 400s from 12:10:00, so it crosses the northern
# line a quarter of the way along: 12:11:40. The passing duration between those
# two interpolated instants is 500s.
#
# Every segment-boundary answer differs: start-to-start and end-to-end are both
# 600s, and the gap from segment 1's end to segment 2's start is 360s. So this
# fixture can tell interpolation from boundary arithmetic.
def _northbound_passage(mmsi='244000001'):
    return [
        _segment(mmsi, (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400),
        _segment(mmsi, (0.0, 0.09), (0.0, 0.13), '2026-11-20 12:10:00', 400),
    ]


INTERPOLATED_DURATION_S = 500.0
BOUNDARY_DURATIONS_S = (600.0, 360.0)


def test_vessel_getting_past_the_complex_yields_one_passage():
    out = compute_complex_passages(_segments(_northbound_passage()), _reference())

    assert len(out) == 1
    row = out.iloc[0]
    assert row['lock_complex'] == 'Volkeraksluizen'
    assert row['lock_complex_isrs'] == 'NLVOL001'
    assert row['MMSI'] == '244000001'
    assert row['passage_status'] == 'complete'
    assert row['entry_passage_id'] == 'VK-SOUTH'
    assert row['exit_passage_id'] == 'VK-NORTH'


def test_passing_duration_comes_from_interpolated_crossing_times():
    out = compute_complex_passages(_segments(_northbound_passage()), _reference())

    duration = out.iloc[0]['passing_duration_s']
    assert duration == pytest.approx(INTERPOLATED_DURATION_S, abs=1.0)
    for boundary_value in BOUNDARY_DURATIONS_S:
        assert duration != pytest.approx(boundary_value, abs=1.0), \
            "duration must come from the interpolated crossing, not a segment boundary"


def test_method_and_offset_are_carried_on_every_row():
    out = compute_complex_passages(_segments(_northbound_passage()), _reference(offset_m=300.0))

    row = out.iloc[0]
    assert row['method'] == 'euris'
    assert row['offset_m'] == pytest.approx(300.0), "read from the reference layer, not assumed"


def test_unproxied_boundaries_are_recorded_for_the_method():
    out = compute_complex_passages(_segments(_northbound_passage()), _reference())

    # ADR-0002: the comparison must record, per method, which clock boundaries
    # have no AIS proxy. Line-crossing geometry cannot see a gate or a mooring.
    recorded = out.iloc[0]['unproxied_boundaries']
    assert recorded, "the record must not be empty for a geometry-bounded method"
    for boundary in ['gates_closing', 'all_vessels_aboard', 'stern_clearing_exit_gate']:
        assert boundary in recorded


def test_direction_distinguishes_the_two_travel_directions():
    northbound = compute_complex_passages(_segments(_northbound_passage()), _reference())
    southbound_rows = [
        _segment('244000002', (0.0, 0.13), (0.0, 0.09), '2026-11-20 12:00:00', 400),
        _segment('244000002', (0.0, 0.02), (0.0, -0.02), '2026-11-20 12:10:00', 400),
    ]
    southbound = compute_complex_passages(_segments(southbound_rows), _reference())

    # The convention is the existing one: detect_line_crossings labels a
    # crossing 'up' or 'down' by the same normal-vector rule the passage
    # analysis uses, and this layer passes it through untranslated.
    assert {northbound.iloc[0]['direction'], southbound.iloc[0]['direction']} == {'up', 'down'}
    assert northbound.iloc[0]['direction'] != southbound.iloc[0]['direction']
    assert southbound.iloc[0]['entry_passage_id'] == 'VK-NORTH', "entered from the north"


def test_vessel_still_inside_when_the_window_ends_is_retained_and_labelled():
    # Crosses the southern line and the AIS window ends before it leaves.
    rows = [_segment('244000003', (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400)]

    out = compute_complex_passages(_segments(rows), _reference())

    assert len(out) == 1, "retained, not dropped"
    row = out.iloc[0]
    assert row['passage_status'] == 'entry_only'
    assert pd.isna(row['passing_duration_s'])
    assert pd.isna(row['exit_time'])
    assert row['entry_passage_id'] == 'VK-SOUTH'


def test_vessel_that_turns_back_without_getting_past_yields_no_passage():
    # Crosses the southern line northbound, then crosses the same line back
    # southbound: it never got past the lock complex, so it made no passage.
    rows = [
        _segment('244000004', (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400),
        _segment('244000004', (0.0, 0.02), (0.0, -0.02), '2026-11-20 12:20:00', 400),
    ]

    out = compute_complex_passages(_segments(rows), _reference())

    assert len(out) == 0, "crossing one line and returning is not a passage"


def test_two_vessels_are_paired_independently():
    # Interleaved in time: a naive global pairing would cross-match them.
    rows = (
        _northbound_passage('244000005')
        + [
            _segment('244000006', (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:05:00', 400),
            _segment('244000006', (0.0, 0.09), (0.0, 0.13), '2026-11-20 12:15:00', 400),
        ]
    )

    out = compute_complex_passages(_segments(rows), _reference())

    assert len(out) == 2
    assert set(out['MMSI']) == {'244000005', '244000006'}
    assert set(out['passage_status']) == {'complete'}


def test_empty_segments_return_a_typed_empty_result():
    empty = gpd.GeoDataFrame(
        {c: [] for c in list(SEGMENT_VESSEL_DEFAULTS) + ['MMSI', 'trip_id', 'sog',
                                                         'segment_start_time', 'segment_duration_s']},
        geometry=[], crs="EPSG:4326",
    )

    out = compute_complex_passages(empty, _reference())
    populated = compute_complex_passages(_segments(_northbound_passage()), _reference())

    assert len(out) == 0
    assert list(out.columns) == PASSAGE_COLUMNS
    assert out.dtypes.to_dict() == populated.dtypes.to_dict()


def test_schema_is_stable_for_a_populated_result():
    out = compute_complex_passages(_segments(_northbound_passage()), _reference())
    assert list(out.columns) == PASSAGE_COLUMNS
