"""Saved curve sampling notes distinguish new sections from historical fixed grids."""
from copy import deepcopy

import ezdxf
from openpyxl import load_workbook
import pytest

from 土石方计算.io.workbench_drawings import save_dxf, save_xlsx, section_sampling_note
from test_section_workbench_drawings import payload


def sampling_payload(contract):
    source=payload()
    source["inputs"]["accuracy"]={"sampling_mode":"fixed","profile_step":20.,"overlap_policy":"independent_sections"}
    source["inputs"]["fixed_sampling_contract"]=contract
    source["validation"]={"sampling_mode":"fixed","fixed_sampling_contract":contract}
    if contract=="route_grid_curves_2":
        source["validation"]["curve_sampling"]={"enabled":True,"max_turn_angle_deg":5.,
            "max_chord_height_m":.05,"arc_count":1,"curve_station_count":3,
            "added_station_count":1,"added_section_count":1}
        for section in source["sections"]:
            section["sampling_reasons"]=["route_grid"]
            section["curve_added"]=False
        source["sections"][1].update(sampling_reasons=["curve_midpoint","curve_subdivision"],curve_added=True)
    return source


@pytest.mark.parametrize("contract",["route_grid_1","route_grid_curves_2"])
def test_workbook_preserves_sampling_basis_and_records_curve_added_sections(tmp_path,contract):
    source=sampling_payload(contract);original=deepcopy(source)
    path=tmp_path/(contract+".xlsx")
    save_xlsx(source,path)
    saved=load_workbook(path,read_only=True,data_only=True)
    try:
        summary=dict(saved["工程量汇总"].values)
        explanation=dict(saved["计算说明"].values)
        assert summary["断面间距与方法"]==section_sampling_note(source)==explanation["采样方式"]
        rows=list(saved["断面面积"].values)
        assert len(rows)==len(source["sections"])+1
        if contract=="route_grid_curves_2":
            assert "常规最大间距20m，弯道自动加密，平均断面法" in explanation["采样方式"]
            assert "弯道新增断面参与算量和包络" in explanation["采样方式"]
            assert explanation["常规最大断面间距m"]==20.
            assert explanation["弯道新增断面数"]==1
            assert "5°" in explanation["弯道布站控制"] and "0.05m" in explanation["弯道布站控制"]
            assert rows[0][-2:]==("布站依据","弯道新增断面")
            assert rows[2][-2:]==("圆弧中点MC；弯道加密","是")
            assert rows[1][-1]=="否"
        else:
            assert explanation["采样方式"]=="固定间距20m，平均断面法。沿线路统一布置，仅在结构和材料起止处补必要断面。"
            assert "弯道" not in explanation["采样方式"]
            assert "常规最大断面间距m" not in explanation
            assert len(rows[0])==9
    finally:
        saved.close()
    assert source==original


@pytest.mark.parametrize("contract",["route_grid_1","route_grid_curves_2"])
def test_dxf_sampling_note_and_metadata_match_saved_contract(tmp_path,contract):
    source=sampling_payload(contract);original=deepcopy(source)
    path=tmp_path/(contract+".dxf")
    audit=save_dxf(source,path,paper="A3",include_plan=False)
    assert audit["saved_reopened"] and audit["audit_errors"]==0
    saved=ezdxf.readfile(path)
    for layout in saved.layouts:
        if layout.name=="Model":continue
        footer=[e for e in layout.query("MTEXT") if e.has_xdata("QX_DRAWING_META")]
        assert len(footer)==1
        hidden=[tag.value for tag in footer[0].get_xdata("QX_DRAWING_META") if tag.code==1000]
        assert "fixed_sampling_contract="+contract in hidden
        text=footer[0].plain_text()
        if contract=="route_grid_curves_2":
            assert "弯道新增断面参与算量和包络" in text
            assert "sampling_policy=route_grid_with_curve_sections" in hidden
            assert "curve_sampling.added_section_count=1" in hidden
        else:
            assert "弯道" not in text
            assert not any(value.startswith("curve_sampling.") for value in hidden)
    assert source==original
