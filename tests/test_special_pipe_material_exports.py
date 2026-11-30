"""Length-material exports preserve unlocated identity and soil geometry truth."""
from copy import deepcopy
import csv

import ezdxf
from openpyxl import load_workbook
import pytest
from shapely.geometry import box, mapping

from test_section_workbench_drawings import payload as geometry_payload
from 土石方计算.io.section_exporter import _csv
from 土石方计算.io.workbench_drawings import save_dxf,save_xlsx,special_material_scope_note


def length_payload():
    source=geometry_payload()
    source.update(concrete_volume=7.,bedding_volume=2.,all_concrete_volume=10.)
    source["rows"][0].update(concrete_volume=99.,bedding_volume=9.,
        material_quantity_basis="soil_geometry_reference",special_material_group_id="g")
    component={"component_id":"pipe_seat","name":"混凝土管座","material":"concrete",
        "grade":"C20F50","unit":"m3","rate":.3,"quantity":3.}
    item={**component,"measurement_mode":"length","group_id":"g","record_id":"paddy",
        "route_id":"r","asset_id":"A","asset_name":"测试管段","scheme_title":"跨水田",
        "length_m":10.,"station_start":None,"station_end":None,"special_addition_quantity":3.}
    source["quantity_items"]=[item]
    source["special_pipe_material_items"]=[deepcopy(item)]
    group={"group_id":"g","route_id":"r","asset_id":"A","name":"测试管段","mode":"length",
        "available_length_m":100.,"special_length_m":10.,"general_length_m":90.,
        "soil_basis_label":"原桩号特殊构造及实际地形","scope_note":"土方沿用原依据",
        "rows":[{"record_id":"paddy","scheme_id":"paddy","scheme_title":"跨水田","length_m":10.,
            "components":[deepcopy(component)]}]}
    row={**group["rows"][0],"group_id":"g","route_id":"r","asset_id":"A",
        "asset_name":"测试管段","title":"跨水田"}
    source["special_pipe_materials"]={"schema":"special_pipe_materials_1.0","length_mode_active":True,
        "groups":[group],"rows":[row],"adjustments":[{"group_id":"g","route_id":"r","asset_id":"A",
            "component_id":"bedding","name":"一般砂床","material":"sand","grade":"","unit":"m3",
            "baseline_quantity":10.,"deducted_quantity":1.,"added_quantity":0.,"final_quantity":9.}]}
    outer=box(-.6,0.,.6,1.2)
    source["special_pipe_material_sections"]=[{"group_id":"g","record_id":"paddy","scheme_id":"paddy",
        "asset_id":"A","title":"跨水田","length_m":10.,"geometry":{"outer":mapping(outer),
            "net_void":mapping(box(-.5,.1,.5,1.1)),
            "pipe_seat":mapping(box(-.8,-.2,.8,.35).difference(outer)),
            "foundation_replacement":mapping(box(-1.,-.8,1.,-.2))}}]
    return source


def test_length_xlsx_has_no_false_stations_and_separates_adopted_and_soil_materials(tmp_path):
    source=length_payload();before=deepcopy(source);path=tmp_path/"长度材料.xlsx"
    # A bad generic caller's station defaults must never locate a length item.
    source["quantity_items"][0].update(station_start=123.,station_end=133.)
    before=deepcopy(source)
    audit=save_xlsx(source,path)
    assert audit["saved_reopened"] and source==before
    saved=load_workbook(path,data_only=True,read_only=True)
    try:
        rows=list(saved["特殊管段材料明细"].values)
        item=dict(zip(rows[0],rows[1]))
        assert item["位置状态"]=="未定位" and item["起点m"] is None and item["终点m"] is None
        assert item["长度m"]==10. and item["每米用量"]==.3 and item["采用后数量"]==3.
        quantities=list(saved["材料构件工程量"].values)
        final=dict(zip(quantities[0],quantities[1]))
        assert final["起点m"] is None and final["终点m"] is None
        assert final["工程量"]==3. and final["材料填写方式"]=="length"
        assert "土方依据材料分段" in saved.sheetnames
        assert "材料构件分段明细" not in saved.sheetnames
        physical=list(saved["分项工程量"].values)
        assert "土方几何基准" in physical[0][8]
        assert physical[1][8]==99.
        summary=dict(list(saved["工程量汇总"].values))
        assert summary["结构混凝土"]==7.
        assert "材料与土方采用依据" in summary
        replacement=list(saved["特殊构造替换汇总"].values)
        r=dict(zip(replacement[0],replacement[1]))
        assert (r["一般基准量"],r["一般构造扣减量"],r["特殊构造增加量"],r["采用后数量"])==(10.,1.,0.,9.)
    finally:saved.close()


def test_length_dxf_has_editable_unlocated_standard_geometry_and_length_list(tmp_path):
    source=length_payload();before=deepcopy(source);path=tmp_path/"长度材料.dxf"
    audit=save_dxf(source,path,include_plan=False,include_profile=False)
    assert source==before and audit["audit_errors"]==0
    special=audit["special_pipe_materials"]
    assert special["standard_section_count"]==1 and special["length_record_count"]==1
    assert special["saved_texts_exact"] and special["no_fictitious_station"]
    views=[v for v in audit["detail_views"] if v.get("geometry_origin")=="unlocated_standard_material_section"]
    assert len(views)==1 and views[0]["station"] is None
    saved=ezdxf.readfile(path)
    pages=[layout for layout in saved.layouts if layout.name.startswith("特殊构造")]
    assert pages
    notes="\n".join(entity.plain_text() for layout in pages for entity in layout.query("MTEXT"))
    assert "典型构造（未定位）" in notes and "L=10m" in notes
    assert "桩号 0.000" not in notes and "K0+" not in notes
    tagged=[e for e in saved.modelspace() if e.has_xdata("QX_DRAWING_VIEW") and
        e.get_xdata("QX_DRAWING_VIEW")[0].value==views[0]["view_id"]]
    assert any(e.dxftype()=="HATCH" for e in tagged)
    assert not any(e.dxftype()=="TEXT" and "▽" in e.dxf.text for e in tagged)
    assert audit["supplementary_quantities"]["saved_hidden_records_exact"]


def test_length_csv_flags_physical_columns_and_does_not_create_length_sections(tmp_path):
    source=length_payload();before=deepcopy(source);path=tmp_path/"逐桩.csv"
    audit=_csv(source,path,"sections")
    assert audit["saved_record_count_exact"] and source==before
    with path.open(encoding="utf-8-sig",newline="") as stream:rows=list(csv.reader(stream))
    assert any(row and row[0]=="材料与土方采用依据" for row in rows)
    header=next(row for row in rows if row and row[0]=="断面编号")
    assert any("混凝土（土方几何基准）" in value for value in header)
    records=rows[rows.index(header)+1:]
    assert len(records)==len(source["sections"])
    assert [float(row[2]) for row in records]==[0.,5.,10.]


def test_station_only_block_does_not_label_outputs_as_length_materials():
    source=length_payload()
    source["special_pipe_materials"]["length_mode_active"]=False
    assert special_material_scope_note(source)==""


def test_actual_calculator_length_overlay_exports_adopted_totals_and_unlocated_standard(tmp_path):
    from test_section_workbench_trenchless_scope import pipe,network,terrain,FIXED
    from 土石方计算.services.special_pipe_materials import list_special_material_groups,apply_length_materials
    from 土石方计算.services.workbench_calculator import calculate_workbench
    source={"networks":[network([pipe("pipe",0.,50.)])]}
    group=list_special_material_groups(source)[0]
    modified=apply_length_materials(source,group["group_id"],[{"scheme_id":"tzk_pipe_paddy","length_m":5.,
        "overrides":{"construction.pipe_seat.base_thickness":.2,"construction.pipe_seat.extension":.2,
            "construction.foundation_replacement_width":3.,"construction.foundation_replacement.side_slope":.5}}])
    _,baseline=calculate_workbench(terrain(),source,accuracy=FIXED)
    _,adopted=calculate_workbench(terrain(),modified,accuracy=FIXED)
    assert adopted["excavation_volume"]==baseline["excavation_volume"]
    assert adopted["backfill_volume"]==baseline["backfill_volume"]
    xlsx=tmp_path/"实际材料结果.xlsx";dxf=tmp_path/"实际材料结果.dxf"
    save_xlsx(adopted,xlsx)
    audit=save_dxf(adopted,dxf,include_profile=False,include_plan=False)
    assert audit["special_pipe_materials"]["standard_section_count"]==1
    wb=load_workbook(xlsx,read_only=True,data_only=True)
    try:
        summary=dict(list(wb["工程量汇总"].values))
        assert summary["全部已计混凝土（含分项构件）"]==pytest.approx(adopted["all_concrete_volume"])
        assert summary["结构混凝土（土方几何基准）"]==pytest.approx(adopted["concrete_volume"])
        records=list(wb["材料构件工程量"].values)
        rows=[dict(zip(records[0],row)) for row in records[1:]]
        assert sum(row["工程量"] for row in rows if row["材料"]=="concrete")==pytest.approx(adopted["all_concrete_volume"])
        unlocated=[row for row in rows if row["材料填写方式"]=="length"]
        assert unlocated and all(row["起点m"] is None and row["终点m"] is None for row in unlocated)
        assert any(row["材料"]=="rockfill" for row in unlocated)
    finally:wb.close()
