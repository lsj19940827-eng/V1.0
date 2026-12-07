"""The construction list follows engineering objects across non-open-cut spans."""
from copy import deepcopy

import pytest

from app_渠系计算前端.earthwork.pipe_construction_objects import construction_objects
from test_section_workbench_ui import ui
from 土石方计算.adapters.workbench_sources import import_workbench_project


def _three_pressure_runs():
    sections = [("有压管道", "-", 0., 10.), ("定向钻", "穿路", 10., 20.),
                ("有压管道", "-", 20., 30.), ("顶管", "穿沟", 30., 40.),
                ("有压管道", "-", 40., 50.)]
    nodes = [
        {"structure_type": kind, "name": name, "profile_row_id": f"{index}-{station}",
         "station_MC": station, "x": station, "y": 0., "section_params": {"D": .7}}
        for index, (kind, name, start, end) in enumerate(sections)
        for station in (start, end)
    ]
    return import_workbench_project({"water_profile_panel": {"calculated_nodes": nodes}})


def _spans(objects):
    return [[(part["station_start"], part["station_end"]) for _, part in members]
            for members in objects.values()]


def test_pressure_runs_share_one_object_even_with_multiple_specifications():
    inputs = _three_pressure_runs()
    middle = inputs["networks"][1]["assets"][0]
    middle["section"]["nominal_diameter_m"] = .8
    before = deepcopy(inputs)

    objects = construction_objects(inputs)

    assert _spans(objects) == [[(0., 10.), (20., 30.), (40., 50.)]]
    key, = objects
    owner = inputs["networks"][0]
    assert key == (owner["network_id"], owner["assets"][0]["asset_id"])
    assert objects[key][1][1] is middle
    assert [network["assets"] for network in inputs["networks"]] == [
        network["assets"] for network in before["networks"]]
    assert inputs["excluded"] == before["excluded"]


@pytest.mark.parametrize("separation", ["incomplete_coverage", "other_route", "distinct_building"])
def test_pressure_runs_with_unrelated_gaps_or_distinct_names_stay_separate(separation):
    inputs = _three_pressure_runs()
    if separation == "incomplete_coverage":
        inputs["excluded"][0]["station_end"] = 19.
    elif separation == "other_route":
        inputs["excluded"][0]["route_id"] = "unrelated"
    else:
        inputs["networks"][0]["assets"][0]["name"] = "上游支管"
        inputs["networks"][1]["assets"][0]["name"] = "下游支管"

    assert _spans(construction_objects(inputs)) == [[(0., 10.)], [(20., 30.), (40., 50.)]]


def test_construction_objects_include_culverts_and_siphons_but_skip_disabled_placeholders():
    inputs = {"networks": [{"network_id": "route", "assets": [
        {"asset_id": "culvert", "kind": "culvert", "section_type": "circular_culvert"},
        {"asset_id": "old-culvert", "kind": "open_channel", "section_type": "circular_channel",
         "source_type": "明渠-圆形"},
        {"asset_id": "siphon", "kind": "siphon", "section_type": "circular_siphon"},
        {"asset_id": "pressure-route-profile", "kind": "pipe", "section_type": "circular_culvert",
         "enabled": False},
        {"asset_id": "tunnel", "kind": "tunnel", "section_type": "circular_siphon"},
    ]}]}

    assert list(construction_objects(inputs)) == [
        ("route", "culvert"), ("route", "old-culvert"), ("route", "siphon")]


def test_longitudinal_source_keeps_one_pipeline_and_applies_cover_across_open_cut_members(ui, monkeypatch):
    app, create, _, warnings = ui
    inputs = _three_pressure_runs()
    panel = create()
    panel._inputs = inputs
    panel._refresh_assets()
    panel.show()
    key, = construction_objects(inputs)
    assert panel._show_pipe_source(*key)
    app.processEvents()
    source = panel.pipe_profile_editor
    assert source.isVisible()
    assert source.object_choice.count() == 1 and source.object_choice.isHidden()
    assert "K0+000.000 ～ K0+050.000" in source._object_display.label.text()
    previews = []
    monkeypatch.setattr(panel, "generate_cover", lambda **payload: previews.append(payload["candidates"]))
    source.source.setCurrentIndex(source.source.findData("cover"))
    source.depth.setValue(3.2)
    source.preview_cover.click()
    candidates, = previews
    assert len(candidates) == 3
    assert {asset["construction"]["cover_depth"] for asset in candidates.values()} == {3.2}
    source.apply.click()
    assert [network["assets"][0]["construction"]["cover_depth"] for network in panel._inputs["networks"]] == [3.2] * 3
    assert panel._inputs["excluded"] == inputs["excluded"]
    assert not warnings


def test_special_percentage_uses_whole_pipe_axis_with_exact_trenchless_geometry(ui):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs
    from test_special_pipe_materials import road
    from 土石方计算.services.pipe_general_section import apply_general_section, general_section_groups
    from 土石方计算.services.special_pipe_materials import list_special_material_groups, validate_special_pipe_materials

    route, retained = mixed_inputs()
    for asset in retained:
        asset["name"] = "有压管道"
    for asset, slope in zip((route["assets"][1], route["assets"][3]), (.75, 0.), strict=True):
        asset["design_profile"] = {"reference": "pipe_axis", "elements": [{"kind": "line",
            "station_start": asset["station_start"], "station_end": asset["station_end"], "z_start": 8., "slope": slope}]}
    inputs = {"networks": [route]}
    members = [(route["route_id"], part["asset_id"]) for part in retained]
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(inputs, *members[0], member_identities=members)
    widget.open_add()
    widget.modes["ratio"].click()
    assert widget.spec.count() == 1 and widget.spec.isHidden()
    assert widget._group()["object_axis_length_m"] == pytest.approx(52.5)
    assert widget._group()["available_length_m"] == pytest.approx(30.)
    widget.edits["ratio"].setText("10")
    assert "折算 5.25 m" in widget.summary.text()
    widget._draft()["overrides"] = road()["overrides"]
    assert widget.save(), widget.error.text()
    updated = widget._inputs
    configured, = [g for g in list_special_material_groups(updated) if g["configured"]]
    assert configured["rows"][0]["length_m"] == pytest.approx(5.25)
    assert configured["object_axis_basis"] == "actual_pipe_axis_length"
    assert updated["networks"][0]["assets"] == inputs["networks"][0]["assets"]

    ordinary, = general_section_groups(updated, members)
    edited = apply_general_section(updated, ordinary["spans"], {"construction.working_space_left": .61})
    assert validate_special_pipe_materials(edited)["valid"]
    migrated, = [group for group in list_special_material_groups(edited) if group["configured"]]
    assert migrated["group_id"] != configured["group_id"]
    assert migrated["rows"][0]["length_m"] == pytest.approx(5.25)
