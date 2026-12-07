"""User-visible board behavior on real range slicing, isolated from terrain IO."""
from copy import deepcopy
import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget, QDialog, QTableWidget, QTableWidgetItem, QDialogButtonBox
from shapely.geometry import box, mapping

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from app_渠系计算前端.earthwork.section_scheme_view import SectionSchemeView
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.section_scheme_bindings import apply_section_scheme


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _inputs():
    from 土石方计算.services.special_pipe_materials import list_special_material_groups, set_special_material_mode
    inputs = {"networks": [{"network_id": "route", "name": "测试线路", "station_prefix": "K",
        "assets": [{"asset_id": "pipe", "name": "连续管道", "section_type": "circular_culvert",
            "kind": "pipe", "station_start": 0., "station_end": 300.,
            "section": {"inner_diameter": 1.5, "wall_thickness": .1},
            "construction": {"bedding_thickness": .1, "installation_mode": "buried"},
            "design_profile": normalize_design_profile([
                {"station": 0., "elevation": 10.}, {"station": 300., "elevation": 13.}])}]}]}
    group, = list_special_material_groups(inputs)
    return set_special_material_mode(inputs, group["group_id"], "station")


def _scheme(name="general", title="一般埋设", thickness=.1):
    return {"scheme_id": name, "title": title, "structure_group": "有压管道",
        "section_types": ["circular_culvert"], "condition": name, "drawing_id": "fixture",
        "source_sha256": "a" * 64, "source_preview": "source.svg", "source_layout": "Model",
        "source_bounds": [0, 0, 400, 220], "source_handles": ["ABC"],
        "description": "按当前区段的管床构造计量；净内径采用当前工程值。",
        "fields": {"construction.bedding_thickness": thickness}}


def _section(station=150.):
    outer, inner = box(-1, 10, 1, 12), box(-.8, 10.2, .8, 11.8)
    return {"station": station, "design_elevation": 10.2, "ground_points": [[-6, 13], [0, 13.5], [6, 12.7]],
        "terrain_case": {"code": "cut", "label": "全挖", "source": "actual_terrain"},
        "roles": {"excavation": {"geometry": mapping(box(-3, 10, 3, 13.5).difference(outer))}},
        "structure_geometry": {"outer": mapping(outer), "net_void": mapping(inner),
            "materials": {"concrete": mapping(outer.difference(inner))}}, "construction_geometry": {}}


@pytest.fixture
def board(app, tmp_path, monkeypatch):
    from 土石方计算.services import section_scheme_catalog
    import app_渠系计算前端.earthwork.engineering_drawings_dialog as module
    schemes = [_scheme(), _scheme("paddy", "水田管床", .2), _scheme("road", "道路穿越", .3)]
    load_catalog = section_scheme_catalog.load_section_schemes
    monkeypatch.setattr(section_scheme_catalog, "load_section_schemes",
                        lambda path=None: deepcopy(schemes) if path == tmp_path / "section_schemes.json" else load_catalog(path))
    monkeypatch.setattr(module, "list_drawings", lambda path: [{"drawing_id": "fixture", "title": "测试原图"}])
    (tmp_path / "source.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="220"><rect x="30" y="30" width="300" height="160" stroke="black" fill="none"/></svg>', encoding="utf8")
    original = _inputs()
    dialog = workspace_with_history(inputs=original, library_path=tmp_path / "catalog.json",
                                      preview_callback=lambda data, asset, station, side="right", token=None: _section(station))
    dialog._test_original = original
    dialog.show()
    app.processEvents()
    yield dialog
    dialog.close()
    dialog.runner.wait(3000)
    dialog.deleteLater()
    app.processEvents()


def _choose_range(dialog, row, start, end):
    dialog.scheme_list.setCurrentRow(row)
    dialog.start_edit.setText(str(start))
    dialog.end_edit.setText(str(end))


def test_candidates_do_not_apply_and_legacy_tabs_are_absent(board):
    initial = deepcopy(board.updated_inputs)
    assert not board.findChildren(QTabWidget)
    assert not board._preview_candidate
    board.scheme_list.setCurrentRow(2)
    assert board._preview_candidate and "道路穿越" in board.description.text() + board.impact.text()
    assert board.updated_inputs == initial and board._test_original == initial
    assert not board.has_changes
    assert "地形自动" in board.terrain_hint.text()


def test_station_guidance_and_subrange_apply_preserves_ends_and_undo(board):
    original = deepcopy(board.updated_inputs)
    _choose_range(board, 2, "180米", "K0+220")
    assert board.start_hint.text() == "K0+180.000"
    assert board.end_hint.text() == "K0+220.000"
    assert 180 <= board._parse(board.station_edit.text()) <= 220
    assert "40 m" in board.length_hint.text()
    assert "K0+180" in board.impact.text() and board.apply_button.isEnabled()
    before_dialogs = set(board.findChildren(QDialog))
    QTest.mouseClick(board.impact_button, Qt.LeftButton)
    assert board.impact_details.isVisible() and board.impact_details.rowCount() > 0
    assert board.impact_details.horizontalHeaderItem(3).text() == "应用后"
    assert set(board.findChildren(QDialog)) == before_dialogs
    QTest.mouseClick(board.impact_button, Qt.LeftButton)
    assert board.impact_details.isHidden()
    QTest.mouseClick(board.apply_button, Qt.LeftButton)
    parts = board.updated_inputs["networks"][0]["assets"]
    assert [(p["station_start"], p["station_end"]) for p in parts] == [(0,180),(180,220),(220,300)]
    assert [p["construction"]["bedding_thickness"] for p in parts] == [.1,.3,.1]
    assert board.has_changes and board._test_original == original
    board._select_range(1)
    assert board.start_edit.text() == "K0+180.000" and board.end_edit.text() == "K0+220.000"
    assert board.scheme_list.currentItem().text() == "道路穿越"
    assert not board._preview_candidate
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(original) and not board.has_changes


@pytest.mark.parametrize("start,end,fragment", [("180", "180", "终点必须大于"), ("220", "180", "终点必须大于"),
    ("-1", "20", "超出"), ("0", "301", "超出"), ("abc", "220", "请输入米数")])
def test_inline_range_errors_block_application(board, start, end, fragment):
    _choose_range(board, 2, start, end)
    assert not board.apply_button.isEnabled()
    assert fragment in board.impact.text()
    assert not board.has_changes


def test_local_station_sets_explicit_range_and_boundary_side(board):
    _choose_range(board, 2, 180, 220)
    board._apply()
    board.station_edit.setText("190")
    board._locate_station()
    assert board.start_edit.text() == "K0+180.000" and board.end_edit.text() == "K0+220.000"
    assert board.station_edit.text() == "190"
    board.station_edit.setText("180")
    board.side_choice.setCurrentIndex(0)
    assert board._current_part()["station_start"] == 180
    board.side_choice.setCurrentIndex(1)
    assert board._current_part()["station_end"] == 180


def test_batch_selection_only_changes_checked_ranges_and_is_one_undo(board):
    _choose_range(board, 1, 120, 180)
    board._apply()
    previous = deepcopy(board.updated_inputs)
    board.scheme_list.setCurrentRow(2)
    board.batch_check.setChecked(True)
    board.ranges_table.item(0, 0).setCheckState(Qt.Checked)
    board.ranges_table.item(2, 0).setCheckState(Qt.Checked)
    assert "2 段" in board.length_hint.text()
    board._apply()
    parts = board.updated_inputs["networks"][0]["assets"]
    assert [p["construction"]["bedding_thickness"] for p in parts] == [.3,.2,.3]
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(previous) and board.has_changes


def test_explicit_net_override_and_restore_follow_source(board):
    _choose_range(board, 2, 180, 220)
    edit = board._parameter_edits["section.inner_diameter"]
    assert not edit.isEnabled()
    board.net_override.setChecked(True)
    edit.setText("2.0")
    board._parameter_changed("section.inner_diameter")
    board._apply()
    board._select_range(1)
    assert board._parameter_edits["section.inner_diameter"].text() == "2"
    board._restore_net()
    assert board._parameter_edits["section.inner_diameter"].text() == "1.5"
    board._apply()
    parts = board.updated_inputs["networks"][0]["assets"]
    assert all(p["section"]["inner_diameter"] == 1.5 for p in parts)


def test_vector_views_use_source_svg_and_actual_geometry_and_measured_labels(board, app):
    board.view_mode.setCurrentIndex(board.view_mode.findData("source"))
    assert board.preview.source_path.endswith("source.svg")
    assert board.preview._renderer is not None
    board.preview.set_section(_section())
    labels = [item.text() for item in board.preview.scene().items() if hasattr(item, "text")]
    assert any("净宽 1.600" in label for label in labels)
    assert any("净高 1.600" in label for label in labels)
    assert any("10.200" in label for label in labels)
    scale = board.preview.transform().m11()
    board.preview.zoom(2)
    assert board.preview.transform().m11() == pytest.approx(scale * 2)
    board.preview.fit_to_window()
    assert board.preview._auto_fit


def test_missing_profile_uses_guided_coordinate_table_not_json(board, monkeypatch):
    board._visible_schemes[2]["required_fields"] = ["section.retaining_wall_profile"]
    _choose_range(board, 2, 180, 220)
    assert not board.apply_button.isEnabled()
    assert "挡墙断面轮廓" in board.impact.text()
    def edit(dialog):
        table = dialog.findChild(QTableWidget)
        assert table.columnCount() == 2
        table.setRowCount(4)
        for row, point in enumerate(((2,-1),(4,-1),(4,2),(3.5,2))):
            for column, value in enumerate(point):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        return QDialog.Accepted
    monkeypatch.setattr(QDialog, "exec", edit)
    board._edit_profile("section.retaining_wall_profile")
    profile = board._overrides["section.retaining_wall_profile"]
    assert profile["reference"] == "inner_invert"
    assert len(profile["points"]) == 4 and profile["material"] == "masonry"
    assert board.apply_button.isEnabled()


def test_stepped_floor_uses_an_open_coordinate_path_with_foundation_datum(board, monkeypatch):
    board._visible_schemes[2]["required_fields"] = ["construction.floor_steps"]
    _choose_range(board, 2, 180, 220)
    def edit(dialog):
        table = dialog.findChild(QTableWidget)
        table.setRowCount(4)
        for row, point in enumerate(((-2,0),(0,0),(0,-.5),(2,-.5))):
            for column, value in enumerate(point):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        return QDialog.Accepted
    monkeypatch.setattr(QDialog,"exec",edit)
    board._edit_profile("construction.floor_steps")
    profile=board._overrides["construction.floor_steps"]
    assert profile["reference"] == "foundation_bottom"
    assert profile["points"][-1] != profile["points"][0]


def test_discrete_foundation_editor_has_chainage_and_four_sided_excavation(board, monkeypatch):
    board._visible_schemes[2]["required_fields"] = ["section.discrete_components"]
    _choose_range(board,2,180,220)
    def edit(dialog):
        table,construction=dialog.findChildren(QTableWidget)
        table.item(0,0).setText("1号基础")
        for column,value in ((4,"K0+185"),(5,"190m"),(6,"0"),(7,"2.0"),(8,"8.0"),(9,"10.0")):
            table.item(0,column).setText(value)
        table.cellWidget(0,10).setChecked(True)
        for row in range(4):
            construction.setItem(row,1,QTableWidgetItem("0.5"))
            construction.setItem(row,2,QTableWidgetItem("1.0"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        return dialog.result()
    monkeypatch.setattr(QDialog,"exec",edit)
    board._edit_discrete_components()
    item=board._overrides["section.discrete_components"][0]
    assert item["station_start"] == 185 and item["station_end"] == 190
    assert item["excavate"]
    assert all(item["construction"]["working_space_"+side] == .5 for side in ("left","right","front","back"))
    assert all(item["construction"]["excavation_slope_"+side] == 1. for side in ("left","right","front","back"))


def test_existing_binding_views_its_saved_scheme_even_if_library_changes(board):
    _choose_range(board,2,180,220)
    board._apply()
    for scheme in board.schemes:
        if scheme["scheme_id"] == "road":
            scheme["fields"]["construction.bedding_thickness"] = .7
            scheme["description"] = "新版构造"
    board._select_range(1)
    assert board._scheme()["fields"]["construction.bedding_thickness"] == .3
    assert "新版构造" not in board.description.text()
    board._activate_inline_scheme(None)  # Select the current catalog entry to preview its new parameters.
    assert board._scheme()["fields"]["construction.bedding_thickness"] == .7
    assert board.updated_inputs["networks"][0]["assets"][1]["construction"]["bedding_thickness"] == .3
    board._apply()
    assert board.updated_inputs["networks"][0]["assets"][1]["construction"]["bedding_thickness"] == .7


def test_siphon_board_offers_only_tzk_and_leaves_historical_section_intact(app):
    inputs = _inputs()
    part = inputs["networks"][0]["assets"][0]
    saved = dict(_scheme("tangniwan_anchor", "塘泥湾 5—5镇墩", .27), drawing_id="pipe",
                 section_types=["circular_siphon"], structure_group="镇墩与基础")
    part.update(section_type="circular_siphon", kind="siphon", section_scheme_id=saved["scheme_id"],
                section_scheme_binding={"scheme_id": saved["scheme_id"], "scheme_snapshot": saved})
    part["construction"]["bedding_thickness"] = .27
    dialog = workspace_with_history(inputs=inputs, prepare_defaults=False)
    try:
        assert [dialog.structure_choice.itemText(i) for i in range(dialog.structure_choice.count())] == ["倒虹管"]
        assert [s["scheme_id"] for s in dialog._visible_schemes] == ["tzk_siphon_" + letter for letter in "abcde"]
        assert dialog._scheme() is None
        dialog._show_source()
        assert dialog.preview.source_path is None
        assert dialog.ranges_table.item(0, 3).text() == "工程已保存的构造"
        assert not dialog.restore_workspace_state(dict(dialog.export_workspace_state(), scheme_id=saved["scheme_id"],
                                                       structure_group=saved["structure_group"]))
        dialog.scheme_list.setCurrentRow(3)
        dialog._record = {"terrain_case": {"source_preview": saved["source_preview"]}}
        dialog._show_source()
        assert dialog.preview.source_path.endswith("tzk_siphon_d.svg")
        assert dialog.updated_inputs == inputs
    finally:
        dialog.close()
        dialog.runner.wait(3000)
        dialog.deleteLater()
        app.processEvents()


def test_source_review_cannot_be_implicitly_confirmed_by_selecting_candidate(board):
    board._visible_schemes[2]["source_review_required"] = "原图存在待核标记"
    board._visible_schemes[2]["required_fields"] = ["section.source_review_confirmed"]
    _choose_range(board,2,180,220)
    assert not board.source_review.isHidden() and not board.source_review.isChecked()
    assert not board.apply_button.isEnabled()
    board.source_review.setChecked(True)
    assert board._overrides["section.source_review_confirmed"] is True
    assert board.apply_button.isEnabled()


def test_new_station_preview_discards_slow_old_callback(board, app):
    calls = []
    def slow(data, asset, station, side="right", token=None):
        calls.append(station)
        time.sleep(.06)
        return _section(station)
    board._preview_callback = slow
    board._debounce.stop()
    board._start_preview()
    for _ in range(10):
        if calls:
            break
        QTest.qWait(5)
    board.station_edit.setText("240")
    board._station_changed()
    for _ in range(60):
        app.processEvents()
        QTest.qWait(20)
        if board._record and board._record["station"] == 240:
            break
    assert board._record["station"] == 240
    assert board.preview.section_record["station"] == 240
    assert calls[0] == 150 and calls[-1] == 240
    board.station_edit.setText("不完整桩号")
    board._start_preview()
    assert board.preview.section_record["station"] == 240
    assert "上次有效" in board.preview.frame_notice.text() and not board.preview.frame_notice.isHidden()
    assert "已完成" in board.progress.text()
