"""Complete footing footprints, terrain extrema and the existing pit quantity path."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames, validate_aqueduct_frame_generation
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench
from test_aqueduct_frame_generation import asset, alignment, columns, layout, terrain, weathering_layout


def foundation_layout(bearing_layer="weak"):
    config = weathering_layout(bearing_layer)
    config["foundation"] = {"enabled": True, "length_m": 2., "width_m": 2.,
                            "material": "concrete", "grade": "C30", "pit_construction": {
                                **{"working_space_"+side: .5 for side in ("left", "right", "front", "back")},
                                **{"excavation_slope_"+side: 0. for side in ("left", "right", "front", "back")},
                                "bedding_thickness": 0., "bedding_extension": 0.}}
    return config


def foundations(current):
    return [member for member in current["section"]["discrete_components"]
            if member.get("generated_aqueduct_foundation_member")]


def single_foundation_layout():
    config = foundation_layout()
    config["stations"] = [110.]
    config["columns"] = [config["columns"][0]]
    return config


def grid_terrain(xs, ys, elevation, skip_cell=None):
    points = [[x, y, elevation(x, y)] for y in ys for x in xs]
    faces = []
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            if skip_cell and skip_cell(xs[i], ys[j]):
                continue
            a, b = j*len(xs)+i, j*len(xs)+i+1
            c, d = (j+1)*len(xs)+i+1, (j+1)*len(xs)+i
            faces.extend([[a, b, c], [a, c, d]])
    return TINModel(np.asarray(points, dtype=float), np.asarray(faces, dtype=int))


@pytest.mark.parametrize("bearing_layer,base_elevation,top_elevation,pillar_height", [
    ("weak", -1.5, -.7, 10.2), ("strong", 1.5, 2.3, 7.2)])
def test_each_column_gets_one_real_footing_at_full_footprint_lowest_control_level(
        bearing_layer, base_elevation, top_elevation, pillar_height):
    source = asset()
    before = deepcopy(source)
    generated = generate_aqueduct_frames(source, terrain(), layout=foundation_layout(bearing_layer), alignment=alignment())
    assert source == before
    assert len(columns(generated)) == len(foundations(generated)) == 4
    column, footing = columns(generated)[0], foundations(generated)[0]
    basis = column["frame_height_basis"]
    assert column["foundation_component_id"] == footing["component_id"]
    assert footing["column_component_id"] == column["component_id"]
    assert footing["station_start"] == 109. and footing["station_end"] == 111.
    assert footing["width"] == 2. and footing["scope_category"] == "foundation" and footing["excavate"]
    assert footing["bottom_elevation"] == pytest.approx(base_elevation)
    assert footing["top_elevation"] == column["bottom_elevation"] == pytest.approx(top_elevation)
    assert basis["height_m"] == pytest.approx(pillar_height)
    assert basis["foundation_geometry_modeled"] is True
    assert basis["geology_method"] == "surface_vertical_offset_footprint_extrema"
    assert basis["foundation_volume_m3"] == pytest.approx(3.2)
    footprint = basis["foundation_footprint"]
    assert footprint["terrain_min_elevation"] == pytest.approx(3.1)
    assert footprint["terrain_max_elevation"] == pytest.approx(3.7)
    assert footprint["coverage_area_m2"] == footprint["footprint_area_m2"] == pytest.approx(4.)
    assert len(footprint["corners_xy"]) == 4
    assert basis["foundation_bottom_elevation"] <= basis["bearing_layer_top_min_elevation"]-.6+1e-10
    assert basis["foundation_bottom_elevation"] > basis["bearing_layer_bottom_max_elevation"]
    snapshot = generated["section"]["aqueduct_frame_layout"]["generated_snapshot"]
    assert len(snapshot["foundations"]) == 4
    assert snapshot["foundations"][0]["component_id"] == footing["component_id"]
    assert snapshot["contract"] == "aqueduct_frames_weathering_foundations_tin_1.0"


def test_a_valley_inside_footprint_not_at_column_or_corners_controls_the_base():
    ground = grid_terrain([8., 9.5, 10., 12.], [0., 2., 4.],
                          lambda x, y: 1. if (x, y) == (9.5, 2.) else 5.)
    config = single_foundation_layout()
    config["weathering_foundation"]["weak_bottom_depth_m"] = None
    generated = generate_aqueduct_frames(asset(), ground, layout=config, alignment=alignment())
    basis = columns(generated)[0]["frame_height_basis"]
    assert basis["terrain_elevation"] == 5.
    assert basis["foundation_footprint"]["terrain_min_point_xyz"] == [9.5, 2., 1.]
    assert basis["foundation_bottom_elevation"] == pytest.approx(-3.6)
    assert basis["foundation_footprint"]["intersected_triangle_count"] > 2


def test_triangle_edge_intersection_between_footprint_corners_is_included():
    points = [[8., 0., 10.], [12., 0., 10.], [12., 4., 10.], [8., 4., 10.], [8., 2., 0.], [10., 2., 5.]]
    ground = TINModel(np.asarray(points), np.asarray([[5, i, j] for i, j in ((0, 1), (1, 2), (2, 3), (3, 4), (4, 0))]))
    config = single_foundation_layout()
    config["weathering_foundation"]["weak_bottom_depth_m"] = None
    generated = generate_aqueduct_frames(asset(), ground, layout=config, alignment=alignment())
    footprint = columns(generated)[0]["frame_height_basis"]["foundation_footprint"]
    assert footprint["terrain_min_elevation"] == pytest.approx(2.5)
    assert footprint["terrain_min_point_xyz"] == pytest.approx([9., 2., 2.5])
    assert [9., 2.] not in footprint["corners_xy"]


def test_footprint_hole_is_rejected_even_when_centre_and_all_corners_have_ground():
    ground = grid_terrain([8., 9., 10., 11., 12.], [0., 1., 2., 3., 4.], lambda x, y: 5.,
                          skip_cell=lambda x, y: (x, y) == (9., 1.))
    from 土石方计算.core.tin_interpolator import TINInterpolator
    interp = TINInterpolator(ground)
    assert interp.query(10., 2.) == 5.
    assert all(interp.query(x, y) == 5. for x, y in ((9., 1.), (11., 1.), (11., 3.), (9., 3.)))
    with pytest.raises(ConstructionInputError, match="完整范围存在地形缺测"):
        generate_aqueduct_frames(asset(), ground, layout=single_foundation_layout(), alignment=alignment())


@pytest.mark.parametrize("embedment", [3.4, 3.5])
def test_full_footprint_layer_bottom_check_blocks_crossing_or_exact_contact(embedment):
    config = foundation_layout()
    config["weathering_foundation"]["embedment_m"] = embedment
    with pytest.raises(ConstructionInputError, match="范围内达到或穿过所选持力层下限"):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())


def test_rotated_footing_uses_true_plan_rectangle_in_large_survey_coordinates():
    origin = np.array([500000., 3300000.])
    angle = math.pi/4
    end = origin+40*np.array([math.cos(angle), math.sin(angle)])
    route = NetworkAlignment([{"kind": "line", "station_start": 100., "station_end": 140., "length": 40.,
                               "start_xy": origin.tolist(), "end_xy": end.tolist(), "tangent_angle": angle}], [], start_station=100.)
    points = np.array([[-10., -10., 0.], [50., -10., 0.], [50., 50., 0.], [-10., 50., 0.]])
    points[:, 2] = 2.+.1*points[:, 0]+.2*points[:, 1]
    points[:, :2] += origin
    ground = TINModel(points, np.array([[0, 1, 2], [0, 2, 3]]))
    config = single_foundation_layout()
    generated = generate_aqueduct_frames(asset(), ground, layout=config, alignment=route)
    basis = columns(generated)[0]["frame_height_basis"]
    expected_drop = abs(.1*math.cos(angle)+.2*math.sin(angle))+abs(.1*math.sin(angle)-.2*math.cos(angle))
    assert basis["foundation_footprint"]["terrain_min_elevation"] == pytest.approx(basis["terrain_elevation"]-expected_drop, abs=1e-9)
    corners = np.asarray(basis["foundation_footprint"]["corners_xy"])
    assert np.linalg.norm(corners[1]-corners[0]) == pytest.approx(2.)
    assert np.linalg.norm(corners[2]-corners[1]) == pytest.approx(2.)
    assert abs(corners[1, 1]-corners[0, 1]) > 1.


@pytest.mark.parametrize("change,match", [
    ("short_length", "长宽不能小于"), ("short_width", "长宽不能小于"),
    ("negative_length", "沿线长须大于0"), ("missing_pit", "四侧工作面"),
    ("missing_side", "基础基坑前工作面"), ("negative_slope", "基础基坑右开挖坡比不能为负"),
    ("material", "材料须为混凝土"), ("offset_mode", "按风化层确定基础底"),
    ("outside", "完整扩大基础超出"), ("missing_ground", "完整范围存在地形缺测"),
    ("overlap", "实体重叠")])
def test_incomplete_or_inconsistent_foundation_design_is_rejected(change, match):
    config = foundation_layout()
    if change == "short_length": config["foundation"]["length_m"] = .4
    elif change == "short_width": config["foundation"]["width_m"] = .3
    elif change == "negative_length": config["foundation"]["length_m"] = -1.
    elif change == "missing_pit": config["foundation"].pop("pit_construction")
    elif change == "missing_side": config["foundation"]["pit_construction"].pop("working_space_front")
    elif change == "negative_slope": config["foundation"]["pit_construction"]["excavation_slope_right"] = -.1
    elif change == "material": config["foundation"]["material"] = "steel"
    elif change == "offset_mode": config.update(foundation_mode="offset", foundation_top_offset_m=.2)
    elif change == "outside": config["stations"] = [100.5]
    elif change == "missing_ground": config["columns"][0]["offset"] = -9.5
    elif change == "overlap":
        config["foundation"]["width_m"] = 5.
        config["weathering_foundation"]["foundation_thickness_m"] = 1.2
    with pytest.raises(ConstructionInputError, match=match):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())


def test_repeated_generation_replaces_owned_foundations_preserves_manual_members_and_can_disable():
    source = asset()
    manual = {"component_id": "manual-bearing", "name": "手动保留构件", "material": "concrete", "grade": "C30",
              "station_start": 101., "station_end": 102., "offset": 0., "width": 1., "bottom_elevation": 8., "top_elevation": 8.5}
    source["section"]["discrete_components"] = [deepcopy(manual)]
    generated = generate_aqueduct_frames(source, terrain(), layout=foundation_layout(), alignment=alignment())
    reopened = json.loads(json.dumps(generated, ensure_ascii=False))
    validate_aqueduct_frame_generation(reopened, terrain(), alignment=alignment())
    assert generate_aqueduct_frames(reopened, terrain(), alignment=alignment()) == reopened
    changed = foundation_layout()
    changed["foundation"].update(width_m=2.5, grade="C25")
    updated = generate_aqueduct_frames(reopened, terrain(), layout=changed, alignment=alignment())
    assert len(foundations(updated)) == len(columns(updated)) == 4
    assert {f["component_id"] for f in foundations(updated)} == {f["component_id"] for f in foundations(reopened)}
    assert updated["section"]["discrete_components"][0] == manual
    changed["foundation"]["enabled"] = False
    disabled = generate_aqueduct_frames(updated, terrain(), layout=changed, alignment=alignment())
    assert foundations(disabled) == [] and len(columns(disabled)) == 4
    assert disabled["section"]["discrete_components"][0] == manual
    assert disabled["section"]["aqueduct_frame_layout"]["generated_snapshot"]["contract"] == "aqueduct_frames_weathering_profile_tin_1.0"


@pytest.mark.parametrize("change", ["length_m", "width_m", "grade", "pit", "member", "relationship", "record", "missing_foundation"])
def test_foundation_design_member_and_evidence_edits_require_regeneration(change):
    generated = generate_aqueduct_frames(asset(), terrain(), layout=foundation_layout(), alignment=alignment())
    saved = generated["section"]["aqueduct_frame_layout"]
    if change in {"length_m", "width_m"}: saved["foundation"][change] += .1
    elif change == "grade": saved["foundation"]["grade"] = "C25"
    elif change == "pit": saved["foundation"]["pit_construction"]["working_space_front"] += .1
    elif change == "member": foundations(generated)[0]["construction"]["excavation_slope_left"] = 1.
    elif change == "relationship": foundations(generated)[0]["column_component_id"] = "wrong-column"
    elif change == "record": saved["generated_snapshot"]["foundations"][0]["foundation_volume_m3"] += .1
    elif change == "missing_foundation": generated["section"]["discrete_components"].remove(foundations(generated)[0])
    with pytest.raises(ConstructionInputError, match="重新生成"):
        validate_aqueduct_frame_generation(generated, terrain(), alignment=alignment())


@pytest.mark.parametrize("legacy_layout", [layout, weathering_layout])
def test_absent_or_disabled_new_foundation_retains_existing_column_contract(legacy_layout):
    expected = generate_aqueduct_frames(asset(), terrain(), layout=legacy_layout(), alignment=alignment())
    config = legacy_layout()
    config["foundation"] = {"enabled": False, "length_m": "unused"}
    actual = generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    assert actual == expected
    validate_aqueduct_frame_generation(expected, terrain(), alignment=alignment())


def test_generated_foundations_follow_existing_quantity_path_once_with_full_column_volume():
    ground, route = terrain(), alignment()
    generated = generate_aqueduct_frames(asset(), ground, layout=foundation_layout(), alignment=route)
    source = {"networks": [{"network_id": "AUTO_FOUNDATION_TEST", "alignment": route, "assets": [generated]}]}
    _result, payload = calculate_workbench(ground, source, accuracy={"profile_step": 10.})
    column_ids = {member["component_id"] for member in columns(generated)}
    column_rows = [row for row in payload["quantity_items"] if row["component_id"] in column_ids]
    foundation_rows = [row for row in payload["quantity_items"]
                       if row.get("scope_category") == "foundation" and row["component_id"] == "concrete"]
    assert len(column_rows) == len(foundation_rows) == 4
    assert sum(row["quantity"] for row in column_rows) == pytest.approx(7.76)
    assert sum(row["quantity"] for row in foundation_rows) == pytest.approx(12.8)
    assert len([pit for pit in payload["inputs"]["workbench"]["pits"] if pit.get("generated_aqueduct_foundation")]) == 4
    assert payload["excavation_volume"] > 0 and payload["backfill_volume"] > 0
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    pits = [row for row in payload["rows"] if row.get("generated_aqueduct_foundation")]
    parent, = [row for row in payload["rows"] if not row.get("generated_aqueduct_foundation")]
    assert parent["excavation_volume"] == pytest.approx(0., abs=1e-8)
    assert payload["excavation_volume"] == pytest.approx(sum(row["excavation_volume"] for row in pits))
    from 土石方计算.services.workbench_identity import result_contract_is_current
    assert result_contract_is_current(payload)
    former = deepcopy(payload)
    former["inputs"].pop("aqueduct_pier_earthwork_policy")
    assert not result_contract_is_current(former)
