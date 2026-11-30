"""Real drawing templates are reviewable and edits retain their field identity."""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def box_asset(chamfers=.3):
    return {"asset_id": "shihe-box", "name": "石河暗涵", "kind": "culvert",
        "section_type": "rectangular_culvert", "station_start": 0., "station_end": 94.98,
        "section": {"inner_width": 2.2, "inner_height": 2., "wall_thickness": .3,
            "wall_thickness_left": .3, "wall_thickness_right": .3, "base_thickness": .3,
            "roof_thickness": .3, "inner_chamfers": chamfers, "material_grade": "C25F100W4",
            "material_specs": {"concrete": {"material": "concrete", "name": "暗涵结构混凝土", "grade": "C25F100W4"},
                "bedding": {"material": "concrete", "name": "找平混凝土", "grade": "C15"}}},
        "construction": {"bedding_thickness": .1, "bedding_extension": .3, "bedding_grade": "C15"},
        "drawing_parameter_sources": {"section.inner_chamfers": {"template_id": "shihe", "template_version": "1.0",
            "source_sha256": "a"*64, "source_handles": ["A1"], "adopted_value": chamfers}},
        "parameter_sources": {"section.inner_chamfers": "图纸依据：石河暗涵"}}


def test_parameter_editor_shows_chamfers_grades_and_exposes_only_actual_edits(app):
    original=box_asset();before=deepcopy(original)
    dialog=AssetParameterDialog(original)
    try:
        assert float(dialog.fields["section.inner_chamfers"].text())==.3
        assert dialog.text_fields["section.material_grade"].text()=="C25F100W4"
        assert "找平混凝土" in dialog.drawing_material_details.toPlainText()
        assert "A1" in dialog.drawing_material_details.toPlainText()
        dialog.fields["section.inner_chamfers"].setText("0.2")
        dialog.text_fields["section.material_grade"].setText("C30F100W4")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        assert original==before
        assert dialog.changed_fields["section.inner_chamfers"]=={"before":.3,"after":.2}
        assert dialog.changed_fields["section.material_grade"]["after"]=="C30F100W4"
        assert dialog.asset["section"]["material_specs"]["concrete"]["grade"]=="C30F100W4"
        assert dialog.asset["drawing_parameter_sources"]==before["drawing_parameter_sources"]
        assert "section.inner_width" not in dialog.changed_fields
    finally:dialog.close();dialog.deleteLater();app.processEvents()


@pytest.mark.parametrize("preview, header", [(False, "绑定时采用值"), (True, "本段拟采用值")])
def test_pipe_drawing_evidence_has_readable_rows_and_collapsed_original_records(app, preview, header):
    asset = box_asset()
    asset["drawing_sources_preview"] = preview
    scheme_id = "pipe_120"
    asset["section_scheme_binding"] = {"scheme_snapshot": {"scheme_id": scheme_id, "title": "120°砂垫层"}}
    metadata = {"scheme_id": scheme_id, "source_sha256": "a" * 64, "source_handles": ["1E605", "1CB35"]}
    asset["drawing_parameter_sources"] = {
        "construction.pipe_seat.enabled": {**metadata, "adopted_value": True},
        "construction.pipe_seat.support_angle": {**metadata, "adopted_value": 120.},
        "construction.pipe_seat.bottom_width_mode": {**metadata, "adopted_value": "trench_bottom"},
        "construction.pipe_seat.material_role": {**metadata, "adopted_value": "bedding"},
        "construction.pipe_seat.base_thickness": {
            **metadata, "drawing_value": 0.15, "adopted_value": 0.2, "user_override": True},
    }
    dialog = AssetParameterDialog(asset)
    try:
        tree = dialog.drawing_source_tree
        assert tree.headerItem().text(1) == header
        manual = tree.topLevelItem(0)
        assert "用户设定" in manual.text(0)
        assert [manual.child(0).text(i) for i in (1, 2)] == ["0.2", "0.15"]
        assert not tree.isColumnHidden(2)
        group = tree.topLevelItem(1)
        assert group.text(0) == "120°砂垫层" and group.isExpanded()
        assert [(group.child(i).text(0), group.child(i).text(1)) for i in range(group.childCount())] == [
            ("管座 · 启用", "是"), ("管座 · 支承角（°）", "120"),
            ("管座 · 底宽取法", "按槽底全宽"), ("管座 · 材料归类", "找平/垫层"),
        ]
        assert dialog.drawing_material_details.isHidden()
        dialog.drawing_trace_toggle.click()
        assert not dialog.drawing_material_details.isHidden()
        raw = dialog.drawing_material_details.toPlainText()
        assert raw.count("1E605") == raw.count("a" * 64) == 1
        assert "construction.pipe_seat.bottom_width_mode" in raw and "trench_bottom" in raw
        assert '"drawing_value": 0.15' in raw
        dialog.drawing_trace_toggle.click()
        assert dialog.drawing_material_details.isHidden()
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_segment_evidence_reflects_pending_edits_without_changing_source_records(app):
    from PySide6.QtCore import Qt
    from test_default_section_schemes import assets, source
    from test_special_pipe_materials import road, selected
    from app_渠系计算前端.earthwork.segment_parameter_dialog import LocatedSegmentParameters
    from 土石方计算.services.section_scheme_bindings import _get, draft_section_scheme_fields

    general = assets(source())[0]
    segment = road()
    scheme = selected(segment["scheme_id"])
    candidate, fields = draft_section_scheme_fields(general, scheme, segment["overrides"])
    candidate["section_scheme_binding"] = {"scheme_id": scheme["scheme_id"], "scheme_snapshot": scheme}
    candidate["drawing_sources_preview"] = True
    candidate["drawing_parameter_sources"] = {
        path: {"scheme_id": scheme["scheme_id"], "adopted_value": _get(candidate, path), "drawing_value": value}
        for path, value in fields.items()
    }
    required = set(scheme.get("required_fields", ()))
    dialog = LocatedSegmentParameters(candidate, scheme, set(fields) | required, required, "K", None, general=general)

    def review(dialog):
        records = deepcopy(dialog.asset["drawing_parameter_sources"])
        path = "construction.working_space_left"
        grade = "section.material_grade"
        basis = next(i for i in range(dialog.tabs.count()) if "依据" in dialog.tabs.tabText(i))
        def rows():
            tree = dialog.drawing_source_tree
            groups = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
            return {child.data(0, Qt.UserRole): (group.text(0), child.text(1))
                    for group in groups for child in (group.child(i) for i in range(group.childCount()))}
        dialog.fields[path].setText("0.88")
        dialog.text_fields[grade].setText("C40")
        dialog.tabs.setCurrentIndex(basis)
        assert rows()[path][1] == "0.88"
        assert rows()[grade] == ("本段用户设定", "C40")
        assert "drawing_value" not in dialog._shown_drawing_sources[grade]
        dialog.tabs.setCurrentIndex(0)
        dialog.fields[path].setText("-")
        dialog.pipe_table.item(0, 6).setText("700")
        dialog.tabs.setCurrentIndex(basis)
        assert rows()[path][1] == "输入待补全"
        assert rows()["construction.working_space_right"][1] == "0.8"
        assert dialog._shown_drawing_sources[path]["drawing_value"] == 0.8
        assert "压力管道特性表" in dialog.drawing_size_match.text()
        assert "DN 700 对应 0.7 m 档" in dialog.drawing_size_match.text()
        assert dialog._shown_drawing_sources[path]["size_row_handles"]
        dialog.tabs.setCurrentIndex(0)
        dialog.pipe_table.item(0, 6).setText("775")
        dialog.tabs.setCurrentIndex(basis)
        assert "DN 775 为表外规格，采用通用构造" in dialog.drawing_size_match.text()
        assert "drawing_value" not in dialog._shown_drawing_sources[path]
        assert dialog.asset["drawing_parameter_sources"] == records
    try:
        review(dialog)
        dialog.reject()
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("chamfers",[
    {corner:[.3,.3] for corner in ("bottom_left","bottom_right","top_left","top_right")},
    {"bottom_left":[.2,.3],"bottom_right":[.3,.3],"top_left":[.4,.4],"top_right":[.4,.4]},
])
def test_saving_parameter_dialog_retains_four_corner_chamfer_data(app,chamfers):
    dialog=AssetParameterDialog(box_asset(chamfers))
    try:
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        assert dialog.asset["section"]["inner_chamfers"]==chamfers
        assert "section.inner_chamfers" not in dialog.changed_fields
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_actual_waterline_height_is_kept_and_independent_material_parameters_are_editable(app):
    asset={"asset_id":"mapeng-u","name":"马鹏U形","kind":"open_channel","section_type":"u_channel",
        "station_start":0.,"station_end":20.,"section":{"inner_radius":.5,"inner_height":1.151,
            "wall_thickness":.08,"u_arc_angle_degrees":152.,"u_side_angle_degrees":14.,
            "component_specs":[{"component_id":"mortar","name":"M10砂浆找平","material":"mortar","grade":"M10",
                "unit":"m3","geometry_kind":"outer_offset_layer","thickness_m":.02},
                {"component_id":"membrane","name":"复合土工膜","material":"membrane","unit":"m2","geometry_kind":"outer_surface","thickness_m":.0005}]},
        "construction":{}}
    dialog=AssetParameterDialog(asset)
    try:
        assert float(dialog.fields["section.inner_height"].text())==1.151
        assert "section.structural_inner_height" not in dialog.fields
        assert "M10砂浆找平" in dialog.drawing_material_details.toPlainText()
        assert "复合土工膜" in dialog.drawing_material_details.toPlainText()
        dialog.component_table.item(0,3).setText("0.03")
        dialog.component_table.item(0,4).setText("M15")
        assert float(dialog.component_table.item(1,3).text())==.0005
        dialog.component_table.item(1,3).setText("0.0006")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        assert dialog.asset["section"]["inner_height"]==1.151
        actual=dialog.asset["section"]["component_specs"]
        assert actual[0]["thickness_m"]==.03 and actual[0]["grade"]=="M15"
        assert actual[0]["component_id"]=="mortar" and actual[0]["geometry_kind"]=="outer_offset_layer"
        assert actual[1]["geometry_kind"]=="outer_surface" and actual[1]["unit"]=="m2"
        assert actual[1]["thickness_m"]==.0006 and "nominal_thickness_m" not in actual[1]
        assert "section.component_specs" in dialog.changed_fields
        assert "section.inner_height" not in dialog.changed_fields
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def _real_mapeng_inputs():
    return {"networks":[{"network_id":"mapeng","name":"马鹏支渠", "source_identity":{"project":"马鹏"},
        "assets":[{"asset_id":"mapeng-u","name":"明渠试验段","kind":"open_channel","section_type":"u_channel",
            "enabled":True,"station_start":0.,"station_end":40.,"source_identity":{"node":"U1"},
            "section":{"inner_radius":.5,"inner_height":1.151,"u_arc_angle_degrees":152.,"u_side_angle_degrees":14.,
                "wall_thickness":.2,"base_thickness":.2,"wall_thickness_left":.2,"wall_thickness_right":.2},
            "construction":{},"parameter_sources":{"section.wall_thickness":"施工参数假定：明渠"}}]}],"pits":[]}


def test_active_drawing_library_drives_candidate_review_and_narrowed_binding(app,monkeypatch):
    from app_渠系计算前端.earthwork.drawing_bindings_dialog import DrawingBindingsDialog
    from 土石方计算.services.engineering_drawings import list_drawings
    from 土石方计算.services.drawing_bindings import apply_drawing_bindings
    assert len(list_drawings())==4
    inputs=_real_mapeng_inputs();before=deepcopy(inputs)
    dialog=DrawingBindingsDialog(inputs)
    warnings=[];monkeypatch.setattr(QMessageBox,"warning",lambda *args:warnings.append(args[-1]))
    try:
        assert dialog.context_choice.findData("tangniwan") < 0
        assert dialog.rows
        selected=[row for row in dialog.rows if row["check"].isChecked()]
        assert selected and all(row["choice"].currentData()["status"]=="ready" for row in selected)
        assert "来源" in dialog.detail.toPlainText() and "替换现有假定" in dialog.detail.toPlainText()
        assert "SHA256" in dialog.detail.toPlainText()
        record=selected[0]
        for other in selected[1:]:other["check"].setChecked(False)
        record["scope"].setCurrentIndex(record["scope"].findData("range"))
        record["start"].setText("10");record["end"].setText("30")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted and not warnings
        assert inputs==before
        assert len(dialog.bindings)==1 and dialog.bindings[0]["station_start"]==10.
        if dialog.project_context is not None:inputs["drawing_project_context"]=dialog.project_context
        report=apply_drawing_bindings(inputs,dialog.bindings)
        assert report["applied"] and not report["rejected"]
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_binding_dialog_cannot_expand_a_drawing_candidate_or_adopt_wrong_project(app,monkeypatch):
    from app_渠系计算前端.earthwork.drawing_bindings_dialog import DrawingBindingsDialog
    inputs=_real_mapeng_inputs();dialog=DrawingBindingsDialog(inputs)
    warnings=[];monkeypatch.setattr(QMessageBox,"warning",lambda *args:warnings.append(args[-1]))
    try:
        selected=[row for row in dialog.rows if row["check"].isChecked()]
        assert selected
        record=selected[0]
        record["scope"].setCurrentIndex(record["scope"].findData("range"))
        record["start"].setText("-1")
        dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings
        assert not dialog.bindings
        index=dialog.context_choice.findData("shihe")
        assert index>=0
        dialog.context_choice.setCurrentIndex(index)
        assert all(not row["check"].isChecked() for row in dialog.rows)
    finally:dialog.close();dialog.deleteLater();app.processEvents()


def test_example_drawing_dimensions_do_not_filter_or_replace_actual_waterline_section(app):
    from app_渠系计算前端.earthwork.drawing_bindings_dialog import DrawingBindingsDialog
    from 土石方计算.services.drawing_bindings import apply_drawing_bindings
    inputs=_real_mapeng_inputs()
    actual={"inner_radius":.78,"inner_height":1.62,"u_arc_angle_degrees":180.,"u_side_angle_degrees":0.}
    inputs["networks"][0]["assets"][0]["section"].update(actual)
    dialog=DrawingBindingsDialog(inputs)
    try:
        chosen=[row for row in dialog.rows if row["check"].isChecked()]
        assert chosen and all(row["choice"].currentData()["status"]=="ready" for row in chosen)
        dialog.accept()
        report=apply_drawing_bindings(inputs,dialog.bindings)
        assert report["applied"] and not report["rejected"]
        section=inputs["networks"][0]["assets"][0]["section"]
        assert {key:section[key] for key in actual}==actual
        assert "structural_inner_height" not in section
        assert "仅作参数化参考" in dialog.detail.toPlainText()
    finally:dialog.close();dialog.deleteLater();app.processEvents()
