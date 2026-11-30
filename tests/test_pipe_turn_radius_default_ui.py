"""Adopted 3D radii survive normal table editing and project reopening."""
from copy import deepcopy
import json
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication
from 推求水面线.models.data_models import ChannelNode
from 推求水面线.models.profile_state import ProfileRow, ProfileTableState
from 推求水面线.models.profile_node_codec import ProfileNodeCodec
from app_渠系计算前端.water_profile import panel as module


def row(radius="", diameter="1.5", x="0", y="0"):
    cells=[""]*44
    for index,value in {0:"1",1:"管道A",2:"有压管道",5:x,6:y,7:radius,21:diameter,24:"0.014",26:"1"}.items():
        cells[index]=value
    return cells


@pytest.fixture
def panel(monkeypatch):
    app=QApplication.instance() or QApplication([])
    for name in ("success","warning","error","info"):
        monkeypatch.setattr(module.InfoBar,name,staticmethod(lambda *_a,**_k:None))
    widget=module.WaterProfilePanel()
    widget.channel_name_edit.setText("默认弯管测试")
    widget.start_wl_edit.setText("100")
    widget.design_flow_edit.setText("1")
    yield widget
    widget.close();widget.deleteLater();app.processEvents()


def test_codec_defaults_blank_or_zero_pipe_radius_and_roundtrips_source():
    state=ProfileTableState([ProfileRow(str(i),row(radius=value)) for i,value in enumerate(("","0","12"))])
    nodes=ProfileNodeCodec(state).decode()
    assert [n.turn_radius for n in nodes]==[4.5,4.5,12.]
    assert nodes[0].turn_radius_source=="default_3d" and not nodes[0].turn_radius_is_explicit
    assert not nodes[1].turn_radius_is_explicit and nodes[1].turn_radius_text==""
    assert nodes[1].turn_radius_source=="default_3d"
    for node in nodes:
        loaded=ChannelNode.from_project_dict(json.loads(json.dumps(node.to_project_dict())))
        assert loaded.turn_radius==node.turn_radius
        assert loaded.turn_radius_is_explicit==node.turn_radius_is_explicit
        assert loaded.turn_radius_source==node.turn_radius_source
        assert loaded.turn_radius_text==node.turn_radius_text


def test_default_radius_is_visible_persistent_and_editable_through_existing_configuration(panel):
    for cells in (row(x="0",y="0"),row(x="20",y="0"),row(x="20",y="20")):
        panel._add_node_row(cells,_skip_undo=True)
    panel._recalculate_geometry()
    nodes=panel._build_nodes_from_table()
    middle=nodes[1]
    assert middle.turn_radius==4.5 and middle.arc_length>0
    assert panel.node_table.item(1,7).text()=="4.5"
    assert not middle.turn_radius_is_explicit and middle.turn_radius_source=="default_3d"
    panel.clear_temporary_turn_radius(nodes)
    assert middle.turn_radius==4.5
    saved=json.loads(json.dumps(panel.to_project_dict(),ensure_ascii=False))
    restored=module.WaterProfilePanel()
    try:
        restored.from_project_dict(saved)
        loaded=restored._build_nodes_from_table()[1]
        assert loaded.turn_radius==4.5 and loaded.turn_radius_source=="default_3d"
        assert not loaded.turn_radius_is_explicit
        group=SimpleNamespace(name="管道A",rows=nodes,row_indices=[1])
        result=restored._apply_pressure_pipe_turn_radius_payload([group],{"管道A":{"turn_R":9.,"force_override":False}})
        assert result["changed_cells"]==1
        edited=restored._build_nodes_from_table()[1]
        assert edited.turn_radius==9. and edited.turn_radius_is_explicit
        assert edited.turn_radius_source=="manual"
    finally:
        restored.close();restored.deleteLater()


@pytest.mark.parametrize("radius,expected,explicit",[("0",4.5,False),("9",9.,True)])
def test_zero_uses_default_and_positive_value_survives_geometry(panel,radius,expected,explicit):
    for cells in (row(x="0",y="0"),row(radius=radius,x="20",y="0"),row(x="20",y="20")):
        panel._add_node_row(cells,_skip_undo=True)
    panel._recalculate_geometry()
    middle=panel._build_nodes_from_table()[1]
    assert middle.turn_radius==expected and middle.turn_radius_is_explicit is explicit
    assert middle.turn_radius_text==(radius if explicit else "")
    assert bool(middle.arc_length)==bool(expected)


def test_default_metadata_keeps_generated_radius_linked_to_edited_diameter():
    node=ProfileNodeCodec(ProfileTableState([ProfileRow("a",row())])).decode()[0]
    data=row(radius="4.5",diameter="2")
    state=ProfileTableState([ProfileRow("a",data,{0:{"_turn_radius_state":module.WaterProfilePanel._turn_radius_row_metadata(node,"4.5")}})])
    restored=ProfileNodeCodec(ProfileTableState.from_dict(json.loads(json.dumps(state.to_dict())))).decode()[0]
    assert restored.turn_radius==6. and not restored.turn_radius_is_explicit
    assert restored.turn_radius_default_diameter==2.


def test_legacy_saved_zero_radius_retains_original_geometry():
    node=ChannelNode.from_project_dict({"structure_type":"有压管道","turn_radius":0.,"section_params":{"D":1.5}})
    assert node.turn_radius==0. and node.turn_radius_is_explicit
    assert node.turn_radius_source=="legacy_saved"


def test_editing_visible_default_radius_to_zero_resets_the_default(panel):
    for cells in (row(x="0",y="0"),row(x="20",y="0"),row(x="20",y="20")):
        panel._add_node_row(cells,_skip_undo=True)
    panel._recalculate_geometry()
    panel.node_table.item(1,7).setText("0")
    panel._recalculate_geometry()
    middle=panel._build_nodes_from_table()[1]
    assert middle.turn_radius==4.5 and middle.turn_radius_source=="default_3d"
    assert not middle.turn_radius_is_explicit and middle.turn_radius_text==""
    assert panel.node_table.item(1,7).text()=="4.5"


def test_existing_pipe_configuration_shows_adopted_default_and_allows_radius_change(panel):
    from test_pressure_pipe_config_dialog_sizing_unit import _make_group, _FakeManager, _make_longitudinal_nodes
    from app_渠系计算前端.water_profile.water_profile_dialogs import PressurePipeConfigDialog
    group=_make_group()
    for node in group.rows:
        node.turn_radius=4.8;node.turn_radius_source="default_3d"
    dialog=PressurePipeConfigDialog(pipe_groups=[group],manager=_FakeManager(group.name,_make_longitudinal_nodes()))
    try:
        widgets=dialog._card_widgets[dialog._group_storage_key(group)]
        assert float(widgets["turn_r_edit"].text())==4.8
        assert float(widgets["turn_n_edit"].text())==3.
        assert "默认采用 R=3D" in widgets["radius_status_label"].text()
        widgets["turn_r_edit"].setText("6.4")
        ok,_=dialog._apply_group_radius(group)
        assert ok
        assert dialog.get_turn_radius_payload()[group.name]["turn_R"]==6.4
        widgets["turn_r_edit"].setText("0")
        ok,_=dialog._apply_group_radius(group)
        assert ok
        reset=dialog.get_turn_radius_payload()[group.name]
        assert reset["reset_default"] and reset["turn_R"]==4.8 and reset["turn_n"]==3.
    finally:
        dialog.close();dialog.deleteLater()
