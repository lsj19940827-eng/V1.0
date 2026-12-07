"""Independent centreline exports preserve elevations, gaps and semantic baselines."""
import csv
from copy import deepcopy
import hashlib
import json

import ezdxf
from openpyxl import load_workbook
import pytest

from 土石方计算.io.centerline_profile_exporter import (
    load_centerline_profile, save_centerline_profile_bundle,
    save_centerline_profile_csv, save_centerline_profile_dxf, profile_line_runs, profile_design_label,
)


def profile_fixture():
    points = []
    for station, z, run in ((0., 100.123456789123, "g1"), (1., 104., "g1"),
                            (2., None, None), (3., 102., "g2"), (4., 103., "g2")):
        points.append(dict(station=station, x=435000.123456789 + station, y=3042000.987654321,
                           ground_elevation=z, ground_run_id=run,
                           design_elevation=98. + station / 100, design_reference="inner_invert",
                           design_label="设计渠底", design_run_id="d1", asset_id="渠1"))
    points.insert(4, dict(points[3], design_elevation=110., design_reference="axis", design_label="首管管轴",
                          design_run_id="d2", asset_id="管1"))
    points[-1].update(design_elevation=111., design_reference="axis", design_label="首管管轴", design_run_id="d2", asset_id="管1")
    return dict(schema_version="1.0", kind="centerline_longitudinal", route_id="r1", route_name="真实起伏测试渠",
                station_start=0., station_end=4., sample_step=1., points=points,
                missing_ranges=[dict(station_start=1., station_end=3.)], metadata={},
                source_identity={"terrain_sha256": "a" * 64, "input_sha256": "b" * 64})


def test_editable_dxf_roundtrip_preserves_missing_terrain_and_design_jump(tmp_path):
    profile = profile_fixture()
    before = deepcopy(profile)
    target = tmp_path / "中心轴线纵断面.dxf"
    audit = save_centerline_profile_dxf(profile, target, horizontal_scale=1000, vertical_scale=100)
    doc = ezdxf.readfile(target)
    assert doc.header["$INSUNITS"] == 6
    assert audit["ground_run_count"] == audit["design_run_count"] == 2
    assert audit["actual_points_verified"] and audit["raw_profile_verified"] and audit["audit_errors"] == 0
    ground = list(doc.modelspace().query('LWPOLYLINE[layer=="轴线天然地面"]'))
    assert [list(e.get_points("xy")) for e in ground] == [
        [(0., (100.123456789123 - audit["elevation_datum"]) * 10), (1., (104. - audit["elevation_datum"]) * 10)],
        [(3., (102. - audit["elevation_datum"]) * 10), (4., (103. - audit["elevation_datum"]) * 10)]]
    labels = [str(e.dxf.text) for e in doc.modelspace().query("TEXT")]
    assert any("起止桩号" in value and "横向 1:1000" in value and "竖向 1:100" in value for value in labels)
    assert not any(term in value for value in labels for term in ("竖向放大", "沿原TIN", "竖向基准高程", "图线：", "来源指纹"))
    assert any("地形缺测" == value for value in labels)
    assert profile == before


def test_csv_full_float_precision_and_blank_missing_elevation(tmp_path):
    profile = profile_fixture()
    target = tmp_path / "高程表.csv"
    audit = save_centerline_profile_csv(profile, target)
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert float(rows[0]["天然地面高程(m)"]) == profile["points"][0]["ground_elevation"]
    assert float(rows[0]["X(m)"]) == profile["points"][0]["x"]
    assert rows[2]["天然地面高程(m)"] == ""
    assert rows[4]["设计高程基准"] == "axis"
    assert audit["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_bundle_json_readback_and_hashes_bind_actual_files(tmp_path):
    profile = profile_fixture()
    profile["points"][0]["design_label"] = "=设计数据"
    saved = save_centerline_profile_bundle(profile, tmp_path / "成果")
    assert load_centerline_profile(saved["json_path"]) == profile
    audit = saved["audit"]
    assert set(audit["files"]) == {"中心轴线纵断面.dxf", "高程表.xlsx", "纵断面成果.json"}
    assert {path.name for path in (tmp_path / "成果").iterdir()} == set(audit["files"])
    for name, digest in audit["files"].items():
        assert hashlib.sha256((tmp_path / "成果" / name).read_bytes()).hexdigest() == digest
    workbook = load_workbook(saved["xlsx_path"], data_only=True)
    try:
        assert workbook.sheetnames == ["高程表"]
        sheet = workbook["高程表"]
        assert sheet.freeze_panes == "A2"
        assert sheet.auto_filter.ref == "A1:G7"
        assert sheet.max_row == len(profile["points"]) + 1
        assert sheet["D2"].value == pytest.approx(profile["points"][0]["ground_elevation"], abs=1e-12, rel=0)
        assert sheet["B2"].value == pytest.approx(profile["points"][0]["x"], abs=1e-10, rel=0)
        assert sheet["D4"].value is None
        assert sheet["F6"].value == "管轴"
        assert sheet["G2"].value == "=设计数据"
    finally:
        workbook.close()
    data = json.loads((tmp_path / "成果" / "纵断面成果.json").read_text(encoding="utf-8"))
    data["profile"]["points"][0]["ground_elevation"] += .1
    (tmp_path / "成果" / "纵断面成果.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="内容校验失败"):
        load_centerline_profile(saved["json_path"])


@pytest.mark.parametrize("edit", [
    lambda p: p["points"][0].update(ground_elevation=float("nan")),
    lambda p: p.update(station_end=0),
    lambda p: p["points"][1].update(station=-1),
    lambda p: p["missing_ranges"][0].update(station_end=40),
])
def test_invalid_profile_rejects_before_replacing_existing_file(tmp_path, edit):
    profile = profile_fixture()
    edit(profile)
    target = tmp_path / "原图.dxf"
    target.write_bytes(b"old drawing")
    with pytest.raises(ValueError):
        save_centerline_profile_dxf(profile, target)
    assert target.read_bytes() == b"old drawing"


def test_dxf_readback_failure_preserves_previous_target(tmp_path, monkeypatch):
    target = tmp_path / "原图.dxf"
    target.write_bytes(b"old drawing")
    monkeypatch.setattr(ezdxf, "readfile", lambda _: (_ for _ in ()).throw(ValueError("saved read failed")))
    with pytest.raises(ValueError, match="saved read failed"):
        save_centerline_profile_dxf(profile_fixture(), target)
    assert target.read_bytes() == b"old drawing"


def test_bundle_checks_cancel_between_exports(tmp_path):
    calls = []
    def cancelled():
        calls.append(True)
        return len(calls) == 3
    with pytest.raises(ValueError, match="已取消"):
        save_centerline_profile_bundle(profile_fixture(), tmp_path / "cancelled", cancelled=cancelled)
    assert not list(tmp_path.iterdir())


def test_unlabelled_common_bottom_is_not_named_pipe_axis(tmp_path):
    profile = profile_fixture()
    for point in profile["points"]:
        point["design_label"] = None
        point["design_reference"] = "common_outer_bottom"
    target = tmp_path / "外管底.dxf"
    save_centerline_profile_dxf(profile, target)
    design = ezdxf.readfile(target).modelspace().query('LWPOLYLINE[layer=="轴线设计高程"]')
    for entity in design:
        label = entity.get_xdata("QX_CENTERLINE_PROFILE")[1].value
        assert label == "共同外管底"


def test_dxf_keeps_test_marker_and_stores_design_diagnostics_in_profile_record(tmp_path):
    profile = profile_fixture()
    profile["metadata"] = dict(test_only=True, contains_assumed_design=True,
        design_issues=[dict(asset_id="段2", message="缺少设计高程，无法生成设计线")],
        design_series=[dict(source_label="地形与用户埋深生成")])
    target = tmp_path / "测试与缺项.dxf"
    audit = save_centerline_profile_dxf(profile, target)
    doc = ezdxf.readfile(target)
    texts = [entity.dxf.text for entity in doc.modelspace().query("TEXT")]
    assert any(value.startswith("试算草稿 ") for value in texts)
    assert not any(term in value for value in texts for term in ("来源指纹", "设计缺项", "段2", "地形与用户埋深生成"))
    record = doc.rootdict.get("QX_CENTERLINE_PROFILE").get("PROFILE")
    saved = json.loads("".join(str(tag.value) for tag in record.tags if tag.code == 1))
    assert saved == profile
    assert audit["test_only"] and audit["design_issue_count"] == 1
    assert len(profile_line_runs(profile, "ground")) == 2
    assert profile_design_label(profile["points"][0]) == "设计渠底"


def test_overlapping_design_objects_keep_both_continuous_editable_lines(tmp_path):
    profile = profile_fixture()
    profile["points"] = []
    profile["missing_ranges"] = []
    profile["station_end"] = 2.
    for station in (0., 1., 2.):
        for asset, elevation in (("A", 100.), ("B", 110.)):
            profile["points"].append(dict(station=station, x=station, y=0.,
                ground_elevation=120., ground_run_id="g", design_elevation=elevation,
                design_reference="pipe_axis", design_label=asset,
                design_run_id=asset, asset_id=asset))
    runs = profile_line_runs(profile, "design")
    assert [[point["station"] for point in run] for run in runs] == [[0., 1., 2.], [0., 1., 2.]]
    target = tmp_path / "重叠设计.dxf"
    audit = save_centerline_profile_dxf(profile, target)
    assert audit["design_run_count"] == 2
    design = list(ezdxf.readfile(target).modelspace().query('LWPOLYLINE[layer=="轴线设计高程"]'))
    assert len(design) == 2 and all(len(entity) == 3 for entity in design)


@pytest.mark.parametrize("gap_kind", ["null", "absent"])
def test_overlapping_design_null_or_absent_series_does_not_bridge_gap(gap_kind):
    profile = profile_fixture()
    points = []
    for station in (0., 1., 2., 3., 4.):
        for asset, elevation in (("A", 100.), ("B", 110.)):
            if asset == "A" and station == 2. and gap_kind == "absent":
                continue
            points.append(dict(station=station, design_elevation=None if asset == "A" and station == 2. else elevation,
                design_reference="pipe_axis", design_label=asset,
                design_run_id=asset, asset_id=asset))
    profile["points"] = points
    runs = profile_line_runs(profile, "design")
    by_asset = {asset: [run for run in runs if run[0]["asset_id"] == asset] for asset in ("A", "B")}
    assert [[p["station"] for p in run] for run in by_asset["A"]] == [[0., 1.], [3., 4.]]
    assert [[p["station"] for p in run] for run in by_asset["B"]] == [[0., 1., 2., 3., 4.]]
