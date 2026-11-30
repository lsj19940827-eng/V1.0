# -*- coding: utf-8 -*-
"""保存原双精度地形及世界坐标成果，不把校核曲线称为实体方量。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import pytest
import rhino3dm
from shapely.geometry import Polygon, mapping

from 土石方计算.io.independent_model_exporter import export_review_model
from tools.terrain_mesh_reader.reader import HELPER, read_mesh


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def payload(origin=(624500.0000123456, 3481500.00004321)):
    x, y = origin
    sections = [{"station": s, "ground_points": [[-0.1, 410.023456789+s], [0, 410.123456789+s], [0.1, 410.223456789+s]],
                 "design_points": [[-0.1, 409], [0.1, 409]],
                 "excavation_boundary": [[-0.1, 409], [0.1, 409], [0.1, 410.223456789+s], [-0.1, 410.023456789+s], [-0.1, 409]],
                 "area_result": {"excavation_total": 0.2, "ground_elevation_center": 410.123456789+s}}
                for s in (0, 0.5)]
    return {"kind": "linear", "status": "READY", "converged": True, "units": "m",
            "input_hash": "declared-input", "excavation_volume": 0.1, "backfill_volume": None,
            "sections": sections, "mid_sections": [],
            "calculation_input": {"alignment": [{"station": 0, "x": x, "y": y+0.25},
                                                   {"station": 0.5, "x": x+0.5, "y": y+0.25}],
                                  "design_profile": {"station_elevation_table": {0: 409, 0.5: 409.5}}},
            "integration_method": "exact_tin_sections_actual_midpoint_simpson"}


def objects_by_role(model, role):
    return [obj for obj in model.Objects if obj.Attributes.GetUserString("qx_review_role") == role]


@pytest.fixture
def double_terrain(tmp_path):
    if not HELPER.is_file():
        pytest.fail("实际双精度读写验收要求已构建 TerrainMeshReader")
    path = tmp_path/"原始双精度地形.3dm"
    result = subprocess.run([str(HELPER), "--write-precision-control", str(path)],
                            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stderr
    original = rhino3dm.File3dm.Read(str(path))
    original.Objects[0].Attributes.Name = "原测量TIN"
    original.Objects[0].Attributes.SetUserString("measurement_source", "原始资料保留")
    original.Objects.AddLine(rhino3dm.Point3d(624500, 3481500, 410), rhino3dm.Point3d(624501, 3481500, 411))
    assert original.Write(str(path), 8)
    return path


def test_original_double_XYZ_faces_and_original_objects_survive_actual_saved_readback(double_terrain, tmp_path):
    before_hash = digest(double_terrain)
    before_points, before_faces, info = read_mesh(double_terrain)
    # 对照数据含 float32 无法保持的测量坐标小数，不能只验常规整数点。
    assert before_points[0] == pytest.approx([624500.0000123456, 3481500.00004321, 410.123456789], abs=1e-12, rel=0)
    data = payload()
    data["terrain"] = {"path": str(double_terrain), "source_sha256": before_hash, "mesh_index": 0}
    target = tmp_path/"独立算量校核模型.3dm"
    assert export_review_model(data, target) == str(target.resolve())
    assert digest(double_terrain) == before_hash
    after_points, after_faces, after_info = read_mesh(target)
    assert np.array_equal(before_points, after_points)
    assert np.array_equal(before_faces, after_faces)
    assert info["double_precision_vertices"] and after_info["double_precision_vertices"]
    saved = rhino3dm.File3dm.Read(str(target))
    old = rhino3dm.File3dm.Read(str(double_terrain))
    for original in old.Objects:
        retained = saved.Objects.FindId(original.Attributes.Id)
        assert retained is not None
        assert retained.Attributes.Name == original.Attributes.Name
        assert retained.Attributes.GetUserString("measurement_source") == original.Attributes.GetUserString("measurement_source")
    audit = json.loads(Path(str(target)+".review-audit.json").read_text(encoding="utf-8"))
    assert audit["passed"] and audit["all_original_XYZ_equal"] and audit["all_original_faces_equal"]
    assert audit["output_sha256"] == digest(target)
    assert "not_review_curve_or_solid" in audit["quantity_basis"]


def test_left_negative_right_positive_are_exported_in_real_survey_coordinates(tmp_path):
    data = payload()
    target = tmp_path/"世界坐标.3dm"
    export_review_model(data, target)
    model = rhino3dm.File3dm.Read(str(target))
    curve = objects_by_role(model, "ground_section")[0].Geometry
    p = curve.Point(0)
    assert (p.X, p.Y, p.Z) == pytest.approx((624500.0000123456, 3481500.35004321, 410.023456789), abs=1e-10, rel=0)
    last = curve.Point(curve.PointCount-1)
    assert last.Y < p.Y  # 东向线路左为北、右为南。
    axis = objects_by_role(model, "design_axis")[0].Geometry
    assert axis.Point(0).Z == 409
    assert axis.Point(axis.PointCount-1).Z == 409.5
    for obj in objects_by_role(model, "excavation_boundary"):
        assert obj.Geometry.IsClosed
        assert obj.Attributes.GetUserString("qx_geometry_basis") == "review_curves_not_quantity_solids"
        assert obj.Attributes.GetUserString("qx_total_excavation_volume") == "0.10000000000000001"
    assert model.Strings["qx_review_terrain_attached"] == "false"


def test_native_section_missing_world_pose_is_rejected(tmp_path):
    data = payload()
    data["inputs"] = {"asset": {"alignment": {"native_samples": [{"station": 0}, {"station": 0.5}]}}}
    with pytest.raises(ValueError, match="origin/lateral"):
        export_review_model(data, tmp_path/"不得猜位置.3dm")
    assert not (tmp_path/"不得猜位置.3dm").exists()


def test_native_sections_with_actual_origin_and_lateral_use_that_pose(tmp_path):
    data = payload()
    data["calculation_input"] = {}
    data["inputs"] = {"asset": {"alignment": {"source": "rhino_curve"}}}
    for index, section in enumerate(data["sections"]):
        section.update(origin=[100+index, 200+index, 95+index], lateral=[1, 0, 0],
                       coordinate_mode="offset_absolute_elevation")
    target = tmp_path/"已知断面姿态.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    p = objects_by_role(saved, "ground_section")[0].Geometry.Point(0)
    assert (p.X, p.Y, p.Z) == pytest.approx((99.9, 200, 410.023456789))


def test_site_ground_boundary_preserves_TIN_edge_peak_and_bottom_uses_actual_elevation(tmp_path):
    x, y = 35000000.000125, 624500.0000123456
    points = np.array([[x+xx, y+yy, 120 if xx == 0.5 else 100]
                       for xx in (0, 0.5, 1) for yy in (0, 1)])
    triangles = np.array([[0, 2, 3], [0, 3, 1], [2, 4, 5], [2, 5, 3]])
    terrain = tmp_path/"已有地形.npz"
    np.savez(terrain, points=points, triangles=triangles)
    boundary = mapping(Polygon([(x, y), (x+1, y), (x+1, y+1), (x, y+1)]))
    data = {"kind": "site", "status": "READY", "converged": True, "units": "m", "excavation_volume": 5,
            "terrain": {"path": str(terrain), "source_sha256": digest(terrain)}, "bottom_boundary": boundary,
            "calculation_boundary": boundary, "calculation_input": {"bottom_elevation": 90}}
    target = tmp_path/"基坑校核.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    bottom = objects_by_role(saved, "bottom_boundary")[0].Geometry
    assert bottom.Point(0).X == x and bottom.Point(0).Y == y and bottom.Point(0).Z == 90
    ground = objects_by_role(saved, "calculation_ground_boundary")[0].Geometry
    assert ground.IsClosed
    assert max(ground.Point(i).Z for i in range(ground.PointCount)) == 120
    assert any(ground.Point(i).X == x+0.5 for i in range(ground.PointCount))
    assert not [obj for obj in saved.Objects if isinstance(obj.Geometry, rhino3dm.Mesh)]


def test_site_without_terrain_preserves_holes_and_marks_plan_boundary_as_Z0(tmp_path):
    boundary = mapping(Polygon([(100, 200), (104, 200), (104, 204), (100, 204)],
                               [[(101, 201), (102, 201), (102, 202), (101, 202)]]))
    data = {"kind": "site", "status": "READY", "converged": True, "excavation_volume": 12,
            "bottom_boundary": boundary, "calculation_boundary": boundary, "inputs": {"bottom_elevation": 95}}
    target = tmp_path/"只有边界.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    assert len(objects_by_role(saved, "bottom_boundary")) == 2
    assert len(objects_by_role(saved, "calculation_plan_boundary")) == 2
    for obj in objects_by_role(saved, "calculation_plan_boundary"):
        assert obj.Geometry.Point(0).Z == 0
        assert obj.Attributes.GetUserString("qx_elevation_basis") == "plan_reference_only_Z0_not_ground"


def test_original_terrain_cannot_be_overwritten_and_changed_source_is_rejected(double_terrain, tmp_path):
    original_hash = digest(double_terrain)
    data = payload()
    data["terrain"] = {"path": str(double_terrain), "source_sha256": original_hash}
    with pytest.raises(ValueError, match="不能覆盖"):
        export_review_model(data, double_terrain)
    data["terrain"]["source_sha256"] = "0"*64
    with pytest.raises(ValueError, match="已改变"):
        export_review_model(data, tmp_path/"旧结果不导出.3dm")
    assert digest(double_terrain) == original_hash


def test_failed_saved_verification_preserves_previous_output_and_cleans_temporary_files(tmp_path, monkeypatch):
    import 土石方计算.io.independent_model_exporter as exporter
    target = tmp_path/"已有校核.3dm"
    target.write_bytes(b"previous-reviewed-output")
    def fail(*args, **kwargs):
        raise IOError("保存后原地形坐标已变化")
    monkeypatch.setattr(exporter, "_verify_saved", fail)
    with pytest.raises(IOError, match="坐标已变化"):
        export_review_model(payload(), target)
    assert target.read_bytes() == b"previous-reviewed-output"
    assert not list(tmp_path.glob(".qx-review-*"))


def test_missing_world_alignment_and_missing_bottom_elevation_are_not_guessed(tmp_path):
    data = payload()
    data["calculation_input"] = {}
    with pytest.raises(ValueError, match="世界坐标"):
        export_review_model(data, tmp_path/"缺位置.3dm")
    boundary = mapping(Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]))
    data = {"kind": "site", "status": "READY", "converged": True, "bottom_boundary": boundary,
            "calculation_boundary": boundary, "inputs": {"water_level": 100}}
    with pytest.raises(ValueError, match="坑底高程"):
        export_review_model(data, tmp_path/"水位不作坑底.3dm")


@pytest.mark.parametrize("change", [{"status": "FAILED"}, {"converged": False}, {"units": "mm"}])
def test_incomplete_or_unscaled_results_are_rejected(tmp_path, change):
    data = payload()
    data.update(change)
    with pytest.raises(ValueError):
        export_review_model(data, tmp_path/"未通过.3dm")


def test_actual_mountain_section_nonzero_microscopic_edge_is_preserved_as_linear_nurbs(tmp_path):
    # 真实工作台结果 S=7161.5809816498368 的四点子样，原最短世界边1.16e-10m。
    # PolylineCurve会按IsCoincident拒绝，不能按工程容差删掉这些非零点。
    data = {"kind": "linear", "status": "READY", "converged": True, "units": "m",
            "excavation_volume": 1, "input_hash": "actual-mountain-section-subsample",
            "calculation_input": {"alignment": [
                {"station": 7158.665054435192, "x": 620833.3188422001, "y": 3477110.468248411},
                {"station": 7318.665054435192, "x": 620802.1763828, "y": 3476953.5283005885}]},
            "sections": [{"station": 7161.5809816498368, "ground_points": [
                [-6.160537239766604, 507.6879999999424],
                [-6.160537239169892, 507.6880000000011],
                [-6.160537239063668, 507.6880000000014], [-6, 507.6945317024359]],
                "design_points": [], "excavation_boundary": []}]}
    target = tmp_path/"真实微短边.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    obj = objects_by_role(saved, "ground_section")[0]
    assert isinstance(obj.Geometry, rhino3dm.NurbsCurve)
    assert obj.Geometry.IsValid and obj.Geometry.Degree == 1 and not obj.Geometry.IsRational
    controls = obj.Geometry.Points
    assert len(controls) == 4
    assert (controls[1].X, controls[1].Y, controls[1].Z) == (620838.794, 3477106.409, 507.6880000000011)
    assert (controls[2].X, controls[2].Y, controls[2].Z) == (620838.7939999999, 3477106.409, 507.6880000000014)
    assert controls[1].X != controls[2].X  # 真实非零微短边仍在。
    audit = json.loads(Path(str(target)+".review-audit.json").read_text(encoding="utf-8"))
    record = audit["display_normalizations"][0]
    assert record["role"] == "ground_section" and record["station_m"] == "7161.5809816498368"
    assert record["removed_exact_consecutive_duplicates"] == 0
    assert record["representation"] == "degree1_nurbs_exact_polyline"
    assert 0 < record["minimum_nonzero_segment_length_m"] < 2e-10


def test_exact_repeated_display_points_are_removed_without_changing_remaining_curve(tmp_path):
    data = payload()
    original = data["sections"][0]["ground_points"]
    original.insert(1, original[0][:])
    target = tmp_path/"连续重复显示点.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    obj = objects_by_role(saved, "ground_section")[0]
    assert obj.Geometry.PointCount == 3
    assert obj.Attributes.GetUserString("qx_removed_exact_duplicates") == "1"
    assert obj.Attributes.GetUserString("qx_curve_representation") == "polyline"


def test_exact_zero_world_length_geometry_keeps_traceable_point_marker(tmp_path):
    data = payload()
    data["sections"][0]["ground_points"] = [[0, 410], [0, 410]]
    target = tmp_path/"退化显示点有记录.3dm"
    export_review_model(data, target)
    saved = rhino3dm.File3dm.Read(str(target))
    obj = objects_by_role(saved, "ground_section")[0]
    assert isinstance(obj.Geometry, rhino3dm.Point)
    assert obj.Attributes.GetUserString("qx_curve_representation") == "point_marker_exact_zero_world_length"
    assert obj.Attributes.GetUserString("qx_station_m") == "0"
