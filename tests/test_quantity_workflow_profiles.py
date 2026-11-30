from copy import deepcopy
import json

import ezdxf
import pytest

from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_profile
from 土石方计算.services.imported_design_profiles import (
    read_quantity_profile, prepare_imported_profile, bind_imported_route_profile,
)
from 土石方计算.services.quantity_workflow import (
    bind_quantity_profile, discover_quantity_cases,
)


def pipe(start, end, identity="pipe"):
    return {"asset_id": identity, "kind": "pipe", "section_type": "circular_culvert",
            "station_start": start, "station_end": end, "construction": {"burial_mode": "cover_depth"}}


def profile(start=0., end=100., z=300.):
    return normalize_design_profile([
        {"station": start, "elevation": z}, {"station": end, "elevation": z+10.}], reference="pipe_axis")


def test_explicit_coordinate_unit_overrides_cad_header_without_scaling_metres(tmp_path):
    path = tmp_path/"axis.dxf"
    document = ezdxf.new(); document.header["$INSUNITS"] = 1
    document.modelspace().add_lwpolyline([(0, 300), (100, 310)])
    document.saveas(path)
    actual, source = read_quantity_profile(path)
    assert source["source_insunits"] == 1
    assert source["coordinate_units"] == "m"
    assert evaluate_profile(actual, 0)[0] == 300
    assert evaluate_profile(actual, 100)[0] == 310


def test_local_tail_maps_both_open_cut_parts_to_same_route_origin():
    first, second = pipe(3000., 3040., "first"), pipe(3060., 3100., "second")
    inputs = {"networks": [{"assets": [first, second]}]}
    for selected, expected in [(first, 300.), (second, 306.)]:
        mapped, report = prepare_imported_profile(profile(), selected, inputs=inputs)
        assert report["station_offset_m"] == 3000.
        assert evaluate_profile(mapped, selected["station_start"])[0] == expected


def test_import_rounding_extends_terminal_less_than_one_millimetre_only():
    mapped, report = prepare_imported_profile(profile(end=99.99993), pipe(0, 100))
    assert mapped["station_end"] == 100
    assert report["terminal_rounding_m"] == pytest.approx([.00007])
    with pytest.raises(ValueError):
        prepare_imported_profile(profile(end=99.9), pipe(0, 100))


def test_millimetre_profile_scales_coordinates_and_retains_gradient():
    mapped, report = prepare_imported_profile(profile(end=100000., z=300000.), pipe(10, 110), source_units="mm")
    assert mapped["elements"][0]["slope"] == .0001
    assert evaluate_profile(mapped, 10)[0] == 300
    assert evaluate_profile(mapped, 110)[0] == pytest.approx(300.01)
    assert report["coordinate_scale_to_m"] == .001


def test_arc_geometry_retains_radius_and_centre_when_local_station_maps():
    original = normalize_design_profile({"vertices": [[0, 10], [100, 10]], "bulges": [.1]}, reference="pipe_axis")
    expected = deepcopy(original)
    mapped, report = prepare_imported_profile(original, pipe(500, 600))
    a, b = original["elements"][0], mapped["elements"][0]
    assert b["kind"] == "arc"
    assert b["center_station"] == a["center_station"]+500
    assert b["center_elevation"] == a["center_elevation"]
    assert b["radius"] == a["radius"]
    assert b["branch"] == a["branch"]
    assert original == expected


def test_binding_adopts_actual_axis_and_binds_trenchless_spatial_profile():
    first, second = pipe(1000, 1040, "first"), pipe(1060, 1100, "second")
    inputs = {"networks": [{"assets": [first, second]}], "excluded": [{
        "construction_method": "顶管", "station_start": 1040, "station_end": 1060,
        "source_identity": "jacking", "original_asset_snapshot": {"D": 1.}}]}
    report = bind_quantity_profile(inputs, profile(), {"path": "source.dxf"})
    assert report["station_offset_m"] == 1000
    assert first["construction"]["burial_mode"] == "actual_axis"
    assert evaluate_profile(second["design_profile"], 1060)[0] == 306
    bore = inputs["excluded"][0]
    assert bore["original_asset_snapshot"] == {"D": 1.}
    assert bore["trenchless_route_profile"]["reference"] == "pipe_axis"
    assert evaluate_profile(bore["trenchless_route_profile"], 1050)[0] == 305.
    assert bore["profile_import_mapping"]["station_offset_m"] == 1000.


def test_manifest_resolves_saved_project_parameters(tmp_path):
    for filename in ("test.xlsx", "test.dwg", "axis.dxf"):
        (tmp_path/filename).touch()
    (tmp_path/"工程量流程.json").write_text(json.dumps({"cases": [{"name": "工程一",
        "workbook": "test.xlsx", "terrain": "test.dwg", "profile": "axis.dxf",
        "parameters": {"working_space_m": .8}}]}, ensure_ascii=False), encoding="utf8")
    cases = discover_quantity_cases(tmp_path)
    assert cases[0]["parameters"]["working_space_m"] == .8
    assert cases[0]["profile"] == str((tmp_path/"axis.dxf").resolve())


def test_reader_rejects_multiple_candidate_axes(tmp_path):
    document = ezdxf.new()
    for z in (300, 310):
        document.modelspace().add_lwpolyline([(0, z), (100, z+1)])
    path = tmp_path/"axis.dxf"; document.saveas(path)
    with pytest.raises(ValueError, match="一条"):
        read_quantity_profile(path)


def split_route_fixture():
    stations = [1000., 1030., 1040., 1070., 1080., 1100.]
    points = [{"profile_row_id": f"p{i}", "x": s, "y": 50., "route_station": s}
              for i, s in enumerate(stations)]
    networks = [{"network_id": f"route-{i}", "source_identity": "water_profile",
        "source": {"kind": "water_profile_panel"},
        "alignment": {"ip_points": deepcopy(points)},
        "assets": [pipe(stations[i*2], stations[i*2+1], f"pipe-{i}")]}
        for i in range(3)]
    excluded = [{"route_id": "water_profile", "construction_method": "定向钻",
        "source_identity": f"bore-{i}", "station_start": stations[i*2+1],
        "station_end": stations[i*2+2], "original_asset_snapshot": {
            "D": .7, "construction": {"working_space_left": .8},
            "original_fields": {"records": deepcopy(points[i*2+1:i*2+3])}}}
        for i in range(2)]
    other = deepcopy(networks[0]); other["network_id"] = "other-engineering-route"
    other["assets"][0]["asset_id"] = "other-pipe"
    for point in other["alignment"]["ip_points"]:
        point["y"] += 1000.
    networks.append(other)
    foreign_bore = deepcopy(excluded[0]); foreign_bore["source_identity"] = "other-bore"
    for point in foreign_bore["original_asset_snapshot"]["original_fields"]["records"]:
        point["y"] += 1000.
    excluded.append(foreign_bore)
    return {"networks": networks, "excluded": excluded}


def test_bulk_import_updates_three_split_pipes_and_two_bores_only_on_source_route(tmp_path):
    inputs = split_route_fixture(); before = deepcopy(inputs)
    source = tmp_path/"real_axis.dxf"; source.write_bytes(b"actual source bytes")
    selected = inputs["networks"][0]; asset = selected["assets"][0]
    updated, report = bind_imported_route_profile(inputs, selected, asset, profile(), source={"path": str(source)})
    assert inputs == before
    assert report["assets"] == ["pipe-0", "pipe-1", "pipe-2"]
    assert report["trenchless"] == ["bore-0", "bore-1"]
    assert report["mapping"]["station_offset_m"] == 1000.
    assert updated["networks"][-1] == inputs["networks"][-1]
    assert updated["excluded"][-1] == inputs["excluded"][-1]
    assert evaluate_profile(updated["networks"][1]["assets"][0]["design_profile"], 1070.)[0] == 307.
    for original, bore in zip(before["excluded"][:2], updated["excluded"][:2], strict=True):
        assert bore["original_asset_snapshot"] == original["original_asset_snapshot"]
        assert bore["trenchless_route_profile"]["reference"] == "pipe_axis"
        assert bore["trenchless_route_profile"]["station_start"] == original["station_start"]
        assert bore["trenchless_route_profile"]["station_end"] == original["station_end"]
        assert bore["profile_source_file"]["sha256"] == updated["input_files"][0]["sha256"]
    assert updated["networks"][0]["assets"][0]["profile_source_file"]["coordinate_units"] == "m"
    assert updated["input_files"][0]["station_offset_m"] == 1000.


def test_current_scope_keeps_sibling_profiles_and_bores_unchanged():
    inputs = split_route_fixture(); selected = inputs["networks"][0]
    updated, report = bind_imported_route_profile(inputs, selected, selected["assets"][0], profile(), scope="current")
    assert report["assets"] == ["pipe-0"]
    assert report["trenchless"] == []
    assert updated["networks"][1:] == inputs["networks"][1:]
    assert updated["excluded"] == inputs["excluded"]


def test_explicit_inlet_offset_clips_excess_tail_without_scaling():
    inputs = split_route_fixture(); selected = inputs["networks"][0]
    raw = profile(end=30.035, z=300.)
    updated, report = bind_imported_route_profile(inputs, selected, selected["assets"][0], raw,
        mapping={"station_offset_m": 1000., "source_units": "m", "mapping_basis": "按所选进口对齐"}, scope="current")
    actual = updated["networks"][0]["assets"][0]["design_profile"]
    assert actual["station_end"] == 1030.
    assert actual["elements"][0]["slope"] == raw["elements"][0]["slope"]
    assert evaluate_profile(actual, 1030.)[0] == pytest.approx(300.+10.*30./30.035)


def test_changed_source_file_aborts_bulk_import_before_any_mutation(tmp_path):
    inputs = split_route_fixture(); before = deepcopy(inputs)
    source = tmp_path/"axis.dxf"; source.write_bytes(b"new bytes")
    selected = inputs["networks"][0]
    with pytest.raises(ValueError, match="已变化"):
        bind_imported_route_profile(inputs, selected, selected["assets"][0], profile(),
            source={"path": str(source), "sha256": "old hash"})
    assert inputs == before
