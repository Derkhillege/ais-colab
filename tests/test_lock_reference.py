"""
Tests for the lock reference layer.

All fixtures are synthetic EuRIS-shaped frames built by hand. The real EuRIS
export is deliberately not consulted here; the geometry below is a toy fairway
running west-east with passage lines across it, which is all the selection and
join logic needs.

Expected values are taken from docs/euris_passage_lines.md and from the requirements the tests were written against,
never recomputed the way the implementation computes them.
"""

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Polygon

from ais_shader.lock_reference import (
    build_lock_complex_index,
    build_lock_reference,
    select_lock_queue_lines,
    summarise_chamber_area_coverage,
)

# Declared independently of the module on purpose: importing the module's own
# constant would make the schema assertion tautological.
LOCK_COMPLEX_INDEX_COLUMNS = [
    'lock_complex', 'lock_complex_isrs', 'offset_m',
    'n_chamber_areas', 'has_chamber_areas',
]

# From docs/euris_passage_lines.md: the two complexes EuRIS models Volkerak as.
VOLKERAK = ("Volkeraksluizen", "NLWIS001430956600021")
JACHTENSLUIS = ("Jachtensluis Volkeraksluizen", "NLWIS0143A0957300023")


def _passage_line(passage_id, line_type, isrs, object_name, offset, travel_direction, x=0.0):
    """One EuRIS PassageLine feature, as a plain dict of its published properties."""
    return {
        'PassageId': passage_id,
        'Type': line_type,
        'ISRS': isrs,
        'ObjectName': object_name,
        'SectionRef': 'NLWIS00143',
        'FairwayName': 'Volkerak',
        'Offset': offset,
        'Angle': 90.0,
        'Length': 200.0,
        'Active': True,
        'TravelDirection': travel_direction,
        'RelatedISRS': '',
        'RelatedObjectName': '',
        'geometry': LineString([(x, -0.001), (x, 0.001)]),
    }


def _lock_queue_pair(complex_name, complex_isrs, offset=500.0, x=0.0, first_id=1):
    """The one Type-3 pair a lock complex carries: one line per travel direction."""
    return [
        _passage_line(first_id, 3, complex_isrs, complex_name, offset, 'Upstream', x=x - 0.005),
        _passage_line(first_id + 1, 3, complex_isrs, complex_name, offset, 'Downstream', x=x + 0.005),
    ]


def _passage_lines(rows):
    return gpd.GeoDataFrame(rows, geometry='geometry', crs="EPSG:4326")


# The four Volkerak chambers and their complexes, from docs/euris_passage_lines.md.
VOLKERAK_CHAMBERS = [
    ("Westkolk", "NLWIS001430956700021", VOLKERAK[1]),
    ("Middenkolk", "NLWIS001430956800021", VOLKERAK[1]),
    ("Oostkolk", "NLWIS001430956900021", VOLKERAK[1]),
    ("Sluiskolk Jachtensluis", "NLWIS0143A0957400024", JACHTENSLUIS[1]),
]


def _chamber_area(chamber_name, chamber_isrs, complex_isrs, x=0.0):
    """One lock chamber area polygon, keyed to its complex the way EuRIS keys it."""
    return {
        'ISRS': chamber_isrs,
        'ObjectName': chamber_name,
        'slslocode': complex_isrs,
        'geometry': Polygon([(x, 0.0), (x, 0.001), (x + 0.002, 0.001), (x + 0.002, 0.0)]),
    }


def _chamber_areas(rows):
    return gpd.GeoDataFrame(rows, geometry='geometry', crs="EPSG:4326")


def _volkerak_chamber_areas(chambers=VOLKERAK_CHAMBERS):
    return _chamber_areas([
        _chamber_area(name, isrs, complex_isrs, x=0.003 * i)
        for i, (name, isrs, complex_isrs) in enumerate(chambers)
    ])


def test_only_type_3_lock_queue_lines_are_selected():
    name, isrs = VOLKERAK
    rows = _lock_queue_pair(name, isrs)
    rows.append(_passage_line(10, 1, 'NLWIS00143J1', 'junction : A - B', 0.0, 'Upstream', x=0.1))
    rows.append(_passage_line(11, 2, isrs, name, 100.0, 'Upstream', x=0.2))

    out = select_lock_queue_lines(_passage_lines(rows))

    assert sorted(out['PassageId']) == [1, 2]
    assert set(out['Type']) == {3}


def test_one_pair_of_lines_per_lock_complex_one_per_travel_direction():
    name, isrs = VOLKERAK
    rows = _lock_queue_pair(name, isrs)
    rows.append(_passage_line(10, 2, isrs, name, 100.0, 'Upstream', x=0.2))

    ref = build_lock_reference(name, _passage_lines(rows))

    assert ref.lock_complex == name
    assert ref.lock_complex_isrs == isrs
    assert len(ref.passage_lines) == 2
    assert set(ref.passage_lines['TravelDirection']) == {'Upstream', 'Downstream'}
    # docs/euris_passage_lines.md: every Type-3 line sits at 500 m.
    assert ref.offset_m == pytest.approx(500.0)


def test_volkeraksluizen_two_complexes_stay_distinct():
    # EuRIS models Volkerak as two complexes, and one name contains the other,
    # so a complex key that matched loosely would collapse them.
    rows = _lock_queue_pair(*VOLKERAK, x=0.0, first_id=1)
    rows += _lock_queue_pair(*JACHTENSLUIS, x=0.5, first_id=3)
    lines = _passage_lines(rows)

    volkerak = build_lock_reference(VOLKERAK[0], lines)
    jachtensluis = build_lock_reference(JACHTENSLUIS[0], lines)

    assert volkerak.lock_complex_isrs == VOLKERAK[1]
    assert jachtensluis.lock_complex_isrs == JACHTENSLUIS[1]
    assert volkerak.lock_complex_isrs != jachtensluis.lock_complex_isrs
    assert sorted(volkerak.passage_lines['PassageId']) == [1, 2]
    assert sorted(jachtensluis.passage_lines['PassageId']) == [3, 4]


def test_unknown_lock_complex_name_raises_rather_than_returning_nothing():
    lines = _passage_lines(_lock_queue_pair(*VOLKERAK))

    with pytest.raises(KeyError, match="Krammersluizen"):
        build_lock_reference("Krammersluizen", lines)


def test_a_lock_complex_whose_name_merely_contains_the_asked_for_one_is_not_a_match():
    # 'Volkeraksluizen' is a substring of 'Jachtensluis Volkeraksluizen'; asking
    # for the latter when only the former is present must not quietly match.
    lines = _passage_lines(_lock_queue_pair(*VOLKERAK))

    with pytest.raises(KeyError):
        build_lock_reference(JACHTENSLUIS[0], lines)


def test_a_complex_with_more_than_one_pair_of_lock_queue_lines_raises():
    name, isrs = VOLKERAK
    rows = _lock_queue_pair(name, isrs)
    rows.append(_passage_line(3, 3, isrs, name, 500.0, 'Upstream', x=0.02))

    with pytest.raises(ValueError, match="travel direction"):
        build_lock_reference(name, _passage_lines(rows))


def test_a_complex_whose_two_lines_share_a_travel_direction_raises():
    name, isrs = VOLKERAK
    rows = [
        _passage_line(1, 3, isrs, name, 500.0, 'Upstream', x=-0.005),
        _passage_line(2, 3, isrs, name, 500.0, 'Upstream', x=0.005),
    ]

    with pytest.raises(ValueError, match="travel direction"):
        build_lock_reference(name, _passage_lines(rows))


def test_the_offset_is_read_from_the_lines_rather_than_assumed():
    name, isrs = VOLKERAK
    ref = build_lock_reference(name, _passage_lines(_lock_queue_pair(name, isrs, offset=300.0)))

    assert ref.offset_m == pytest.approx(300.0)


def test_a_pair_whose_lines_disagree_on_their_offset_raises():
    name, isrs = VOLKERAK
    rows = [
        _passage_line(1, 3, isrs, name, 500.0, 'Upstream', x=-0.005),
        _passage_line(2, 3, isrs, name, 300.0, 'Downstream', x=0.005),
    ]

    with pytest.raises(ValueError, match="offset"):
        build_lock_reference(name, _passage_lines(rows))


def test_lock_chamber_areas_are_joined_to_the_complex_they_serve():
    rows = _lock_queue_pair(*VOLKERAK, x=0.0, first_id=1)
    rows += _lock_queue_pair(*JACHTENSLUIS, x=0.5, first_id=3)
    lines = _passage_lines(rows)
    areas = _volkerak_chamber_areas()

    volkerak = build_lock_reference(VOLKERAK[0], lines, areas)
    jachtensluis = build_lock_reference(JACHTENSLUIS[0], lines, areas)

    assert sorted(volkerak.chamber_areas['ObjectName']) == ['Middenkolk', 'Oostkolk', 'Westkolk']
    assert volkerak.n_chamber_areas == 3
    assert sorted(jachtensluis.chamber_areas['ObjectName']) == ['Sluiskolk Jachtensluis']
    assert jachtensluis.n_chamber_areas == 1


def test_a_complex_without_published_chamber_areas_is_reported_not_dropped():
    # Chamber areas exist for only 405 of 548 NL chambers, so a complex having
    # none is a legitimate state of the published data.
    lines = _passage_lines(_lock_queue_pair(*VOLKERAK))
    areas = _volkerak_chamber_areas([VOLKERAK_CHAMBERS[3]])  # only the Jachtensluis chamber

    ref = build_lock_reference(VOLKERAK[0], lines, areas)

    assert ref.lock_complex == VOLKERAK[0], "the complex is still returned"
    assert ref.n_chamber_areas == 0
    assert ref.has_chamber_areas is False
    assert len(ref.chamber_areas) == 0
    assert list(ref.chamber_areas.columns) == list(areas.columns), "same schema when empty"


def test_without_a_chamber_area_layer_the_complex_still_comes_back_reporting_none():
    ref = build_lock_reference(VOLKERAK[0], _passage_lines(_lock_queue_pair(*VOLKERAK)))

    assert len(ref.passage_lines) == 2
    assert ref.n_chamber_areas == 0
    assert ref.has_chamber_areas is False


def _three_complexes():
    """Both Volkerak complexes plus one whose chambers publish no area polygon."""
    rows = _lock_queue_pair(*VOLKERAK, x=0.0, first_id=1)
    rows += _lock_queue_pair(*JACHTENSLUIS, x=0.5, first_id=3)
    rows += _lock_queue_pair("Krammersluizen", "NLWIS00143K0000001", x=1.0, first_id=5)
    return _passage_lines(rows)


def test_the_index_reports_one_row_per_lock_complex_with_its_chamber_area_count():
    index = build_lock_complex_index(_three_complexes(), _volkerak_chamber_areas())

    assert list(index.columns) == LOCK_COMPLEX_INDEX_COLUMNS
    assert list(index['lock_complex']) == [
        'Jachtensluis Volkeraksluizen', 'Krammersluizen', 'Volkeraksluizen',
    ]
    by_complex = index.set_index('lock_complex')
    assert by_complex.loc['Volkeraksluizen', 'n_chamber_areas'] == 3
    assert by_complex.loc['Jachtensluis Volkeraksluizen', 'n_chamber_areas'] == 1
    assert by_complex.loc['Krammersluizen', 'n_chamber_areas'] == 0
    assert bool(by_complex.loc['Krammersluizen', 'has_chamber_areas']) is False
    assert by_complex.loc['Krammersluizen', 'offset_m'] == pytest.approx(500.0)


def test_chamber_area_coverage_is_reportable_as_counts():
    index = build_lock_complex_index(_three_complexes(), _volkerak_chamber_areas())

    coverage = summarise_chamber_area_coverage(index)

    assert coverage.n_lock_complexes == 3
    assert coverage.n_complexes_with_chamber_areas == 2
    assert coverage.n_complexes_without_chamber_areas == 1
    assert coverage.n_chamber_areas == 4
    assert coverage.complexes_without_chamber_areas == ['Krammersluizen']


def test_an_export_with_no_lock_queue_lines_yields_an_empty_index_of_the_same_schema():
    only_other_types = _passage_lines([
        _passage_line(10, 1, 'NLWIS00143J1', 'junction : A - B', 0.0, 'Upstream', x=0.1),
        _passage_line(11, 2, VOLKERAK[1], VOLKERAK[0], 100.0, 'Upstream', x=0.2),
    ])

    index = build_lock_complex_index(only_other_types)

    assert len(index) == 0
    assert list(index.columns) == LOCK_COMPLEX_INDEX_COLUMNS
    populated = build_lock_complex_index(_three_complexes(), _volkerak_chamber_areas())
    assert index.dtypes.to_dict() == populated.dtypes.to_dict()

    coverage = summarise_chamber_area_coverage(index)
    assert coverage.n_lock_complexes == 0
    assert coverage.n_chamber_areas == 0
    assert coverage.complexes_without_chamber_areas == []
