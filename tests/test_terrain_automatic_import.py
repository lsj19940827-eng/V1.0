"""验证自动高程筛查进入真实导入资源，并随工程携带可复核记录。"""
import hashlib
import json
from pathlib import Path
import os
import time

import ezdxf

from 土石方计算.io.terrain_preprocessor import prepare_terrain_source
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources, restore_project_resources


def test_dwg_reader_loads_helper_in_isolated_profile_without_lowering_security(tmp_path, monkeypatch):
    from 土石方计算.io import terrain_preprocessor as module
    sdk = tmp_path / "AutoCAD"
    sdk.mkdir()
    core = sdk / "accoreconsole.exe"
    core.write_bytes(b"fixture")
    (sdk / "Drawing1.dwg").write_bytes(b"template")
    source = tmp_path / "source.dwg"
    source.write_bytes(b"source")
    work = tmp_path / "work"
    work.mkdir()
    calls = []

    def run(arguments, **options):
        calls.append((arguments, options))
        if Path(arguments[0]) == core:
            config = json.loads(Path(options["env"]["QX_TERRAIN_FILTER_CONFIG"]).read_text(encoding="utf-8"))
            Path(config["output"]).write_bytes(b"filtered")
            Path(config["report"]).write_text(json.dumps({"passed": True}), encoding="utf-8")
        return 0

    monkeypatch.setattr(module, "_run", run)
    result = module._filter_dwg(source, work / "out.dxf", work / "points.jsonl", work, None, core)
    assert result["passed"]
    command, options = calls[1]
    index = command.index("/isolate")
    assert str(command[index + 1]).startswith("QxTerrain")
    assert Path(command[index + 2]).parent == work
    assert options["env"]["QX_TERRAIN_HELPER_DIR"] == str(work.resolve())
    script = (work / "run.scr").read_text(encoding="ascii")
    assert '"TRUSTEDPATHS"' in script
    assert "SECURELOAD" not in script


def test_preprocessing_keeps_original_and_filters_whole_bad_contour(tmp_path):
    doc = ezdxf.new("R2013")
    doc.blocks.new("GC")
    for y in range(11):
        for x in range(11):
            doc.modelspace().add_blockref("GC", (x * 10, y * 10, 450 + x + 2 * y),
                                         dxfattribs={"layer": "GCD"})
    bad = doc.modelspace().add_lwpolyline([(20 + x, 45) for x in range(61)],
                                         dxfattribs={"layer": "SQX", "elevation": 0})
    doc.modelspace().add_lwpolyline([(20 + x, 40) for x in range(61)],
                                   dxfattribs={"layer": "JQX", "elevation": 460})
    source = tmp_path / "原图.dxf"
    doc.saveas(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    prepared = prepare_terrain_source(source, tmp_path / "prepared")
    report = prepared["report"]
    quality = report["quality_filter"]
    assert quality["removed_point_count"] == 0
    assert quality["removed_contour_count"] == 1
    assert quality["removed_vertex_count"] == 61
    raw = [json.loads(row) for row in Path(report["raw_native_sources_path"]).read_text().splitlines()]
    clean = [json.loads(row) for row in Path(report["native_sources_path"]).read_text().splitlines()]
    assert raw[-1]["point_count"] == 243
    assert clean[-1]["point_count"] == 182
    assert any(row.get("source_handle") == bad.dxf.handle for row in raw)
    assert not any(row.get("source_handle") == bad.dxf.handle for row in clean)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    assert quality["removed_entities"][0]["source_handle"] == bad.dxf.handle
    assert hashlib.sha256(Path(report["quality_report_path"]).read_bytes()).hexdigest() == report["quality_report_sha256"]


def test_quality_resources_survive_save_and_move(tmp_path, monkeypatch):
    source_dir = tmp_path / "session"
    source_dir.mkdir()
    evidence = {}
    for field, suffix in (("native_sources", ".jsonl"), ("raw_native_sources", ".jsonl"), ("quality_report", ".json")):
        path = source_dir / (field + suffix)
        path.write_text(field, encoding="utf-8")
        evidence[field + "_path"] = str(path)
        evidence[field + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    data = {"earthwork_panel": {"project_id": "quality-resource-test", "terrain": {"source_preprocessing": evidence}}}
    project = tmp_path / "project.qxproj"
    saved = prepare_project_resources(data, project)
    assert len(saved["earthwork_panel"]["relative_resource_paths"]) == 3
    for path in source_dir.iterdir():
        path.unlink()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "new-user-cache"))
    restored = restore_project_resources(saved, project)
    actual = restored["earthwork_panel"]["terrain"]["source_preprocessing"]
    for field in ("native_sources", "raw_native_sources", "quality_report"):
        assert Path(actual[field + "_path"]).read_text(encoding="utf-8") == field


def test_actual_import_ui_sends_automatic_range_and_complete_quality_sources(tmp_path, monkeypatch):
    """实际界面后台前处理和工作区组包，只在最终 Rhino 消息队列截取载荷。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from app_渠系计算前端.earthwork import panel as panel_module
    from 土石方计算.services.workspace import EarthworkWorkspace

    doc = ezdxf.new("R2013")
    doc.blocks.new("GC")
    for y in range(9):
        for x in range(9):
            doc.modelspace().add_blockref("GC", (x * 10, y * 10, 450 + x + 2 * y),
                                         dxfattribs={"layer": "GCD"})
    wrong = doc.modelspace().add_lwpolyline([(20 + x, 35) for x in range(41)],
                                           dxfattribs={"layer": "SQX", "elevation": 0})
    source = tmp_path / "原始测量资料.dxf"
    doc.saveas(source)
    original_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    app = QApplication.instance() or QApplication([])
    panel = panel_module.EarthworkPanel(workspace_factory=lambda data=None: EarthworkWorkspace(
        data=data, resource_root=tmp_path / "工作区"))
    requests = []
    monkeypatch.setattr(panel.workspace.bridge, "enqueue", lambda kind, payload:
                        requests.append((kind, payload)))
    monkeypatch.setattr(panel_module.QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    try:
        panel.import_terrain()
        deadline = time.monotonic() + 10
        while panel.calculation_runner.isRunning() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not panel.calculation_runner.isRunning()
        assert len(requests) == 1
        kind, options = requests[0]
        assert kind == "terrain_import"
        assert options["automatic_boundary"] is True
        assert options["boundary_gap_factor"] == 4.0
        assert options["meshing_method"] == "meshpatch_points"
        # 已在源对象层面作过整线筛查，Native 不重复处理同一份已筛源。
        assert options["filter_elevation_outliers"] is False
        assert options["conflict_policy"] == "gcd_max"
        for prefix in ("native_sources", "raw_native_sources", "quality_report"):
            path = Path(options[prefix + "_path"])
            assert path.is_file()
            assert hashlib.sha256(path.read_bytes()).hexdigest() == options[prefix + "_sha256"]
        raw = [json.loads(row) for row in Path(options["raw_native_sources_path"]).read_text().splitlines()]
        cleaned = [json.loads(row) for row in Path(options["native_sources_path"]).read_text().splitlines()]
        quality = json.loads(Path(options["quality_report_path"]).read_text(encoding="utf-8"))
        assert raw[-1]["point_count"] == 122
        assert raw[-1]["entity_count"] == 82
        assert cleaned[-1]["point_count"] == 81
        assert cleaned[-1]["entity_count"] == 81
        assert quality["input_sha256"] == options["raw_native_sources_sha256"]
        assert quality["output_sha256"] == options["native_sources_sha256"]
        assert quality["removed_contour_count"] == 1
        assert quality["removed_vertex_count"] == 41
        assert quality["removed_entities"][0]["source_handle"] == wrong.dxf.handle
        assert [row for row in raw if row.get("kind") == "point"] == cleaned[1:-1]
        assert hashlib.sha256(source.read_bytes()).hexdigest() == original_sha
        assert options["source_path"] != str(source)
    finally:
        panel.shutdown()
        assert panel.calculation_runner.wait(3000)
        panel.deleteLater()
        app.processEvents()

