import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Polygon
from ais_shader.lock_reference import build_lock_reference
from ais_shader.lock_passages import compute_complex_passages
from ais_shader.lock_chamber_attribution import (
    attribute_passages_to_chambers,
    summarise_chamber_attribution,
)

COMPLEX = 'Volkeraksluizen'
COMPLEX_ISRS = 'NLVOL001'
OTHER_COMPLEX_ISRS = 'NLVOL002'

SEGMENT_VESSEL_DEFAULTS = {
    'VesselType': '70', 'VesselGroup': 'Cargo',
    'Length': 100.0, 'Width': 20.0, 'Draft': 5.0, 'speed_mps': 5.0,
}


def _passage_lines():
    return gpd.GeoDataFrame(
        {
            'PassageId': ['VK-SOUTH', 'VK-NORTH'],
            'Type': [3, 3],
            'ISRS': [COMPLEX_ISRS, COMPLEX_ISRS],
            'ObjectName': [COMPLEX, COMPLEX],
            'Offset': [500.0, 500.0],
            'TravelDirection': ['Upstream', 'Downstream'],
        },
        geometry=[
            LineString([(-0.05, 0.0), (0.05, 0.0)]),
            LineString([(-0.05, 0.10), (0.05, 0.10)]),
        ],
        crs="EPSG:4326",
    )


def _chamber(name, y_low, y_high, complex_isrs=COMPLEX_ISRS):
    return {
        'ISRS': f'ch-{name}',
        'ObjectName': name,
        'slslocode': complex_isrs,
        'geometry': Polygon([(-0.01, y_low), (0.01, y_low), (0.01, y_high), (-0.01, y_high)]),
    }


def _chambers(rows):
    return gpd.GeoDataFrame(rows, geometry='geometry', crs="EPSG:4326")


def _segment(mmsi, start_xy, end_xy, start_time, duration_s):
    row = dict(SEGMENT_VESSEL_DEFAULTS)
    row.update({
        'MMSI': mmsi, 'trip_id': f'{mmsi}_1', 'sog': 10.0,
        'segment_start_time': pd.Timestamp(start_time),
        'segment_duration_s': float(duration_s),
        'geometry': LineString([start_xy, end_xy]),
    })
    return row


# Crossing segments: south line at 12:03:20, north line at 12:11:40.
def _passage_segments(mmsi='244000001'):
    return [
        _segment(mmsi, (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400),
        _segment(mmsi, (0.0, 0.09), (0.0, 0.13), '2026-11-20 12:10:00', 400),
    ]


# A single clean visit to a chamber spanning y 0.040..0.060: enters at 0.040
# (12:05:30) and leaves at 0.060 (12:06:30).
def _clean_chamber_visit(mmsi='244000001'):
    return [
        _segment(mmsi, (0.0, 0.035), (0.0, 0.045), '2026-11-20 12:05:00', 60),
        _segment(mmsi, (0.0, 0.055), (0.0, 0.065), '2026-11-20 12:06:00', 60),
    ]


def _run(segment_rows, chamber_rows, merge_gap_minutes=10.0):
    segments = gpd.GeoDataFrame(segment_rows, crs="EPSG:4326")
    reference = build_lock_reference(COMPLEX, _passage_lines(), _chambers(chamber_rows))
    passages = compute_complex_passages(segments, reference)
    return attribute_passages_to_chambers(
        passages, segments, reference, merge_gap_minutes=merge_gap_minutes
    )


def test_passage_is_attributed_to_the_chamber_it_occupied():
    out = _run(_passage_segments() + _clean_chamber_visit(), [_chamber('Westkolk', 0.040, 0.060)])

    assert len(out) == 1
    row = out.iloc[0]
    assert row['lock_chamber'] == 'Westkolk'
    assert row['attribution_status'] == 'attributed'
    assert row['n_chamber_candidates'] == 1
    assert row['passing_duration_s'] == pytest.approx(500.0, abs=1.0), \
        "the passage's own measures survive attribution unchanged"


def test_passage_matching_no_chamber_area_is_labelled_and_retained():
    # The chamber sits north of the complex, nowhere the vessel went.
    out = _run(_passage_segments() + _clean_chamber_visit(), [_chamber('Westkolk', 0.20, 0.21)])

    assert len(out) == 1, "retained, never dropped"
    row = out.iloc[0]
    assert row['attribution_status'] == 'unattributed'
    assert pd.isna(row['lock_chamber'])
    assert row['n_chamber_candidates'] == 0
    assert row['passing_duration_s'] == pytest.approx(500.0, abs=1.0)


def test_in_chamber_reception_flicker_is_absorbed_into_one_visit():
    # AIS reception inside a chamber is poor, so a vessel sitting still
    # flickers across the boundary. Entries/exits at 12:05:30, 12:06:40,
    # 12:07:20, 12:08:30: merged this is one 180s visit, unmerged the first
    # fragment is only 70s.
    flicker = [
        _segment('244000001', (0.0, 0.035), (0.0, 0.045), '2026-11-20 12:05:00', 60),
        _segment('244000001', (0.0, 0.050), (0.0, 0.035), '2026-11-20 12:06:00', 60),
        _segment('244000001', (0.0, 0.035), (0.0, 0.050), '2026-11-20 12:07:00', 60),
        _segment('244000001', (0.0, 0.050), (0.0, 0.065), '2026-11-20 12:08:00', 60),
    ]
    out = _run(_passage_segments() + flicker, [_chamber('Westkolk', 0.040, 0.060)])

    assert len(out) == 1
    row = out.iloc[0]
    assert row['lock_chamber'] == 'Westkolk'
    assert row['n_chamber_candidates'] == 1, "one visit, not a burst of them"
    occupancy_s = (row['chamber_exit_time'] - row['chamber_entry_time']).total_seconds()
    assert occupancy_s == pytest.approx(180.0, abs=15.0)
    assert occupancy_s != pytest.approx(70.0, abs=15.0), "flicker must be merged, not truncated"


def test_two_candidate_chambers_are_resolved_by_longest_occupancy():
    # Westkolk is occupied for ~40s, Oostkolk for ~120s. The longer occupancy
    # is the chamber that served the passage.
    both = [
        _segment('244000001', (0.0, 0.035), (0.0, 0.045), '2026-11-20 12:05:00', 60),
        _segment('244000001', (0.0, 0.045), (0.0, 0.055), '2026-11-20 12:05:40', 60),
        _segment('244000001', (0.0, 0.055), (0.0, 0.065), '2026-11-20 12:06:00', 60),
        _segment('244000001', (0.0, 0.065), (0.0, 0.075), '2026-11-20 12:08:00', 60),
    ]
    out = _run(_passage_segments() + both,
               [_chamber('Westkolk', 0.040, 0.050), _chamber('Oostkolk', 0.060, 0.070)])

    row = out.iloc[0]
    assert row['n_chamber_candidates'] == 2
    assert row['lock_chamber'] == 'Oostkolk', "longest occupancy wins, deterministically"
    assert row['attribution_status'] == 'attributed'


def test_only_the_chambers_of_this_complex_are_considered():
    # EuRIS models Volkerak as two complexes. A chamber belonging to the other
    # one must not attract this complex's passages.
    out = _run(_passage_segments() + _clean_chamber_visit(),
               [_chamber('Oostkolk', 0.040, 0.060, complex_isrs=OTHER_COMPLEX_ISRS)])

    assert out.iloc[0]['attribution_status'] == 'unattributed'
    assert pd.isna(out.iloc[0]['lock_chamber'])


def test_attribution_share_is_reportable_per_complex():
    attributed = _run(_passage_segments('244000001') + _clean_chamber_visit('244000001')
                      + _passage_segments('244000002'),
                      [_chamber('Westkolk', 0.040, 0.060)])

    summary = summarise_chamber_attribution(attributed)

    assert len(summary) == 1
    row = summary.iloc[0]
    assert row['lock_complex'] == COMPLEX
    assert row['n_passages'] == 2
    assert row['n_attributed'] == 1
    assert row['n_unattributed'] == 1
    assert row['attributed_share'] == pytest.approx(0.5)


def test_empty_passages_return_a_typed_empty_result():
    reference = build_lock_reference(COMPLEX, _passage_lines(),
                                    _chambers([_chamber('Westkolk', 0.040, 0.060)]))
    empty_segments = gpd.GeoDataFrame(
        {c: [] for c in list(SEGMENT_VESSEL_DEFAULTS) + ['MMSI', 'trip_id', 'sog',
                                                         'segment_start_time', 'segment_duration_s']},
        geometry=[], crs="EPSG:4326",
    )
    empty_passages = compute_complex_passages(empty_segments, reference)

    out = attribute_passages_to_chambers(empty_passages, empty_segments, reference)
    populated = _run(_passage_segments() + _clean_chamber_visit(),
                     [_chamber('Westkolk', 0.040, 0.060)])

    assert len(out) == 0
    assert list(out.columns) == list(populated.columns)
    assert out.dtypes.to_dict() == populated.dtypes.to_dict()
