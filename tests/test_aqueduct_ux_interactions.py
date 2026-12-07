"""定稿复核：实际配置入口、绘图点击、覆盖撤销和预检提交。"""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from app_渠系计算前端.earthwork.aqueduct_body_copy_dialog import CopyAqueductBodyDialog
from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from tests.test_adopted_aqueduct_body_workspace import workbench
from tests.test_aqueduct_body_support_sync import bridge
from tests.test_aqueduct_frame_generation import asset, alignment
from tests.test_aqueduct_foundation_pit_quantities import flat_ground
from tests.test_yingdingshan_substructure_workbench import measured_alignment_inputs
from 土石方计算.services import aqueduct_body_presets
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.aqueduct_substructure_presets import SIDES


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_single_span_endpoint_switch_clears_and_restores_actual_piers(app):
    source = bridge()
    source["station_end"] = source["profile_points"][-1]["station"] = 140.
    source["section"]["aqueduct_body"].update(station_end=140., spans=[40.])
    dlg = AqueductSubstructureDialog(source,flat_ground(),alignment=alignment())
    dlg.read_body_stations()
    assert dlg.table.rowCount() == 2
    dlg.include_ends.click()
    assert dlg.table.rowCount() == 0 and not dlg._rows and not dlg.ok.isEnabled()
    assert dlg.view.piers == [] and "没有中间支承" in dlg.status_label.text()
    dlg.include_ends.click()
    assert dlg.table.rowCount() == len(dlg._rows) == 2 and dlg.ok.isEnabled()
    dlg.reject()


def test_text_undo_and_redo_do_not_reenter_debounced_layout_history(app):
    dlg = AqueductSubstructureDialog(asset(), flat_ground(), alignment=alignment())
    dlg.show()
    field = dlg._global_edits["geology.strong_top_depth_m"][0]
    app.processEvents()
    dlg.left_tabs.setCurrentIndex(0)
    dlg.scroll.ensureWidgetVisible(field)
    field.setFocus()
    assert field.hasFocus() and field.isVisible()
    original = field.text()
    initial_history = list(dlg._undo_layouts)
    try:
        field.selectAll()
        QTest.keyClicks(field, "2.75")
        QTest.qWait(180)
        QTest.keyClick(field, Qt.Key_Z, Qt.ControlModifier)
        QTest.qWait(180)
        assert field.text() == original and dlg._undo_layouts == initial_history
        QTest.keyClick(field, Qt.Key_Y, Qt.ControlModifier)
        QTest.qWait(180)
        assert field.text() == "2.75"
        dlg.undo_layout_button.setFocus()
        dlg.undo_layout_button.click()
        QTest.qWait(180)
        assert field.text() == original and dlg._undo_layouts == initial_history
        assert dlg._step_layout_history(True)
        assert field.text() == "2.75"
    finally:
        dlg.hide()
        dlg.done(QDialog.Rejected)


def test_reference_recovers_incomplete_input_and_undo_restores_original_text(app):
    dlg = AqueductSubstructureDialog(asset(),flat_ground(),alignment=alignment())
    edit = dlg._global_edits["geology.strong_top_depth_m"][0]
    edit.setText("待核实")
    assert dlg.preview() is None
    dlg.reference_button.trigger()
    assert edit.text() != "待核实"
    dlg.undo_layout_button.click()
    assert edit.text() == "待核实" and not dlg.ok.isEnabled()
    dlg.reject()


def test_pit_cross_section_mouse_clicks_select_corresponding_four_side_cells(app):
    source,line,tin,layout = measured_alignment_inputs()
    adopted = generate_aqueduct_frames(source,tin,layout=layout,alignment=line)
    dlg = AqueductSubstructureDialog(adopted,tin,alignment=line,initial_pier=1)
    dlg.resize(1280,820)
    dlg.show()
    dlg.views.setCurrentIndex(2)
    app.processEvents()
    dlg.view.grab()
    try:
        for side in SIDES:
            app.processEvents()
            dlg.view.grab()
            field = "pit_defaults.working_space."+side
            path = next(path for key,path in dlg.view.hits if key == field)
            bounds = path.boundingRect()
            probes = (QPointF(bounds.left()+bounds.width()*factor,bounds.center().y()).toPoint()
                      for factor in (.5,.2,.8,.1,.9))
            point = next((p for p in probes if dlg.view._hit(p)==field),None)
            assert point is not None,(side,bounds)
            QTest.mouseClick(dlg.view,Qt.LeftButton,pos=point)
            table = dlg._param_edits[field]
            assert table.hasFocus() and (table.currentRow(),table.currentColumn()) == (SIDES.index(side),0)
        dlg.view.setProperty("readOnly",True)
        QTest.mouseMove(dlg.view,point)
        assert dlg.view._hit(point) is None and dlg.view.cursor().shape() == Qt.ArrowCursor
    finally:
        dlg.close()


def test_empty_and_scope_actions_open_editors_and_support_field(app,monkeypatch):
    src = asset()
    inputs = {"networks":[{"network_id":"test","alignment":alignment().to_dict(),"assets":[src]}]}
    board = workspace_with_history(inputs=inputs,terrain=flat_ground())
    board.use_workbench_navigation()
    board.show()
    seen = []
    def inspect(dlg):
        dlg.show()
        app.processEvents()
        seen.append((dlg.__class__,dlg.focusWidget()))
        return QDialog.Rejected
    monkeypatch.setattr(AqueductSubstructureDialog,"exec",inspect)
    monkeypatch.setattr(AqueductBodyDialog,"exec",inspect)
    try:
        board._restore_aqueduct_component("columns")
        button = board.frame_button
        assert board.assembly_panel.configure_button.isHidden()
        assert button.isVisible() and not board.assembly_panel.modes.isTabVisible(1)
        button.click()
        assert seen[-1][0] is AqueductSubstructureDialog
        for category in ("pier","foundation","support","joint_waterstop","tie_rod"):
            board._restore_aqueduct_component("scope")
            action = board.scope_panel.configure_links[category]
            assert not action.isHidden(),category
            before = len(seen)
            action.click()
            assert len(seen) == before+1
            assert seen[-1][0] is (AqueductBodyDialog if category in ("joint_waterstop","tie_rod") else AqueductSubstructureDialog)
            if category=="support":
                assert seen[-1][1].property("substructureField")=="top_interface.bearing_pad_count"
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()


def test_rejected_target_stages_neither_local_nor_project_preset(workbench,monkeypatch,tmp_path):
    board = workbench
    path = tmp_path/"local-presets.json"
    monkeypatch.setattr(aqueduct_body_presets,"local_presets_path",lambda:path)
    monkeypatch.setattr(board,"_has_body_copy_targets",lambda _:True)
    monkeypatch.setattr(board,"_preview_body_copy",lambda *_:{("gone","removed"):{"template_id":"SZ3"}})
    original = deepcopy(board.updated_inputs)
    def attempt(dlg):
        dlg.save_current_preset("待复核构造",15.,also_local=True)
        dlg.copy_action.click()
        assert dlg.result()!=QDialog.Accepted and "预演" in dlg.notice.text()
        assert not path.exists() and board.updated_inputs == original
        dlg.apply_button.click()
        return dlg.result()
    monkeypatch.setattr(AqueductBodyDialog,"exec",attempt)
    board.aqueduct_body_button.click()
    assert path.is_file() and board.updated_inputs["aqueduct_body_presets"][0]["name"] == "待复核构造"
    assert len(board.project_host.edit_history.undo) == 1


def test_copy_preflight_distinguishes_unchanged_and_stale_existing_frames(app):
    src = bridge()
    src["station_end"] = src["profile_points"][-1]["station"] = 140.
    src["section"]["aqueduct_body"].update(station_end=140.,spans=[20.,20.])
    target_dlg = AqueductSubstructureDialog(src,flat_ground(),alignment=alignment())
    target_dlg.apply()
    assert target_dlg.result()==QDialog.Accepted,target_dlg.status_label.text()
    current = target_dlg.asset
    current["asset_id"] = "existing"
    outdated = deepcopy(current)
    outdated["asset_id"] = "outdated"
    outdated["profile_points"][0]["elevation"] += .2
    inputs = {"networks":[{"network_id":"route","alignment":alignment().to_dict(),"assets":[src,current,outdated]}]}
    for available in (True,False):
        dlg = CopyAqueductBodyDialog(inputs,src,source_route_id="route",terrain_available=available)
        rows = {p.target.asset["asset_id"]:i for i,p in enumerate(dlg.previews)}
        assert not dlg.select_all_button.isEnabled()
        assert "已有排架" not in dlg.table.item(rows["existing"],5).text()
        row = rows["outdated"]
        assert "设计纵断面" in dlg.table.item(row,5).text()
        assert bool(dlg.table.item(row,0).flags() & Qt.ItemIsUserCheckable)==available
        dlg.reject()


def test_hidden_keeper_dimensions_and_numeric_upstream_size_can_be_applied(app):
    from 土石方计算.services.aqueduct_substructure_presets import builtin_presets, resolve_preset
    from 土石方计算.services.aqueduct_substructure import _cap_cross
    preset = builtin_presets()["YDS_S1_SPREAD"]
    row = resolve_preset(preset,{"frame":{"keeper_enabled":False,"cap_seat_clear_y":None,"col_spacing_x":None}})
    assert row["frame"]["col_spacing_x"]==0. and _cap_cross(row["frame"])
    with pytest.raises(ValueError,match="盖梁外直段高填写为正数"):
        resolve_preset(preset,{"frame":{"cap_outer_straight_h":None}})
    source = bridge()
    source["section"].update(inner_radius="1.22",inner_height="2.11")
    source["section"]["aqueduct_body"]["hydraulic_refresh_note"] = "水面线净尺寸已更新"
    editor = AqueductBodyDialog(source)
    assert not editor.source_size_action.isHidden()
    editor.source_size_action.click()
    assert float(editor.edits["R"].text()) == 1.22
    assert float(editor.edits["Straight"].text()) == pytest.approx(.89)
    editor.reject()


def test_active_pier_type_controls_toggle_dimensions_and_generated_drawing(app):
    from PySide6.QtWidgets import QGroupBox
    from tests.test_aqueduct_substructure_dialog import _set_preset
    dlg = AqueductSubstructureDialog(asset(),flat_ground(),alignment=alignment(),initial_pier=1)
    def fields():
        return dlg._param_edits
    def titles():
        return [b.title() for b in dlg.parameter_pane.findChildren(QGroupBox)]
    _set_preset(dlg,1,"YDS_S1_SPREAD")
    assert any("单排架与扩大基础" in title for title in titles())
    assert "frame.col_spacing_x" not in fields() and "pile_length_m" not in fields()
    fields()["frame.beam_enabled"].click()
    dlg.preview()
    assert "beam_tiers" not in fields() and "lowest_clear_height" not in fields()
    assert not any("beams" in shape["kind"] for shape in dlg._rows[1]["contours"]["front"])
    fields()["frame.cap_enabled"].click()
    dlg.preview()
    assert "frame.keeper_enabled" not in fields() and "frame.cap_seat_clear_y" not in fields()
    assert not any(shape["kind"]=="cap" for shape in dlg._rows[1]["contours"]["front"])
    _set_preset(dlg,1,"YDS_DP_PILE")
    assert any("2 排架与桩承台" in title for title in titles())
    assert "frame.col_spacing_x" in fields() and "foundation.pile_length_mode" in fields()
    assert dlg._rows[1]["piles"] and "foundation.concrete_grade_pile" in fields()
    _set_preset(dlg,1,"YDS_END_BASE")
    assert any("无柱端基" in title for title in titles())
    assert "frame.col_width_y" not in fields() and "pile_length_m" not in fields() and dlg.elevation.count()==1
    assert not any(shape["kind"]=="columns" for shape in dlg._rows[1]["contours"]["front"])
    dlg.reject()


def test_substructure_copy_takes_checked_targets_through_actual_workbench_button(app,monkeypatch):
    from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QTableWidget
    from app_渠系计算前端.earthwork.aqueduct_substructure_copy import CopySubstructureDialog
    tin,line = flat_ground(),alignment()
    draft = AqueductSubstructureDialog(asset(),tin,alignment=line)
    draft.apply()
    assert draft.result()==QDialog.Accepted
    source = draft.asset
    source["flow_section"] = "1"
    other = {**asset(),"asset_id":"other","flow_section":"1"}
    network = dict(network_id="source-route",alignment=line.to_dict(),assets=[source,other])
    branch = dict(network_id="branch",alignment=line.to_dict(),assets=[deepcopy(other)])
    inputs = {"networks":[network,branch]}
    board = workspace_with_history(inputs=inputs,terrain=tin)
    board.use_workbench_navigation()
    board.show()
    def choose(dlg):
        assert dlg.runner.wait(10000)
        app.processEvents()
        table = dlg.findChild(QTableWidget)
        scope = dlg.findChild(QComboBox)
        assert scope.currentIndex()==0 and table.rowCount()==2 and table.isRowHidden(1)
        scope.setCurrentIndex(2)
        assert not table.isRowHidden(1) and table.item(1,0).flags() & Qt.ItemIsUserCheckable
        table.item(1,0).setCheckState(Qt.Checked)
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        return dlg.result()
    monkeypatch.setattr(CopySubstructureDialog,"exec",choose)
    try:
        board._restore_aqueduct_component("columns")
        assert board.copy_substructure.isVisible()
        board.copy_substructure.click()
        left,right = board.updated_inputs["networks"]
        assert not left["assets"][1]["section"].get("aqueduct_frame_layout")
        saved = right["assets"][0]["section"]["aqueduct_frame_layout"]
        assert len(saved["generated_snapshot"]["piers"])==4
        assert len(board.project_host.edit_history.undo)==1
        undo_project(board)
        assert serialize_inputs(board.updated_inputs) == serialize_inputs(inputs)
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()


def test_inline_pier_preset_save_previews_parameters_and_checks_names_in_both_libraries(app,monkeypatch,tmp_path):
    from PySide6.QtWidgets import QPushButton
    from app_渠系计算前端.earthwork import aqueduct_substructure_library as library
    from app_渠系计算前端.earthwork.aqueduct_body_preset_dialogs import ManageSubstructurePresetsDialog
    path = tmp_path/"piers.json"
    monkeypatch.setattr(library,"library_path",lambda:path)
    owner = AqueductSubstructureDialog(asset(),flat_ground(),alignment=alignment(),initial_pier=1)
    manager = ManageSubstructurePresetsDialog(owner)
    manager.show()
    buttons = {b.text():b for b in manager.findChildren(QPushButton)}
    for label,scope in (("另存为工程预设","project"),("另存为本机预设","local")):
        buttons[label].click()
        assert manager.rename_field.isVisible() and "柱" in manager.rename_field.text()
        assert "第1阶基础" in manager.detail.toPlainText()
        manager.rename_field.setText("Pier A")
        manager.save_name.click()
        assert manager._record()["scope"]==scope and manager._record()["name"]=="Pier A"
        buttons[label].click()
        manager.rename_field.setText("pier a")
        manager.save_name.click()
        assert manager.rename_field.isVisible() and "同名" in manager.message.text()
    assert not path.exists()
    manager.close()
    owner.apply()
    assert owner.result()==QDialog.Accepted and path.exists()


def test_missing_terrain_empty_action_reaches_import_and_preserves_asset(workbench):
    requested = []
    workbench.terrain_requested.connect(lambda:requested.append(True))
    before = deepcopy(workbench.updated_inputs)
    workbench._restore_aqueduct_component("columns")
    workbench.assembly_panel.configure_button.click()
    assert requested==[True] and workbench.updated_inputs==before
