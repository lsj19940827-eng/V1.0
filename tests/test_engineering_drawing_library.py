"""The source evidence stays portable while the board exposes concise source views."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget

from 土石方计算.services import engineering_drawings as library


def _fixture_catalog(root):
    directory = root / "土石方计算/resources/engineering_drawings"
    directory.mkdir(parents=True)
    records = {"texts": [{"handle": "A1", "layout": "Model", "layer": "结构", "raw_text": "底板 C25"}],
               "layouts": {"布局1": {"texts": [{"handle": "B2", "layer": "说明", "raw_text": "原文第一行\n第二行%%c30", "type": "MTEXT"}]}}}
    (directory / "texts.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf8")
    drawing = {"drawing_id": "fixture", "title": "真实图纸", "file_name": "真实图纸.dxf", "sha256": "a" * 64,
               "summary": "只查依据", "structure_types": ["暗涵"], "review_status": "待绑定",
               "facts": [{"label": "倒角", "value": 30, "unit": "cm", "source_handles": ["B2"]}],
               "issues": ["范围尚未绑定"], "source_refs": [], "evidence_files": ["texts.json"]}
    catalog = directory / "catalog.json"
    catalog.write_text(json.dumps({"schema": library.CATALOG_SCHEMA, "status": library.CATALOG_STATUS,
                                   "drawings": [drawing]}, ensure_ascii=False), encoding="utf8")
    (directory / "fixture.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="500" height="300"><rect x="50" y="50" width="400" height="200" fill="none" stroke="black"/></svg>', encoding="utf8")
    scheme = {"scheme_id": "fixture", "title": "矩形暗涵标准构造", "structure_group": "矩形暗涵",
              "section_types": ["rectangular_culvert"], "drawing_id": "fixture", "source_sha256": "a" * 64,
              "source_preview": "fixture.svg", "source_bounds": [0, 0, 500, 300], "source_layout": "Model",
              "source_handles": ["A1"], "description": "底板与倒角采用原图构造；净尺寸跟随当前工程。", "fields": {}}
    (directory / "section_schemes.json").write_text(json.dumps({"schema": "engineering_section_schemes_1.0", "schemes": [scheme]}, ensure_ascii=False), encoding="utf8")
    return catalog, drawing


def test_bundled_library_lists_current_drawings_and_preserves_archived_evidence():
    catalog = Path(__file__).resolve().parents[1] / "土石方计算/resources/engineering_drawings/catalog.json"
    active_drawings = library.list_drawings(catalog)
    assert len(active_drawings) == 4
    assert all("塘泥湾" not in drawing["title"] + drawing["file_name"] for drawing in active_drawings)
    drawings = library.load_catalog(catalog, include_archived=True)["drawings"]
    expected = ("亭子口", "左干渠", "马鹏", "石河", "塘泥湾")
    for name in expected:
        matches = [drawing for drawing in drawings if name in drawing["title"] + drawing.get("file_name", "")]
        assert len(matches) == 1, name
        drawing = matches[0]
        assert len(drawing["sha256"]) == 64
        warnings = []
        records = library.load_evidence_texts(drawing, catalog, warnings=warnings)
        assert not warnings, warnings
        assert records and all("raw_text" in row and "_evidence_file" in row for row in records)
        expected_count = 0
        for reference in drawing["evidence_files"]:
            evidence = json.loads((catalog.parent / reference).read_text(encoding="utf8"))
            expected_count += len(evidence["texts"])
            if not evidence.get("text_index_includes_dimensions"):
                expected_count += len(evidence.get("dimensions", []))
        assert len(records) == expected_count
        if name == "塘泥湾":
            layout_records = [row for row in records if str(row.get("layout", "")).lower() not in ("model", "模型", "未标明布局")]
            assert len(layout_records) >= 801


def test_loader_preserves_original_multiline_layout_text_and_rejects_missing_evidence(tmp_path):
    catalog, drawing = _fixture_catalog(tmp_path)
    records = library.load_evidence_texts(drawing, catalog)
    assert len(records) == 2
    assert records[1]["layout"] == "布局1"
    assert records[1]["handle"] == "B2"
    assert records[1]["raw_text"] == "原文第一行\n第二行%%c30"
    changed = deepcopy(drawing)
    changed["evidence_files"].append("missing.json")
    warnings = []
    assert library.load_evidence_texts(changed, catalog, warnings=warnings) == records
    assert len(warnings) == 1 and "missing.json" in warnings[0]


def test_frozen_library_and_workbench_object_open_readonly_source(tmp_path, monkeypatch):
    catalog, _ = _fixture_catalog(tmp_path)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert library.catalog_path() == catalog
    from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel, serialize_inputs
    from test_section_workbench_ui import inputs

    app = QApplication.instance() or QApplication([])
    before = catalog.read_bytes()
    browser = ConstructionSectionWorkspace()
    try:
        assert "未加载工程" in browser.asset_range.text()
        browser.view_mode.setCurrentIndex(browser.view_mode.findData("source"))
        browser._start_preview()
        assert browser.preview.source_path.endswith("fixture.svg")
        assert not browser.apply_button.isEnabled() and not browser.has_changes
    finally:
        browser.close()
    panel = SectionWorkbenchPanel()
    try:
        panel._inputs = inputs()
        item = panel._inputs["networks"][0]["assets"][0]
        item.update(kind="culvert", section_type="rectangular_culvert", name="试验暗涵")
        panel._refresh_assets()
        original = serialize_inputs(panel._inputs)
        panel.show()
        panel.section_page_button.click()
        app.processEvents()
        tree = panel.preparation_tree
        child = panel._preparation_items[("N", "A")]
        assert child.text(0) == "试验暗涵"
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(child).center())
        app.processEvents()
        dialog = panel._section_workspace
        assert dialog.isVisible() and dialog.drawing_list.count() == 1
        assert not dialog.findChildren(QTabWidget)
        assert dialog.structure_choice.currentText() == "矩形暗涵"
        dialog.view_mode.setCurrentIndex(dialog.view_mode.findData("source"))
        dialog._start_preview()
        assert dialog.preview.source_path.endswith("fixture.svg")
        assert "底板与倒角" in dialog.description.text()
        assert not dialog.has_changes
        assert serialize_inputs(panel._inputs) == original and panel._result is None and not panel._valid
        assert catalog.read_bytes() == before
    finally:
        panel.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()
