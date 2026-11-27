import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Polygon
from ais_shader.locks import evaluate_lock_verdicts
from ais_shader.lock_reference import build_lock_reference
from ais_shader.lock_passages import compute_complex_passages
from ais_shader.lock_chamber_attribution import attribute_passages_to_chambers
from ais_shader.lock_durations import (
    add_lay_by_duration, add_locking_duration, add_waiting_duration,
)
from ais_shader.lock_evaluation import (
    MODEL_DERIVED_BASIS, compare_ais_with_published, compute_lock_kpis,
    evaluate_ais_verdicts,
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


def _chambers(names_with_bands):
    return gpd.GeoDataFrame(
        [{'ISRS': f'ch-{n}', 'ObjectName': n, 'slslocode': COMPLEX_ISRS,
          'geometry': Polygon([(-0.01, lo), (0.01, lo), (0.01, hi), (-0.01, hi)])}
         for n, lo, hi in names_with_bands],
        geometry='geometry', crs="EPSG:4326")


def _seg(mmsi, a, b, t, dur):
    row = dict(DEFAULTS)
    row.update({'MMSI': mmsi, 'trip_id': f'{mmsi}_1', 'sog': 10.0,
                'segment_start_time': pd.Timestamp(t), 'segment_duration_s': float(dur),
                'geometry': LineString([a, b])})
    return row


def _pipeline(extra_segments=(), chambers=(('Westkolk', 0.040, 0.060),)):
    rows = [
        _seg('1', (0.0, -0.02), (0.0, 0.02), '2026-11-20 12:00:00', 400),
        _seg('1', (0.0, 0.035), (0.0, 0.045), '2026-11-20 12:05:00', 60),
        _seg('1', (0.0, 0.055), (0.0, 0.065), '2026-11-20 12:06:00', 60),
        _seg('1', (0.0, 0.09), (0.0, 0.13), '2026-11-20 12:10:00', 400),
    ] + list(extra_segments)
    segments = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    reference = build_lock_reference(COMPLEX, _lines(), _chambers(chambers))
    # The real seam, with lockages genuinely inferred rather than fabricated.
    return compute_lock_kpis(segments, reference)


def _norms(norm_s, keys=(COMPLEX,), quantity='passing_duration_s'):
    return pd.DataFrame([{'lock_complex': k, 'quantity': quantity, 'norm_s': norm_s}
                         for k in keys])


def test_the_pipeline_output_feeds_the_verdict_seam_unreshaped():
    # Criterion: the AIS duration table is accepted by the ticket-02 seam with
    # no reshaping. Calling it directly is the proof.
    decomposed = _pipeline()

    out = evaluate_lock_verdicts(decomposed, _norms(300.0))

    assert len(out) == 1
    assert out.iloc[0]['lock_complex'] == COMPLEX
    assert bool(out.iloc[0]['verdict_value']) is True, "~500s passing duration exceeds a 300s norm"


def test_a_verdict_with_its_margin_is_produced_per_lock_complex():
    out = evaluate_ais_verdicts(_pipeline(), _norms(300.0))

    row = out.iloc[0]
    assert row['level'] == 'complex'
    assert row['lock_complex'] == COMPLEX
    assert row['percentile'] == 0.9, "the RVW 4.2.5 reliability measure, not the mean"
    assert row['margin_s_max'] == pytest.approx(200.0, abs=2.0), "~500s against a 300s norm"


def test_a_verdict_is_also_produced_per_lock_chamber():
    extra = [
        _seg('2', (0.0, -0.02), (0.0, 0.02), '2026-11-20 13:00:00', 400),
        _seg('2', (0.0, 0.075), (0.0, 0.085), '2026-11-20 13:05:00', 60),
        _seg('2', (0.0, 0.095), (0.0, 0.105), '2026-11-20 13:06:00', 60),
        _seg('2', (0.0, 0.09), (0.0, 0.13), '2026-11-20 13:10:00', 400),
    ]
    decomposed = _pipeline(extra, chambers=(('Westkolk', 0.040, 0.060), ('Oostkolk', 0.080, 0.090)))

    out = evaluate_ais_verdicts(decomposed, _norms(300.0), by_chamber=True)

    assert set(out['level']) == {'chamber'}
    assert 'Westkolk' in set(out['lock_chamber'])
    assert set(out['lock_complex']) == {COMPLEX}, "the complex is still named on every row"


def test_results_are_stated_as_model_derived():
    # ADR-0001: the reference frame is inherited from SIVAK, a simulation
    # program, so it is a model and not ground truth.
    out = evaluate_ais_verdicts(_pipeline(), _norms(300.0))

    assert out.iloc[0]['basis'] == MODEL_DERIVED_BASIS
    assert 'model' in MODEL_DERIVED_BASIS.lower()


def test_the_published_figure_is_shown_beside_the_ais_derived_one():
    ais = evaluate_ais_verdicts(_pipeline(), _norms(300.0), by_chamber=True)
    published = pd.DataFrame([{
        'lock_complex': COMPLEX, 'lock_chamber': 'Westkolk', 'method': 'euris',
        'quantity': 'passing_duration_s', 'value_s': 1800.0, 'aggregation': 'mean',
    }])

    out = compare_ais_with_published(ais, published)

    row = out.iloc[0]
    assert row['lock_chamber'] == 'Westkolk'
    assert row['published_value_s'] == pytest.approx(1800.0)
    assert row['ais_value_s'] == pytest.approx(500.0, abs=5.0)
    assert row['divergence_s'] == pytest.approx(row['ais_value_s'] - 1800.0, abs=1.0)


def test_divergence_is_reported_with_the_unproxied_boundary_record():
    # ADR-0002: a divergence attributable to our proxy is not a finding about
    # the method, so the record travels with the divergence.
    ais = evaluate_ais_verdicts(_pipeline(), _norms(300.0), by_chamber=True)
    published = pd.DataFrame([{
        'lock_complex': COMPLEX, 'lock_chamber': 'Westkolk', 'method': 'euris',
        'quantity': 'passing_duration_s', 'value_s': 1800.0, 'aggregation': 'mean',
    }])

    row = compare_ais_with_published(ais, published).iloc[0]

    assert 'gates_closing' in str(row['unproxied_boundaries'])
    assert row['published_aggregation'] == 'mean', "the publisher's own aggregation is inherited"
    assert row['basis'] == MODEL_DERIVED_BASIS


def test_the_seam_infers_lockages_rather_than_taking_a_grouping():
    # The whole chain in one call, with lockage membership inferred from
    # chamber occupancy -- not supplied by the caller.
    out = _pipeline()

    row = out.iloc[0]
    assert row['lockage_id'] is not None and pd.notna(row['lockage_id'])
    assert '#' in str(row['lockage_id']), "an inferred lockage identifier, per chamber"
    assert row['lock_chamber'] == 'Westkolk'
    assert row['passing_duration_s'] == pytest.approx(500.0, abs=5.0)
    for quantity in ['waiting_duration_s', 'locking_duration_s', 'lay_by_duration_s',
                     'total_waiting_duration_s', 'post_lockage_run_s']:
        assert quantity in out.columns


def test_divergence_compares_like_with_like():
    # Subtracting a published mean from our 90th percentile would report the
    # gap between two statistics as a divergence between two methods.
    ais = evaluate_ais_verdicts(_pipeline(), _norms(300.0), by_chamber=True)
    published = pd.DataFrame([{
        'lock_complex': COMPLEX, 'lock_chamber': 'Westkolk', 'method': 'euris',
        'quantity': 'passing_duration_s', 'value_s': 1800.0, 'aggregation': 'mean',
    }])

    row = compare_ais_with_published(ais, published).iloc[0]

    assert row['ais_statistic'] == 'mean', "matched to the publisher's own aggregation"
    assert row['divergence_s'] == pytest.approx(row['ais_value_s'] - 1800.0, abs=1.0)


def test_a_published_figure_with_no_ais_measurement_is_reported_not_dropped():
    ais = evaluate_ais_verdicts(_pipeline(), _norms(300.0), by_chamber=True)
    published = pd.DataFrame([{
        'lock_complex': COMPLEX, 'lock_chamber': 'Oostkolk', 'method': 'euris',
        'quantity': 'passing_duration_s', 'value_s': 1800.0, 'aggregation': 'mean',
    }])

    out = compare_ais_with_published(ais, published)

    assert len(out) == 1, "coverage is a finding, not something to silently skip"
    assert out.iloc[0]['match_status'] == 'no_ais_measurement'
    assert pd.isna(out.iloc[0]['ais_value_s'])
