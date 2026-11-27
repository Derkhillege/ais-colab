import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString
from ais_shader.lock_offsets import (
    PUBLISHED_LOCK_QUEUE_OFFSET_M, rederive_passage_lines, run_offset_sensitivity,
)

COMPLEX = 'Volkeraksluizen'
COMPLEX_ISRS = 'NLVOL001'
DEFAULTS = {'VesselType': '70', 'VesselGroup': 'Cargo', 'Length': 100.0,
            'Width': 20.0, 'Draft': 5.0, 'speed_mps': 5.0}


def _lines():
    return gpd.GeoDataFrame(
        {'PassageId': ['S', 'N'], 'Type': [3, 3], 'ISRS': [COMPLEX_ISRS] * 2,
         'ObjectName': [COMPLEX] * 2, 'Offset': [500.0] * 2,
         'TravelDirection': ['Upstream', 'Downstream']},
        geometry=[LineString([(-0.05, 0.0), (0.05, 0.0)]),
                  LineString([(-0.05, 0.10), (0.05, 0.10)])],
        crs="EPSG:4326")


def _seg(mmsi, a, b, t, dur):
    row = dict(DEFAULTS)
    row.update({'MMSI': mmsi, 'trip_id': f'{mmsi}_1', 'sog': 10.0,
                'segment_start_time': pd.Timestamp(t), 'segment_duration_s': float(dur),
                'geometry': LineString([a, b])})
    return row


def _segments():
    return gpd.GeoDataFrame([
        _seg('1', (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400),
        _seg('1', (0.0, 0.09), (0.0, 0.13), '2026-11-20 12:10:00', 400),
    ], crs="EPSG:4326")


def _norms(norm_s):
    return pd.DataFrame([{'lock_complex': COMPLEX, 'quantity': 'passing_duration_s',
                          'norm_s': norm_s}])


def _bearing(geometry):
    (x0, y0), (x1, y1) = list(geometry.coords)[0], list(geometry.coords)[-1]
    return np.degrees(np.arctan2(y1 - y0, x1 - x0))


def test_the_published_offset_is_among_the_offsets_and_leaves_lines_untouched():
    assert PUBLISHED_LOCK_QUEUE_OFFSET_M == 500.0

    out = rederive_passage_lines(_lines(), [500.0])

    assert len(out) == 2
    for original, rederived in zip(_lines().geometry, out.geometry):
        assert rederived.distance(original) == pytest.approx(0.0, abs=1e-9)


def test_lines_move_away_from_the_complex_as_the_offset_grows():
    out = rederive_passage_lines(_lines(), [900.0])

    south = out[out['PassageId'] == 'S'].geometry.iloc[0]
    north = out[out['PassageId'] == 'N'].geometry.iloc[0]
    # The pair starts 0.10 degrees apart and must end further apart, with the
    # southern line going south and the northern line north.
    assert south.coords[0][1] < 0.0
    assert north.coords[0][1] > 0.10


def test_rederived_lines_keep_their_bearing_and_travel_direction():
    out = rederive_passage_lines(_lines(), [1200.0])

    for passage_id in ['S', 'N']:
        before = _lines()[_lines()['PassageId'] == passage_id].iloc[0]
        after = out[out['PassageId'] == passage_id].iloc[0]
        assert _bearing(after['geometry']) == pytest.approx(_bearing(before['geometry']), abs=0.5), \
            "a line stays perpendicular to the fairway it crosses"
        assert after['TravelDirection'] == before['TravelDirection']


def test_each_offset_is_labelled_so_results_stay_distinguishable():
    out = rederive_passage_lines(_lines(), [300.0, 500.0, 700.0])

    assert len(out) == 6, "one pair per offset"
    assert sorted(set(out['Offset'])) == [300.0, 500.0, 700.0]


def test_the_sensitivity_run_reports_one_row_per_offset():
    out = run_offset_sensitivity(
        _segments(), _lines(), _norms(700.0), COMPLEX, offsets_m=[500.0, 1500.0, 2500.0]
    )

    assert len(out) == 3, "a curve across offsets, not just a flag"
    assert sorted(out['offset_m']) == [500.0, 1500.0, 2500.0]
    # Moving the lines outward can only lengthen the measured passage.
    ordered = out.sort_values('offset_m')
    assert ordered['value_s'].is_monotonic_increasing


def test_a_verdict_that_flips_across_offsets_raises_internal_ambiguity():
    # At the published 500m the passage measures ~500s, under a 700s norm. At
    # 2500m the same passage measures ~860s, over it. The verdict is therefore
    # an artefact of one design choice, which is exactly ADR-0002's internal
    # ambiguity -- a sensitivity to the designers' single 500m choice, not
    # evidence that locks are configured inconsistently.
    out = run_offset_sensitivity(
        _segments(), _lines(), _norms(700.0), COMPLEX, offsets_m=[500.0, 2500.0]
    )

    assert set(out['verdict_value']) == {False, True}, "the verdict flips"
    assert bool(out['internal_ambiguity'].iloc[0]) is True
    assert out['external_ambiguity'].notna().all()
    assert bool(out['external_ambiguity'].iloc[0]) is False, "only one method was measured"


def _two_complex_lines():
    # Any realistic export holds many complexes; EuRIS models Volkerak as two.
    return gpd.GeoDataFrame(
        {'PassageId': ['A-S', 'A-N', 'B-S', 'B-N'], 'Type': [3] * 4,
         'ISRS': ['A', 'A', 'B', 'B'], 'ObjectName': ['CxA', 'CxA', 'CxB', 'CxB'],
         'Offset': [500.0] * 4, 'TravelDirection': ['Upstream', 'Downstream'] * 2},
        geometry=[LineString([(-0.05, 0.0), (0.05, 0.0)]),
                  LineString([(-0.05, 0.10), (0.05, 0.10)]),
                  LineString([(-0.05, 0.50), (0.05, 0.50)]),
                  LineString([(-0.05, 0.60), (0.05, 0.60)])],
        crs="EPSG:4326")


def test_each_pair_opens_about_its_own_midpoint_not_the_layers_centroid():
    # Measuring from a centroid shared across complexes slides every pair
    # sideways instead of opening it: the separation stays put while both lines
    # drift towards or away from the other complexes.
    lines = _two_complex_lines()

    out = rederive_passage_lines(lines, [1500.0])

    for complex_name in ['CxA', 'CxB']:
        before = lines[lines['ObjectName'] == complex_name]
        after = out[out['ObjectName'] == complex_name]
        sep_before = abs(before.geometry.iloc[1].coords[0][1] - before.geometry.iloc[0].coords[0][1])
        sep_after = abs(after.geometry.iloc[1].coords[0][1] - after.geometry.iloc[0].coords[0][1])
        assert sep_after > sep_before, f"{complex_name}'s pair must open outward, not translate"
        # Each line moves out by the offset delta, so the pair gains twice it.
        midpoint_before = (before.geometry.iloc[0].coords[0][1]
                           + before.geometry.iloc[1].coords[0][1]) / 2
        midpoint_after = (after.geometry.iloc[0].coords[0][1]
                          + after.geometry.iloc[1].coords[0][1]) / 2
        assert midpoint_after == pytest.approx(midpoint_before, abs=1e-6), \
            f"{complex_name}'s midpoint must not move"
