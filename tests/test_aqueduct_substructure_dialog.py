"""逐墩编辑、图表联动和工作台保留的历史记录。"""
from copy import deepcopy
from itertools import combinations
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont, QFontDatabase, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
from app_渠系计算前端.earthwork.aqueduct_substructure_view import AqueductSubstructureView
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from tests.test_aqueduct_body_support_sync import bridge
from 土石方计算.models.terrain import TINModel
import numpy as np
from tests.test_aqueduct_frame_generation import asset,alignment,terrain
from tests.test_aqueduct_parametric_workbench import measured_route
from 土石方计算.services.aqueduct_body_supports import body_support_interfaces, body_support_stations


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _set_preset(dialog,row,key):
    choice = dialog.table.cellWidget(row,2)
    choice.setCurrentIndex(choice.findData(key))


def test_copy_substructure_reuses_rules_and_keeps_target_pier_overrides(app):
    from app_渠系计算前端.earthwork.aqueduct_substructure_copy import preview_substructure
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
    from 土石方计算.services.aqueduct_frames import frame_sources_changed
    tin = TINModel(np.array([[-80.,-80.,2.],[120.,-80.,2.],[120.,80.,2.],[-80.,80.,2.]]),
                   np.array([[0,1,2],[0,2,3]]))
    line = alignment()
    editor = AqueductSubstructureDialog(asset(),tin,alignment=line)
    editor.apply()
    source = editor.asset
    target = deepcopy(source)
    target["asset_id"] = "target"
    target["section"]["aqueduct_frame_layout"]["layout_id"] = "target-layout"
    own = target["section"]["aqueduct_frame_layout"]
    own["piers"][1]["label"] = "保留手工墩号"
    own["piers"][1]["overrides"]["geology"] = {"overburden_thickness_m":3.}
    source["section"]["aqueduct_frame_layout"]["geology"]["overburden_thickness_m"] = 2.5
    before = deepcopy(target)
    copied = preview_substructure(source,target,tin,line)
    layout = copied["section"]["aqueduct_frame_layout"]
    assert layout["layout_id"]=="target-layout" and layout["geology"]["overburden_thickness_m"]==2.5
    assert layout["piers"][1]["label"]=="保留手工墩号"
    assert layout["piers"][1]["overrides"]["geology"]=={"overburden_thickness_m":3.}
    assert target == before and not frame_sources_changed(copied,alignment=line)
    copied["profile_points"][0]["elevation"] += .1
    result = preparation_snapshot({"networks":[{"network_id":"n","alignment":line.to_dict(),"assets":[copied]}]},terrain=tin)
    assert any(task.action=="aqueduct_frames" and "设计纵断面" in task.message for task in result.tasks)
    from app_渠系计算前端.earthwork.aqueduct_scope import aqueduct_overview
    assert aqueduct_overview(copied,issues=result.tasks)[2] == "排架待刷新"
    inputs = {"networks":[dict(network_id=key,alignment=line.to_dict(),assets=[deepcopy(copied)]) for key in ("n","other")]}
    workspace = workspace_with_history(inputs=inputs,terrain=tin)
    workspace.use_workbench_navigation()
    assert workspace.selected_route_id() == "n"
    workspace._refresh_all_stale_frames()
    refreshed, untouched = (network["assets"][0] for network in workspace.updated_inputs["networks"])
    assert not frame_sources_changed(refreshed,alignment=line)
    assert frame_sources_changed(untouched,alignment=line)
    workspace.close()
    workspace.runner.wait(3000)


def test_one_pier_failure_preserves_other_pit_estimates(app, monkeypatch):
    from app_渠系计算前端.earthwork import aqueduct_pit_preview as preview
    ground = TINModel(np.array([[-80.,-80.,2.],[120.,-80.,2.],[120.,80.,2.],[-80.,80.,2.]]),
                      np.array([[0,1,2],[0,2,3]]))
    line = alignment()
    editor = AqueductSubstructureDialog(asset(),ground,alignment=line)
    editor.apply()
    owner = editor.asset
    piers = owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
    broken = piers[1]["pier_id"]
    original = preview.substructure_pits
    def fail_one(*args, pier_records, **kwargs):
        if pier_records[0]["pier_id"] == broken:
            raise ValueError("当前墩开挖范围超出地形")
        return original(*args,pier_records=pier_records,**kwargs)
    monkeypatch.setattr(preview,"substructure_pits",fail_one)
    results = preview.estimate_pits(owner,ground,line,lambda:False)
    assert results[broken]["error"] == "当前墩开挖范围超出地形"
    good = [result for key,result in results.items() if key != broken]
    assert all("error" not in result for result in good) and sum(r["cut"] for r in good) > 0


def test_rows_link_to_drawing_dimensions_and_soft_warnings(app,monkeypatch):
    monkeypatch.setattr("app_渠系计算前端.earthwork.aqueduct_widgets.confirm_aqueduct_change", lambda *_: True)
    source = asset()
    original = deepcopy(source)
    ground = TINModel(np.array([[-30.,-45.,-8.],[75.,-45.,-8.],[75.,45.,-8.],[-30.,45.,-8.]]),
                      np.array([[0,1,2],[0,2,3]]))
    dlg = AqueductSubstructureDialog(source,ground,alignment=alignment())
    try:
        dlg.stations_edit.setPlainText("110, 130")
        assert dlg.preview() is not None
        dlg.reference_button.trigger()
        assert dlg.ok.isEnabled(),dlg.status_label.text()
        _set_preset(dlg,0,"YDS_DP_PILE")
        dlg.table.item(0,5).setText("18.1")
        dlg.table.item(0,7).setText("4")
        dlg.table.item(0,8).setText("13")
        assert dlg.ok.isEnabled(),dlg.status_label.text()
        record = dlg._rows[0]
        assert record["beam_tiers"]==4 and record["rule_beam_tiers"]==6
        assert record["pile_length_m"]==13 and record["warnings"]
        assert dlg.table.item(0,11).toolTip()
        dlg.show()
        app.processEvents()
        dlg.views.setCurrentIndex(1)
        dlg.view.grab()
        path = next(path for k,path in reversed(dlg.view.hits) if k=="frame_height_m")
        QTest.mouseClick(dlg.view,Qt.LeftButton,pos=path.boundingRect().center().toPoint())
        assert dlg._param_edits["frame_height_m"].hasFocus()
        dlg.views.setCurrentIndex(0)
        app.processEvents()
        dlg.view.grab()
        _,px=dlg.view._profile_hits[1]
        QTest.mouseClick(dlg.view,Qt.LeftButton,pos=QPoint(round(px),55))
        assert dlg.table.currentRow()==1 and dlg.view.selected==1
        dlg.table.selectRow(0)
        dlg.advice_button.click()
        assert dlg._rows[0]["beam_tiers"]==6
        assert dlg._rows[0]["pile_length_m"]==13
        dlg.reject()
        assert source==original and dlg.asset==original
    finally:
        dlg.close()


def test_scoped_dimensions_save_and_reopen_with_updated_grades_and_bedding(app):
    source = asset()
    dlg = AqueductSubstructureDialog(source,terrain(),alignment=alignment())
    try:
        dlg.stations_edit.setPlainText("110,120,130")
        dlg.reference_button.trigger()
        for i,k in enumerate(("YDS_S1_SPREAD","YDS_S1_SPREAD","YDS_S2_SPREAD")):
            _set_preset(dlg,i,k)
        dlg.table.selectRow(0)
        dlg.scope.setCurrentIndex(1)
        dlg._param_edits["foundation.bedding_thickness"].setText(".15")
        dlg._param_edits["foundation.bedding_grade"].setText("C20F50")
        dlg.preview()
        assert [r["bedding_thickness"] for r in dlg._rows]==[.15,.15,.1]
        dlg.scope.setCurrentIndex(0)
        dlg._param_edits["foundation.bedding_extension"].setText(".2")
        dlg.apply()
        assert dlg.result()==QDialog.Accepted,dlg.status_label.text()
        loaded = AqueductSubstructureDialog(dlg.asset,terrain(),alignment=alignment())
        try:
            assert isinstance(loaded,AqueductSubstructureDialog)
            assert loaded._param_edits["foundation.bedding_grade"].text()=="C20F50"
            assert [p["preset"]["foundation"]["bedding_extension"] for p in loaded._rows]==[.2,0.,0.]
        finally:
            loaded.close()
    finally:
        dlg.close()


def test_one_step_sync_uses_actual_end_faces_and_retains_independent_overrides(app):
    source = bridge()
    route = measured_route(100.,153.)
    ground = TINModel(np.array([[-10.,-20.,6.],[65.,-20.,6.],[65.,20.,6.],[-10.,20.,6.]]),
                      np.array([[0,1,2],[0,2,3]]))
    dlg = AqueductSubstructureDialog(source,ground,alignment=route)
    try:
        assert body_support_stations(source,include_ends=True)==[100.,115.,130.,145.,153.]
        dlg.reference_button.trigger()
        dlg.body_stations_button.click()
        assert dlg.ok.isEnabled(),dlg.status_label.text()
        assert dlg._cfg["stations"]==[100.,115.,130.,145.,153.]
        assert dlg._rows[0]["preset_id"]==dlg._rows[-1]["preset_id"]=="YDS_END_BASE"
        actual = body_support_interfaces(source)["start"]
        assert dlg._rows[1]["top_interface"]["invert_to_rib_bottom_m"]==pytest.approx(actual["invert_to_rib_bottom_m"])
        assert dlg._rows[1]["preset"]["frame"]["col_spacing_y"]==pytest.approx(actual["col_spacing_y"])
        dlg.table.item(1,7).setText("1")
        dlg.include_ends.setChecked(False)
        dlg.body_stations_button.click()
        assert dlg._cfg["stations"]==[115.,130.,145.]
        assert dlg._rows[0]["beam_tiers"]==1
        assert not dlg.layout_values()["include_end_supports"]
    finally:
        dlg.close()


def test_workbench_creates_v2_and_undo_restores_unconfigured_part(app,monkeypatch):
    source=asset()
    route=alignment()
    board=workspace_with_history(inputs={"networks":[{"network_id":"n","assets":[source],
                                   "alignment":route.to_dict()}]},terrain=terrain())
    board.use_workbench_navigation()
    original=deepcopy(board.updated_inputs)
    try:
        board.channel_tabs.setCurrentIndex(1)
        def adopt(dlg):
            dlg.stations_edit.setPlainText("110,130")
            dlg.reference_button.trigger()
            dlg.apply()
            return dlg.result()
        monkeypatch.setattr(AqueductSubstructureDialog,"exec",adopt)
        board.frame_button.click()
        assert board._current_part()["section"]["aqueduct_frame_layout"]["schema_version"]==2
        assert "支承 2 处" in board.aqueduct_component_summary.text()
        assert "基坑坡比" in board.foundation_summary.text()
        undo_project(board)
        assert serialize_inputs(board.updated_inputs) == serialize_inputs(original)
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()


def test_q4_zones_custom_template_and_local_pit_override(app,monkeypatch):
    dlg = AqueductSubstructureDialog(asset(),terrain(),alignment=alignment())
    try:
        dlg.stations_edit.setPlainText("110,120")
        dlg.reference_button.trigger()
        dlg.q4_zones.setPlainText("K0+119 ～ K0+121")
        assert dlg.preview() is not None, dlg.status_label.text()
        assert [r["foundation_kind"] for r in dlg._rows]==["stepped_spread","pile_tie_beam"]
        dlg.table.selectRow(0)
        dlg._dimension("pit_defaults.rock_slope.left",.35)
        dlg._param_edits["frame.col_width_y"].setText("4")
        assert dlg.preview() is None and not dlg.ok.isEnabled()
        dlg._param_edits["frame.col_width_y"].setText(".38")
        assert dlg.preview() is not None, dlg.status_label.text()
        assert dlg._rows[0]["pit_defaults"]["rock_slope"]["left"]==.35
        assert dlg._rows[1]["pit_defaults"]["rock_slope"]["left"]==.5
        dlg.save_pier_preset("project","本工程小单排架")
        adopted = dlg.layout_values()
        key = adopted["piers"][0]["preset_id"]
        assert adopted["custom_presets"][key]["frame"]["col_width_y"]==.38
        assert dlg._rows[0]["preset"]["name"]=="本工程小单排架"
    finally:
        dlg.close()


def test_explicit_legacy_upgrade_commits_only_on_accept(app,monkeypatch):
    from tests.test_aqueduct_frame_generation import layout
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    old = generate_aqueduct_frames(asset(),terrain(),layout=layout(),alignment=alignment())
    before = deepcopy(old)
    dlg = AqueductSubstructureDialog(old, terrain(), alignment=alignment())
    try:
        assert dlg.layout_values()["stations"] == [110., 130.]
        dlg.reject()
        assert old == before
    finally:
        dlg.close()
    adopted = AqueductSubstructureDialog(old, terrain(), alignment=alignment())
    try:
        adopted._use_reference()
        adopted.apply()
        assert adopted.result() == QDialog.Accepted, adopted.status_label.text()
        new = adopted.asset["section"]["aqueduct_frame_layout"]
        assert new["schema_version"] == 2 and new["stations"] == [110., 130.]
        assert old == before
    finally:
        adopted.close()


def test_draft_tabs_batch_controls_and_elevation_source(app,monkeypatch):
    monkeypatch.setattr("app_渠系计算前端.earthwork.aqueduct_widgets.confirm_aqueduct_change", lambda *_: True)
    dlg = AqueductSubstructureDialog(asset(),terrain(),alignment=alignment(),initial_pier=1)
    try:
        dlg.resize(1280,820)
        dlg.show()
        app.processEvents()
        assert dlg.ok.isEnabled(),dlg.status_label.text()
        assert dlg._cfg["stations"] == [100.,115.,130.,140.]
        assert dlg._rows[0]["preset"]["frame"]["frame_kind"] == "none"
        assert dlg.view.mode=="profile" and dlg.left_tabs.currentIndex()==0
        assert dlg.table.columnViewportPosition(11)+dlg.table.columnWidth(11)<=dlg.table.viewport().width()
        dlg.table.selectRow(0)
        assert dlg.left_tabs.currentIndex()==0
        assert all(key not in dlg._param_edits for key in ("frame_height_m","beam_tiers","pile_length_m"))
        dlg._batch_apply([1,2],"preset_id","YDS_SP_PILE")
        dlg._batch_apply([0,1,2],"pile_length_m",13.)
        assert [p.get("overrides",{}).get("pile_length_m") for p in dlg._cfg["piers"]] == [None,13.,13.,None]
        dlg.table.selectRow(1)
        dlg.left_tabs.setCurrentIndex(1)
        dlg.elevation.setCurrentIndex(dlg.elevation.findData("explicit_height"))
        assert "frame_height_m" in dlg._param_edits and "foundation_bottom_elevation" not in dlg._param_edits
        dlg.elevation.setCurrentIndex(dlg.elevation.findData("weathering"))
        assert "frame_height_m" not in dlg._draft()["overrides"]
        assert "frame_height_m" not in dlg._param_edits and "m" in dlg.automatic_levels.text()
        dlg.views.setCurrentIndex(2)
        assert dlg.view.mode=="pit" and not dlg.view.grab().isNull()
    finally:
        dlg.close()


def test_estimate_and_profiles_find_measured_long_opening(app):
    from app_渠系计算前端.earthwork.aqueduct_pit_preview import estimate_pits
    from tests.test_yingdingshan_substructure_workbench import measured_alignment_inputs
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    source,route,ground,layout = measured_alignment_inputs()
    owner = generate_aqueduct_frames(source,ground,layout=layout,alignment=route)
    rows = owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
    values = estimate_pits(owner,ground,route,lambda:False)
    large = values[rows[14]["pier_id"]]
    assert large["reach"]==pytest.approx(84.611,abs=.002)
    assert large["cut"]==pytest.approx(10202.134,rel=.015)
    assert large["cut"]==pytest.approx(large["soil"]+large["rock"])
    view = AqueductSubstructureView()
    view.set_site(source,ground,route)
    view.set_mode("profile")
    elevations = [z for _,z in view.body_outline]
    assert (min(elevations),max(elevations))==pytest.approx((-.30,1.56))
    assert len(view.site_profile)>16 and min(z for _,_,z in view.site_profile if z is not None)<1080
    assert not view.grab().isNull()
    view.set_piers(rows,14)
    view.set_mode("pit")
    assert not view.grab().isNull()


def test_local_substructure_library_snapshots_and_management(app,tmp_path,monkeypatch):
    from app_渠系计算前端.earthwork import aqueduct_substructure_library as library
    from 土石方计算.services.aqueduct_substructure_presets import builtin_presets
    monkeypatch.setattr(library,"library_path",lambda:tmp_path/"presets.json")
    record = dict(builtin_presets()["YDS_S1_SPREAD"],preset_id="local-one",name="板基 A")
    library.change_local("local-one",record=record)
    dlg = AqueductSubstructureDialog(asset(),terrain(),alignment=alignment(),initial_pier=1)
    try:
        dlg._adopt_custom(library.local_presets()["local-one"])
        library.change_local("local-one",name="板基 B")
        assert dlg._rows[1]["preset"]["name"]=="板基 A"
        assert library.local_presets()["local-one"]["name"]=="板基 B"
        library.change_local("local-one")
        assert library.local_presets()=={} and dlg._cfg["custom_presets"]["local-one"]["name"]=="板基 A"
        from app_渠系计算前端.earthwork.aqueduct_body_preset_dialogs import ManageSubstructurePresetsDialog
        project_manager = ManageSubstructurePresetsDialog(dlg)
        project_manager._reload(("project","local-one"))
        project_manager.rename_button.click()
        project_manager.rename_field.setText("工程板基")
        project_manager._commit_name()
        assert dlg._rows[1]["preset"]["name"]=="工程板基"
        project_manager.delete_button.click()
        assert "local-one" not in dlg._cfg["custom_presets"]
        dlg.apply()
        saved = dlg.asset["section"]["aqueduct_frame_layout"]
        assert saved["preset_snapshots"]["local-one"]["name"]=="工程板基"
        assert saved["generated_snapshot"]["piers"][1]["preset"]["frame"]==record["frame"]
        editor = AqueductSubstructureDialog(dlg.asset,terrain(),alignment=alignment(),initial_pier=1)
        try:
            manager = ManageSubstructurePresetsDialog(editor)
            editor.save_pier_preset("local","工程板基")
            key, = editor._local_records
            assert not library.local_presets()
            manager._reload(("local", key))
            manager.rename_button.click()
            manager.rename_field.setText("跨工程板基")
            manager._commit_name()
            assert editor._local_records[key]["name"] == "跨工程板基"
            manager.delete_button.click()
            assert not editor._local_records and not library.local_presets()
            editor.save_pier_preset("local","工程板基")
            assert not library.local_presets()
            editor.apply()
            assert editor._local_records == library.local_presets()
        finally:
            editor.close()
    finally:
        dlg.close()


def test_dimensions_open_matching_pier_fields_and_tier_cells(app):
    from tests.test_yingdingshan_substructure_workbench import measured_alignment_inputs
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    source,route,tin,layout = measured_alignment_inputs()
    owner = generate_aqueduct_frames(source,tin,layout=layout,alignment=route)
    dlg = AqueductSubstructureDialog(owner,tin,alignment=route,initial_pier=6)
    try:
        dlg.resize(1280,820)
        dlg.show()
        dlg.views.setCurrentIndex(1)
        app.processEvents()
        dlg.view.grab()
        fields = ("frame.col_width_y","frame.col_spacing_y","frame.col_depth_x","frame.col_spacing_x",
                  "frame.cap_width_y","frame.cap_depth_x","foundation.cap_length_x","foundation.cap_width_y",
                  "foundation.cap_thickness","foundation.pile_diameter","foundation.pile_spacing_x","foundation.pile_spacing_y")
        for field in fields:
            path = next(path for key,path in reversed(dlg.view.dimension_hits) if key==field)
            point = path.boundingRect().center().toPoint()
            QTest.mouseClick(dlg.view,Qt.LeftButton,pos=point)
            assert dlg._param_edits[field].hasFocus(),field
            assert dlg.left_tabs.currentIndex()==1
        dlg.table.selectRow(1)
        app.processEvents()
        dlg.view.grab()
        for index in range(2):
            for col,dim in enumerate(("width_y","length_x","thickness")):
                field = f"foundation.tiers.{index}.{dim}"
                path = next(path for key,path in reversed(dlg.view.dimension_hits) if key==field)
                QTest.mouseClick(dlg.view,Qt.LeftButton,pos=path.boundingRect().center().toPoint())
                table = dlg._param_edits["foundation.tiers"]
                assert table.hasFocus() and (table.currentRow(),table.currentColumn())==(index,col),field
    finally:
        dlg.close()


def test_dimension_origins_follow_the_measured_members(app):
    from tests.test_yingdingshan_substructure_workbench import measured_alignment_inputs
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames

    class DimensionProbe(AqueductSubstructureView):
        def _dimension(self, painter, field, text, a, b, offset, vertical=False):
            anchors[field] = (a, b)
            super()._dimension(painter, field, text, a, b, offset, vertical)

    source, route, tin, layout = measured_alignment_inputs()
    frame = {"keeper_enabled": False}
    layout["piers"][6]["overrides"]["frame"] = frame
    layout["piers"][1]["overrides"]["foundation"] = {"bedding_extension": .45}

    def piers():
        owner = generate_aqueduct_frames(source, tin, alignment=route, layout=layout)
        return owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]

    anchors = {}
    view = DimensionProbe()
    view.resize(900, 420)
    records = piers()
    view.set_piers(records, 6)
    view.show()
    try:
        view.grab()
        def part_rects(field, column):
            return [path.boundingRect() for key, path in view.hits if key == field
                    and int(path.boundingRect().center().x() // 300) == column]

        cap = part_rects("frame.cap_depth_x", 1)[0]
        a, b = anchors["frame.cap_depth_x"]
        assert a == cap.topLeft() and b == cap.topRight()
        piles = part_rects("foundation.pile_length_m", 1)
        a, b = anchors["pile_length_m"]
        assert a.x() == b.x() == max(r.right() for r in piles)
        assert max(r.right() for r in part_rects("foundation.cap_width_y", 1)) > a.x()
        foundation = part_rects("foundation.cap_width_y", 0)[0]
        h_start, h_end = anchors["frame_height_m"]
        assert h_start == foundation.topLeft()
        front_cap = part_rects("frame.cap_width_y", 0)[0]
        assert h_end.x() == front_cap.left()
        h1_start, h1_end = anchors["lowest_clear_height"]
        assert h1_start == foundation.topRight()
        beams = part_rects("frame.beam_y_width_x", 0) + part_rects("frame.beam_x_width_y", 0)
        assert any(rect.adjusted(-.001, -.001, .001, .001).contains(h1_end) for rect in beams)
        view.set_piers(records, 1)
        view.grab()
        a, b = anchors["foundation.tiers"]
        base = part_rects("foundation.tiers", 2)[0]
        bedding = part_rects("foundation.bedding_thickness", 2)[0]
        assert a == base.bottomLeft() and b == base.bottomRight() and bedding.bottom() > a.y()
        view.set_piers(records, 4)
        view.grab()
        a, b = anchors["foundation.pile_diameter"]
        circle = max(part_rects("foundation.pile_diameter", 2)[:-1], key=lambda r: r.bottom())
        assert a.x() == circle.left() and b.x() == circle.right()
        assert a.y() == pytest.approx(circle.center().y()) and b.y() == pytest.approx(a.y())
        frame["cap_enabled"] = False
        anchors.clear()
        view.set_piers(piers(), 6)
        view.grab()
        assert "frame.cap_depth_x" not in anchors
        assert "frame_height_m" in anchors
    finally:
        view.close()


def _legend_lines(legend):
    # Inspect the laid-out visual lines, including automatic soft breaks.
    lines = []
    block = legend.document().begin()
    while block.isValid():
        layout = block.layout()
        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            assert line.naturalTextRect().right() <= legend.viewport().width() + .01
            start = line.textStart()
            lines.append(block.text()[start:start + line.textLength()].replace("\xa0", " "))
        block = block.next()
    return lines


def test_narrow_legends_wrap_and_scroll_long_project_names(app):
    from tests.test_aqueduct_mixed_substructure import mixed_project
    _, _, owner = mixed_project()
    piers = owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
    view = AqueductSubstructureView()
    view.resize(300, 215)
    view.set_piers(piers, 4)
    view.show()
    try:
        app.processEvents()
        assert "嵌岩控制线" in view.legend.toPlainText()
        assert any("┄ 嵌岩控制线" in line for line in _legend_lines(view.legend))
        assert view.legend.horizontalScrollBar().maximum() == 0
        assert view.legend.verticalScrollBar().maximum() == 0
        names = [f"项目模板<{i}>" for i in range(20)] + ["上游中段岩层复合桩模板", "X" * 100]
        custom = [dict(piers[4], station=i * 20, preset_id=f"project-{i}", preset={"name": name})
                  for i, name in enumerate(names)]
        view.set_piers(custom)
        view.set_profile(True)
        app.processEvents()
        assert all(name in view.legend.toPlainText() for name in names)
        lines = _legend_lines(view.legend)
        assert all(any("■ " + name in line for line in lines) for name in names[:-1])
        assert sum(line.count("X") for line in lines) == 100
        assert sum("X" in line for line in lines) > 1
        assert view.legend.verticalScrollBar().maximum() > 0
        assert view.legend.horizontalScrollBar().maximum() == 0
        view.legend.moveCursor(QTextCursor.End)
        view.legend.ensureCursorVisible()
        assert view.legend.viewport().rect().contains(view.legend.cursorRect().center())
        assert view.legend.verticalScrollBar().value() > 0
        assert view.legend.geometry().bottom() < view.height()
        selected = []
        view.pierRequested.connect(selected.append)
        px = round(view._profile_hits[0][1])
        QTest.mouseClick(view.legend.viewport(), Qt.LeftButton, pos=QPoint(20, 10))
        QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(px, 12))
        assert not selected
        QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(px, 65))
        assert selected == [0]
    finally:
        view.close()


def test_narrow_profile_keeps_legend_and_selected_neighbour_labels_readable(app):
    from tests.test_yingdingshan_substructure_workbench import measured_alignment_inputs
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames

    class PaintProbe:
        def __init__(self, painter):
            self.painter = painter

        def __getattr__(self, attr):
            return getattr(self.painter, attr)

        def drawText(self, rect, flags, text):
            if text.endswith("#"):
                painted[text] = self.painter.boundingRect(rect, flags, text)
            self.painter.drawText(rect, flags, text)

    class ProfileView(AqueductSubstructureView):
        def _draw_profile(self, painter):
            painted.clear()
            super()._draw_profile(PaintProbe(painter))

    painted = {}
    source, route, tin, layout = measured_alignment_inputs()
    owner = generate_aqueduct_frames(source, tin, layout=layout, alignment=route)
    piers = owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
    view = ProfileView()
    windows_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    if windows_font.is_file() and "Microsoft YaHei" not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(windows_font))
    if "Microsoft YaHei" in QFontDatabase.families():
        view.setFont(QFont("Microsoft YaHei", 9))
    view.set_piers(piers, 6)
    view.set_profile(True)
    view.show()
    try:
        for width in (300, 333, 480, 960):
            view.resize(width, 215)
            app.processEvents()
            view.grab()
            lines = _legend_lines(view.legend)
            for name in ("端基", "小单板基", "大单板基", "单排双桩", "双排四桩"):
                assert any("■ " + name in line for line in lines), lines
            assert {"6#", "7#", "8#"}.issubset(painted)
            if view.font().family() == "Microsoft YaHei":
                assert set(painted) == {row["label"] for row in piers}
            for a, b in combinations(painted.values(), 2):
                assert not a.adjusted(-3, 0, 3, 0).intersects(b)
            assert all(rect.bottom() < view.legend.y() for rect in painted.values())
        view.resize(300, 215)
        app.processEvents()
        view.grab()
        selected = []
        view.pierRequested.connect(selected.append)
        for _, x in view._profile_hits:
            QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(round(x), 60))
        assert selected == list(range(len(piers)))
        for name in ("6#", "7#"):
            QTest.mouseClick(view, Qt.LeftButton, pos=painted[name].center().toPoint())
        assert selected[-2:] == [5, 6]
    finally:
        view.close()
