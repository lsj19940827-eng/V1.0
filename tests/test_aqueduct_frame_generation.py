"""Real column locations, signed height corrections and stale-source protection."""
from copy import deepcopy
import json

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames, validate_aqueduct_frame_generation
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench


def terrain():
    points = np.array([[-5., -10., 0.], [45., -10., 0.], [45., 10., 0.], [-5., 10., 0.]])
    points[:, 2] = 2.+.1*points[:, 0]+.2*points[:, 1]
    return TINModel(points, np.array([[0, 1, 2], [0, 2, 3]]))


def alignment():
    return NetworkAlignment([{"kind": "line", "station_start": 100., "station_end": 140., "length": 40.,
        "start_xy": [0., 0.], "end_xy": [40., 0.], "tangent_angle": 0.}], [], start_station=100.)


def asset():
    return {"asset_id": "aqueduct-one", "name": "TEST渡槽", "kind": "aqueduct", "section_type": "aqueduct_rectangular",
        "station_start": 100., "station_end": 140., "profile_points": [{"station": 100., "elevation": 10.}, {"station": 140., "elevation": 10.4}],
        "section": {"inner_width": 2., "inner_height": 2., "base_thickness": .3, "wall_thickness_left": .3, "wall_thickness_right": .3},
        "construction": {"working_space_left": 0., "working_space_right": 0., "bedding_thickness": 0., "bedding_extension": 0.,
            "target_mode": "restore_terrain", "excavation_slope_left": 0., "excavation_slope_right": 0.}}


def layout():
    return {"mode": "explicit", "stations": [110., 130.], "invert_to_column_top_m": .6, "foundation_top_offset_m": .2,
        "columns": [{"column_id": "left", "name": "左柱", "offset": -2., "width": .4, "length": .5, "material": "concrete", "grade": "C30"},
                    {"column_id": "right", "name": "右柱", "offset": 2., "width": .4, "length": .5, "material": "concrete", "grade": "C30"}]}


def columns(current):
    return [member for member in current["section"]["discrete_components"] if member.get("generated_aqueduct_frame")]


def weathering_layout(bearing_layer="strong"):
    result = layout()
    result.pop("foundation_top_offset_m")
    result.update(foundation_mode="weathering", weathering_foundation={
        "bearing_layer": bearing_layer, "strong_top_depth_m": 1., "strong_bottom_depth_m": 4.,
        "weak_bottom_depth_m": 8., "embedment_m": .6, "foundation_thickness_m": .8})
    return result


def test_each_offset_queries_its_actual_ground_and_signed_corrections():
    current = asset()
    current["quantity_scope_notes"] = ["尚未输入渡槽拉杆、支承、墩台或基础离散构件；当前仅有槽身量，不能作为完整渡槽工程量", "专项设计说明"]
    original = deepcopy(current)
    generated = generate_aqueduct_frames(current, terrain(), layout=layout(), alignment=alignment().to_dict())
    assert generated["quantity_scope_notes"] == ["专项设计说明"]
    assert current == original
    first_left, first_right = columns(generated)[:2]
    assert first_left["frame_height_basis"]["xy"] == [10., 2.]
    assert first_right["frame_height_basis"]["xy"] == [10., -2.]
    assert first_left["top_elevation"] == pytest.approx(9.5)
    assert first_left["bottom_elevation"] == pytest.approx(3.6)
    assert first_left["frame_height_basis"]["height_m"] == pytest.approx(5.9)
    assert first_right["frame_height_basis"]["height_m"] == pytest.approx(6.7)
    assert first_left["station_end"]-first_left["station_start"] == .5
    config = layout()
    config["foundation_top_offset_m"] = -.5
    buried_top = generate_aqueduct_frames(current, terrain(), layout=config, alignment=alignment())
    assert columns(buried_top)[0]["bottom_elevation"] == pytest.approx(2.9)


def test_json_roundtrip_and_regeneration_keep_ids_and_manual_components():
    current = asset()
    manual = {"component_id": "manual-bearing", "name": "手输支座", "material": "concrete", "grade": "C30",
        "station_start": 101., "station_end": 102., "offset": 0., "width": 1., "bottom_elevation": 8., "top_elevation": 8.5}
    current["section"]["discrete_components"] = [deepcopy(manual)]
    generated = generate_aqueduct_frames(current, terrain(), layout=layout(), alignment=alignment())
    loaded = json.loads(json.dumps(generated, ensure_ascii=False))
    validate_aqueduct_frame_generation(loaded, terrain(), alignment=alignment().to_dict())
    again = generate_aqueduct_frames(loaded, terrain(), alignment=alignment())
    assert again == loaded
    assert again["section"]["discrete_components"][0] == manual
    assert len(columns(again)) == 4
    source = again["section"]["aqueduct_frame_layout"]["generated_snapshot"]
    assert source["profile_snapshot"]["reference"] == "inner_invert"
    assert source["source_basis"]["terrain"]["actual_mesh_sha256"]
    changed_layout = layout()
    changed_layout["stations"] = [110.]
    reduced = generate_aqueduct_frames(again, terrain(), layout=changed_layout, alignment=alignment())
    assert len(columns(reduced)) == 2
    assert {m["component_id"] for m in columns(reduced)} == {m["component_id"] for m in columns(again)[:2]}
    assert reduced["section"]["discrete_components"][0] == manual


def test_identical_mesh_can_be_saved_and_reopened_without_stale_column_heights(tmp_path):
    from 土石方计算.io.independent_terrain import save_terrain, load_terrain
    ground = terrain()
    generated = generate_aqueduct_frames(asset(), ground, layout=layout(), alignment=alignment())
    target = tmp_path / "portable-terrain.npz"
    save_terrain(ground, target)
    reopened = load_terrain(target)
    validate_aqueduct_frame_generation(generated, reopened, alignment=alignment().to_dict())
    regenerated = generate_aqueduct_frames(generated, reopened, alignment=alignment())
    assert columns(regenerated) == columns(generated)
    assert regenerated["section"]["aqueduct_frame_layout"]["generated_snapshot"]["source_basis"] == generated["section"]["aqueduct_frame_layout"]["generated_snapshot"]["source_basis"]


def test_intervals_do_not_invent_a_short_terminal_span():
    config = layout()
    config.update(mode="interval", station_start=105., station_end=136., spacing=12.)
    current = generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    assert sorted({c["frame_station"] for c in columns(current)}) == [105., 117., 129.]


@pytest.mark.parametrize("change", ["terrain", "profile", "alignment", "layout", "member", "record", "missing_member"])
def test_source_or_generated_column_edits_require_regeneration(change):
    ground = terrain()
    route = alignment().to_dict()
    current = generate_aqueduct_frames(asset(), ground, layout=layout(), alignment=route)
    if change == "terrain":
        ground.points[0, 2] += .1
    elif change == "profile":
        current["profile_points"][1]["elevation"] += .1
    elif change == "alignment":
        route["elements"][0]["start_xy"][1] += .1
        route["elements"][0]["end_xy"][1] += .1
    elif change == "layout":
        current["section"]["aqueduct_frame_layout"]["columns"][0]["width"] += .1
    elif change == "member":
        current["section"]["discrete_components"][0]["top_elevation"] -= .1
    elif change == "record":
        current["section"]["aqueduct_frame_layout"]["generated_snapshot"]["columns"][0]["terrain_elevation"] += .1
    elif change == "missing_member":
        current["section"]["discrete_components"].pop()
    with pytest.raises(ConstructionInputError, match="重新生成"):
        validate_aqueduct_frame_generation(current, ground, alignment=route)


@pytest.mark.parametrize("change,match", [
    ("no_terrain", "地形"), ("no_profile", "纵断面"), ("outside", r"K0\+150\.000"),
    ("column_extent", "超出渡槽区段"), ("missing_ground", "地形缺测"),
    ("negative_height", "柱高"), ("missing_size", "横宽"), ("duplicate_station", "重复"),
    ("overlap", "重叠"), ("profile_reference", "基准"), ("interval_range", "布置起止")])
def test_missing_or_inconsistent_design_is_located_and_blocked(change, match):
    current, config, ground = asset(), layout(), terrain()
    if change == "no_terrain": ground = None
    elif change == "no_profile": current.pop("profile_points")
    elif change == "outside": config["stations"] = [150.]
    elif change == "column_extent": config["stations"] = [100.]
    elif change == "missing_ground": config["columns"][0]["offset"] = 30.
    elif change == "negative_height": config["foundation_top_offset_m"] = 20.
    elif change == "missing_size": config["columns"][0]["width"] = None
    elif change == "duplicate_station": config["stations"] = [110., 110.]
    elif change == "overlap": config["columns"][0]["offset"] = config["columns"][1]["offset"]
    elif change == "profile_reference": current["design_profile"] = {"reference": "pipe_axis", "elements": [{"kind": "line", "station_start": 100., "station_end": 140., "z_start": 10., "slope": .01}]}
    elif change == "interval_range": config.update(mode="interval", station_start=110., station_end=150., spacing=12.)
    with pytest.raises(ConstructionInputError, match=match):
        generate_aqueduct_frames(current, ground, layout=config, alignment=alignment())


def test_generated_columns_flow_into_existing_section_quantities():
    ground, route = terrain(), alignment()
    current = generate_aqueduct_frames(asset(), ground, layout=layout(), alignment=route)
    source = {"networks": [{"network_id": "TEST", "alignment": route, "assets": [current]}]}
    _result, payload = calculate_workbench(ground, source, accuracy={"profile_step": 10.})
    actual = {row["component_id"]: row["quantity"] for row in payload["quantity_items"]}
    for column in columns(current):
        volume = column["width"]*(column["station_end"]-column["station_start"])*(column["top_elevation"]-column["bottom_elevation"])
        assert actual[column["component_id"]] == pytest.approx(volume)
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"


def test_ordinary_asset_validation_is_noop_and_orphan_columns_are_blocked():
    validate_aqueduct_frame_generation(asset(), None)
    current = generate_aqueduct_frames(asset(), terrain(), layout=layout(), alignment=alignment())
    current["section"].pop("aqueduct_frame_layout")
    with pytest.raises(ConstructionInputError, match="生成依据"):
        validate_aqueduct_frame_generation(current, terrain(), alignment=alignment())


@pytest.mark.parametrize("bearing_layer,expected_height,expected_foundation_bottom,expected_foundation_top", [
    ("strong", 6.9, 1.8, 2.6), ("weak", 9.9, -1.2, -.4)])
def test_weathering_foundation_bottom_then_thickness_determine_each_column_height(
        bearing_layer, expected_height, expected_foundation_bottom, expected_foundation_top):
    original, config = asset(), weathering_layout(bearing_layer)
    before = deepcopy(original)
    generated = generate_aqueduct_frames(original, terrain(), layout=config, alignment=alignment())
    assert original == before
    first, second = columns(generated)[:2]
    evidence = first["frame_height_basis"]
    assert evidence["terrain_elevation"] == pytest.approx(3.4)
    assert evidence["strong_top_elevation"] == pytest.approx(2.4)
    assert evidence["strong_bottom_elevation"] == pytest.approx(-.6)
    assert evidence["weak_top_elevation"] == pytest.approx(-.6)
    assert evidence["weak_bottom_elevation"] == pytest.approx(-4.6)
    assert evidence["foundation_bottom_elevation"] == pytest.approx(expected_foundation_bottom)
    assert evidence["foundation_top_elevation"] == pytest.approx(expected_foundation_top)
    assert first["bottom_elevation"] == pytest.approx(expected_foundation_top)
    assert first["top_elevation"] == pytest.approx(9.5)
    assert evidence["height_m"] == pytest.approx(expected_height)
    assert second["frame_height_basis"]["height_m"] == pytest.approx(expected_height+.8)
    assert evidence["geology_method"] == "surface_vertical_offset"
    assert evidence["foundation_geometry_modeled"] is False
    assert "未校核整个基础底面" in evidence["height_basis_scope"]
    assert len(generated["section"]["discrete_components"]) == 4
    assert all(member["scope_category"] == "pier" and not member["excavate"] for member in columns(generated))
    saved_layout = generated["section"]["aqueduct_frame_layout"]
    assert "foundation_top_offset_m" not in saved_layout
    assert evidence["weathering_foundation"] == saved_layout["weathering_foundation"]
    assert saved_layout["generated_snapshot"]["columns"][0] == {"component_id": first["component_id"], **evidence}


def test_weak_weathering_unknown_lower_limit_is_explicit_and_roundtrips():
    config = weathering_layout("weak")
    config["weathering_foundation"].update(strong_top_depth_m=None, weak_bottom_depth_m=None)
    generated = generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    reopened = json.loads(json.dumps(generated, ensure_ascii=False))
    evidence = columns(reopened)[0]["frame_height_basis"]
    assert evidence["strong_top_elevation"] is None
    assert evidence["weak_bottom_elevation"] is None
    assert evidence["bearing_layer_bottom_elevation"] is None
    validate_aqueduct_frame_generation(reopened, terrain(), alignment=alignment().to_dict())
    assert generate_aqueduct_frames(reopened, terrain(), alignment=alignment()) == reopened


def test_zero_embedment_places_foundation_bottom_on_selected_layer_top():
    config = weathering_layout()
    config["weathering_foundation"]["embedment_m"] = 0.
    generated = generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    evidence = columns(generated)[0]["frame_height_basis"]
    assert evidence["foundation_bottom_elevation"] == evidence["bearing_layer_top_elevation"]


def test_irrelevant_offset_does_not_affect_weathering_and_switching_back_preserves_legacy_schema():
    ground, route = terrain(), alignment()
    config = weathering_layout()
    expected = generate_aqueduct_frames(asset(), ground, layout=config, alignment=route)
    config.update(foundation_top_offset_m="不使用的旧字段")
    config["weathering_foundation"]["unknown_field"] = "不保留"
    actual = generate_aqueduct_frames(asset(), ground, layout=config, alignment=route)
    assert actual == expected
    legacy = generate_aqueduct_frames(asset(), ground, layout=layout(), alignment=route)
    switch = {**layout(), "foundation_mode": "offset", "weathering_foundation": {"invalid": True}}
    switched = generate_aqueduct_frames(expected, ground, layout=switch, alignment=route)
    assert switched == legacy
    saved = switched["section"]["aqueduct_frame_layout"]
    assert "foundation_mode" not in saved and "weathering_foundation" not in saved
    assert saved["generated_snapshot"]["contract"] == "aqueduct_frames_profile_tin_1.0"
    validate_aqueduct_frame_generation(legacy, ground, alignment=route)


@pytest.mark.parametrize("field,value,match", [
    ("bearing_layer", "other", "持力层须选择"),
    ("strong_top_depth_m", None, "须填写强风化层顶面"),
    ("strong_top_depth_m", -1., "不能为负"),
    ("strong_bottom_depth_m", None, "强风化层底面"),
    ("strong_bottom_depth_m", -1., "不能为负"),
    ("strong_bottom_depth_m", 1., "底面深度须大于顶面"),
    ("strong_bottom_depth_m", .5, "底面深度须大于顶面"),
    ("weak_bottom_depth_m", 4., "弱风化层底面深度须大于"),
    ("weak_bottom_depth_m", 3., "弱风化层底面深度须大于"),
    ("embedment_m", -.1, "不能为负"),
    ("embedment_m", None, "基础底进入"),
    ("embedment_m", 3., "达到或穿过所选持力层下限"),
    ("embedment_m", 3.1, "达到或穿过所选持力层下限"),
    ("foundation_thickness_m", 0., "须大于0"),
    ("foundation_thickness_m", -.1, "须大于0"),
    ("foundation_thickness_m", None, "扩大基础总厚度"),
    ("foundation_thickness_m", float("nan"), "扩大基础总厚度"),
    ("strong_bottom_depth_m", float("inf"), "强风化层底面")])
def test_invalid_weathering_inputs_are_blocked_before_generation(field, value, match):
    config = weathering_layout()
    config["weathering_foundation"][field] = value
    with pytest.raises(ConstructionInputError, match=match):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())


def test_unknown_foundation_mode_missing_parameters_and_weak_layer_crossing_are_blocked():
    config = weathering_layout()
    config["foundation_mode"] = "other"
    with pytest.raises(ConstructionInputError, match="基础顶取高方式"):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    config["foundation_mode"] = "weathering"
    config["weathering_foundation"] = None
    with pytest.raises(ConstructionInputError, match="地层和基础参数"):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())
    config = weathering_layout("weak")
    config["weathering_foundation"]["embedment_m"] = 4.
    with pytest.raises(ConstructionInputError, match="达到或穿过所选持力层下限"):
        generate_aqueduct_frames(asset(), terrain(), layout=config, alignment=alignment())


@pytest.mark.parametrize("change", ["strong_top_depth_m", "strong_bottom_depth_m", "weak_bottom_depth_m",
                                   "embedment_m", "foundation_thickness_m", "bearing_layer", "record", "terrain", "profile"])
def test_weathering_parameters_and_derived_evidence_participate_in_stale_validation(change):
    ground = terrain()
    generated = generate_aqueduct_frames(asset(), ground, layout=weathering_layout(), alignment=alignment())
    saved = generated["section"]["aqueduct_frame_layout"]
    if change == "bearing_layer":
        saved["weathering_foundation"][change] = "weak"
    elif change == "record":
        saved["generated_snapshot"]["columns"][0]["foundation_bottom_elevation"] += .1
    elif change == "terrain":
        ground.points[0, 2] += .1
    elif change == "profile":
        generated["profile_points"][1]["elevation"] += .1
    else:
        saved["weathering_foundation"][change] += .1
    with pytest.raises(ConstructionInputError, match="重新生成"):
        validate_aqueduct_frame_generation(generated, ground, alignment=alignment())


def test_weathering_columns_and_explicit_foundation_pits_are_counted_separately():
    ground, route = terrain(), alignment()
    current = generate_aqueduct_frames(asset(), ground, layout=weathering_layout("weak"), alignment=route)
    # These are explicit TEST design inputs, independently supplied through
    # the existing foundation member interface. The height generator creates
    # none of these sizes, entities or four-sided excavation assumptions.
    for member in columns(current):
        evidence = member["frame_height_basis"]
        current["section"]["discrete_components"].append({
            "component_id": "test_foundation_"+member["component_id"], "name": "TEST明确输入扩大基础",
            "material": "concrete", "grade": "C30", "scope_category": "foundation",
            "station_start": member["frame_station"]-1., "station_end": member["frame_station"]+1.,
            "offset": member["offset"], "width": 2.,
            "bottom_elevation": evidence["foundation_bottom_elevation"],
            "top_elevation": evidence["foundation_top_elevation"], "excavate": True,
            "construction": {**{"working_space_"+side: .5 for side in ("left", "right", "front", "back")},
                             **{"excavation_slope_"+side: 0. for side in ("left", "right", "front", "back")},
                             "bedding_thickness": 0., "bedding_extension": 0.}})
    source = {"networks": [{"network_id": "WEATHERING_TEST", "alignment": route, "assets": [current]}]}
    _result, payload = calculate_workbench(ground, source, accuracy={"profile_step": 10.})
    column_ids = {member["component_id"] for member in columns(current)}
    measured = [row for row in payload["quantity_items"] if row["component_id"] in column_ids]
    assert len(measured) == 4
    assert sum(row["quantity"] for row in measured) == pytest.approx(7.52)
    foundations = [row for row in payload["quantity_items"]
                   if row.get("scope_category") == "foundation" and row["component_id"] == "concrete"]
    assert len(foundations) == 4
    assert sum(row["quantity"] for row in foundations) == pytest.approx(12.8)
    assert len(current["section"]["discrete_components"]) == 8
    assert payload["excavation_volume"] > 0


def test_underground_weathering_columns_without_explicit_foundation_excavation_are_blocked():
    from 土石方计算.services.network_section_calculator import NetworkSectionCalculationError
    ground, route = terrain(), alignment()
    current = generate_aqueduct_frames(asset(), ground, layout=weathering_layout("weak"), alignment=route)
    source = {"networks": [{"network_id": "WEATHERING_TEST", "alignment": route, "assets": [current]}]}
    with pytest.raises(NetworkSectionCalculationError, match="仍有应挖未挖"):
        calculate_workbench(ground, source, accuracy={"profile_step": 10.})
