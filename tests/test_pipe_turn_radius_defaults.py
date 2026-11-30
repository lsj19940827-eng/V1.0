from copy import deepcopy
import math

import pytest
from hypothesis import given, settings as hypothesis_settings, strategies as st

from 推求水面线.models.data_models import ChannelNode, ProjectSettings
from 推求水面线.models.enums import StructureType, InOutType
from 推求水面线.core.geometry_calc import GeometryCalculator
from 推求水面线.core.hydraulic_calc import HydraulicCalculator
from 推求水面线.shared.turn_radius import (
    apply_default_turn_radii, resolve_turn_radius, DefaultTurnRadiusGeometryError,
)


def node(kind="有压管道", diameter=1., name="管一"):
    value = ChannelNode(structure_type=StructureType.from_string(kind), name=name,
                        flow_section="1", section_params={})
    if diameter is not None:
        value.section_params["D"] = diameter
    return value


@pytest.mark.parametrize("kind", ["有压管道", "倒虹吸", "顶管", "定向钻", "明渠-圆形"])
def test_blank_circular_pipe_radius_uses_three_diameters(kind):
    value = node(kind, .7)
    assert resolve_turn_radius(value) == pytest.approx(2.1)
    assert value.turn_radius_source == "default_3d"
    assert value.turn_radius_default_diameter == .7
    assert value.turn_radius_default_multiplier == 3.
    assert value.turn_radius_is_explicit is False


@pytest.mark.parametrize("radius", [1., 15.])
def test_explicit_radius_preserved_through_diameter_and_multiplier_changes(radius):
    value = node(); value.turn_radius = radius; value.turn_radius_is_explicit = True
    value.turn_radius_text = str(radius)
    assert resolve_turn_radius(value, multiplier=9.) == radius
    value.section_params["D"] = 2.
    assert resolve_turn_radius(value, multiplier=2.) == radius


def test_generated_radius_tracks_diameter_and_editable_multiplier():
    value = node(diameter=.7)
    resolve_turn_radius(value)
    value.section_params["D"] = 1.3
    assert resolve_turn_radius(value) == pytest.approx(3.9)
    assert resolve_turn_radius(value, multiplier=4.) == pytest.approx(5.2)
    assert value.turn_radius_default_value == pytest.approx(5.2)


@pytest.mark.parametrize("manual", [1., 8.])
def test_direct_edit_of_generated_radius_becomes_manual_override(manual):
    value = node(); resolve_turn_radius(value)
    value.turn_radius = manual; value.section_params["D"] = 2.
    assert resolve_turn_radius(value) == manual
    assert value.turn_radius_source == "manual"
    assert value.turn_radius_is_explicit is True


@pytest.mark.parametrize("source", ["", "manual", "legacy_saved", "default_3d"])
def test_zero_resets_pipe_radius_to_default_regardless_of_old_explicit_metadata(source):
    value = node(diameter=1.2)
    value.turn_radius = 0.; value.turn_radius_is_explicit = True
    value.turn_radius_text = "0"; value.turn_radius_source = source
    value.turn_radius_default_value = 10.
    assert resolve_turn_radius(value) == pytest.approx(3.6)
    assert value.turn_radius_is_explicit is False
    assert value.turn_radius_text == ""
    assert value.turn_radius_source == "default_3d"
    value.section_params["D"] = 1.5
    assert resolve_turn_radius(value) == 4.5


def test_editing_automatic_radius_to_zero_restores_current_three_d():
    value = node(diameter=1.2)
    resolve_turn_radius(value)
    value.turn_radius = 0.
    assert resolve_turn_radius(value) == pytest.approx(3.6)
    assert value.turn_radius_is_explicit is False


def test_zero_without_diameter_keeps_pending_default_until_diameter_is_entered():
    value = node(diameter=None)
    value.turn_radius = 0.; value.turn_radius_is_explicit = True; value.turn_radius_text = "0"
    assert resolve_turn_radius(value) == 0.
    assert value.turn_radius_is_explicit is False
    assert value.turn_radius_source == "default_3d"
    value.section_params["D"] = .7
    assert resolve_turn_radius(value) == pytest.approx(2.1)


def test_non_pipe_explicit_zero_remains_zero():
    value = node("明渠-矩形", diameter=1.2)
    value.turn_radius_is_explicit = True; value.turn_radius_text = "0"
    assert resolve_turn_radius(value) == 0.
    assert value.turn_radius_is_explicit is True


def test_unmarked_positive_historical_value_is_preserved():
    value = node(); value.turn_radius = 25.
    assert resolve_turn_radius(value) == 25.


def test_non_pipe_or_missing_diameter_does_not_receive_invented_radius():
    for value in [node("明渠-矩形", 2.), node("隧洞-圆形", 2.), node(diameter=None)]:
        assert resolve_turn_radius(value) == 0.
    value = node(diameter=None); value.section_params["R"] = 2.
    assert resolve_turn_radius(value) == 0.  # Hydraulic radius R is not pipe D.


def test_same_group_unique_diameter_supplies_missing_node_and_never_crosses_groups():
    rows = [node(diameter=1.2), node(diameter=None), node(diameter=None, name="管二")]
    apply_default_turn_radii(rows)
    assert rows[0].turn_radius == pytest.approx(3.6)
    assert rows[1].turn_radius == pytest.approx(3.6)
    assert resolve_turn_radius(rows[1]) == pytest.approx(3.6)
    assert rows[2].turn_radius == 0.
    rows[0].section_params["D"] = 1.5
    apply_default_turn_radii(rows)
    assert rows[1].turn_radius == 4.5
    rows[0].section_params.clear()
    apply_default_turn_radii(rows)
    assert rows[0].turn_radius == rows[1].turn_radius == 0.


def test_conflicting_group_diameters_leave_missing_diameter_unresolved():
    rows = [node(diameter=1.), node(diameter=None), node(diameter=2.)]
    apply_default_turn_radii(rows)
    assert [n.turn_radius for n in rows] == [3., 0., 6.]


def test_water_profile_geometry_and_hydraulic_loss_use_same_effective_radius():
    settings = ProjectSettings(pipe_turn_radius_n=4., channel_level="支管")
    nodes = [node() for _ in range(3)]
    for value, (x, y) in zip(nodes, [(100., 100.), (110., 100.), (110., 110.)]):
        value.x, value.y = x, y
    middle = nodes[1]
    GeometryCalculator(settings).calculate_all_geometry(nodes)
    assert middle.turn_radius == 4.
    assert middle.tangent_length == pytest.approx(4.)
    assert middle.arc_length == pytest.approx(math.pi*2.)
    assert HydraulicCalculator(settings)._resolve_turn_radius(middle) == 4.


def test_dictionary_inputs_share_identical_policy_and_read_only_resolution():
    value = {"structure_type": "有压管道", "section_params": {"D": 1.3}, "turn_radius": 0.}
    before = deepcopy(value)
    assert resolve_turn_radius(value, update=False) == pytest.approx(3.9)
    assert value == before
    assert resolve_turn_radius(value) == pytest.approx(3.9)
    assert value["turn_radius_source"] == "default_3d"


def test_default_multiplier_round_trips_project_settings():
    value = ProjectSettings(pipe_turn_radius_n=5.)
    assert ProjectSettings.from_dict(value.to_dict()).pipe_turn_radius_n == 5.
    assert ProjectSettings.from_dict({}).pipe_turn_radius_n == 3.


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -1., "abc"])
def test_invalid_radius_is_not_treated_as_a_blank_default(invalid):
    value = node(); value.turn_radius = invalid
    with pytest.raises(ValueError):
        resolve_turn_radius(value)


def route(points, diameter=1.2):
    rows = [node(diameter=diameter) for _ in points]
    for index, (value, point) in enumerate(zip(rows, points)):
        value.x, value.y = point
        value.profile_row_id = f"row-{index+1}"
    return rows


def test_generated_radius_that_exceeds_neighbour_ip_spacing_stops_before_stationing():
    rows = route([(10., 10.), (12., 10.), (12., 12.)])
    with pytest.raises(DefaultTurnRadiusGeometryError, match="修改转弯半径或IP坐标") as error:
        GeometryCalculator(ProjectSettings()).calculate_all_geometry(rows)
    assert error.value.diagnostic["available_length_m"] == 2.
    assert error.value.diagnostic["occupied_tangent_length_m"] == pytest.approx(3.6)
    assert rows[1].turn_radius == pytest.approx(3.6)  # No automatic radius reduction.
    assert rows[1].station_BC == 0.


def test_editing_conflicting_default_radius_to_a_fitting_value_allows_calculation():
    rows = route([(10., 10.), (12., 10.), (12., 12.)])
    calculator = GeometryCalculator(ProjectSettings())
    with pytest.raises(DefaultTurnRadiusGeometryError):
        calculator.calculate_all_geometry(rows)
    rows[1].turn_radius = 1.
    calculator.calculate_all_geometry(rows)
    calculator.calculate_stations(rows)
    assert rows[1].turn_radius == 1.
    assert rows[1].turn_radius_source == "manual"
    assert rows[1].station_BC >= 0.
    assert rows[1].station_EC <= rows[-1].station_MC


def test_two_adjacent_default_curves_check_their_combined_tangent_occupancy():
    rows = route([(10., 10.), (20., 10.), (20., 15.), (30., 15.)])
    with pytest.raises(DefaultTurnRadiusGeometryError) as error:
        GeometryCalculator(ProjectSettings()).calculate_all_geometry(rows)
    assert error.value.diagnostic["available_length_m"] == 5.
    assert error.value.diagnostic["occupied_tangent_length_m"] == pytest.approx(7.2)
    assert error.value.diagnostic["left_profile_row_id"] == "row-2"
    assert error.value.diagnostic["right_profile_row_id"] == "row-3"


def test_default_curve_occupancy_skips_auxiliary_nodes_and_respects_official_inlets():
    rows = route([(10., 10.), (12., 10.), (12., 12.)])
    auxiliary = ChannelNode(is_transition=True, x=0., y=0.)
    automatic = ChannelNode(is_auto_inserted_channel=True, x=11., y=10.)
    expanded = [rows[0], auxiliary, automatic, rows[1], rows[2]]
    with pytest.raises(DefaultTurnRadiusGeometryError):
        GeometryCalculator(ProjectSettings()).calculate_all_geometry(expanded)
    rows[1].in_out = InOutType.INLET
    GeometryCalculator(ProjectSettings()).calculate_all_geometry(expanded)
    assert rows[1].tangent_length == 0.


def test_historical_explicit_radius_conflicts_keep_existing_review_behaviour():
    rows = route([(10., 10.), (12., 10.), (12., 12.)])
    for value in rows:
        value.turn_radius = 3.6
        value.turn_radius_is_explicit = True
    GeometryCalculator(ProjectSettings()).calculate_all_geometry(rows)
    assert rows[1].turn_radius == 3.6


@given(diameter=st.floats(min_value=.05, max_value=20., allow_nan=False),
       factor=st.floats(min_value=.1, max_value=50., allow_nan=False))
@hypothesis_settings(max_examples=40, deadline=None)
def test_default_and_manual_radius_invariants(diameter, factor):
    value = node(diameter=diameter)
    assert resolve_turn_radius(value, multiplier=factor) == pytest.approx(diameter*factor)
    assert resolve_turn_radius(value, multiplier=factor) == pytest.approx(diameter*factor)
    value.turn_radius_is_explicit = True; value.turn_radius = 0.
    assert resolve_turn_radius(value, multiplier=factor) == pytest.approx(diameter*factor)
    value.turn_radius_is_explicit = True; value.turn_radius = 1.
    assert resolve_turn_radius(value, multiplier=factor) == 1.
