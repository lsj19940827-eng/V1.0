"""Read saved Shuangqiao sections, integrate independently, then reopen the UI."""
from __future__ import annotations

from copy import deepcopy
import argparse
import gc
import json
import math
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8")
from calculate_shuangqiao_earthwork import OUT, DELIVERY, VOLUMES, read, write, sha
EVIDENCE = OUT / "验收证据"


def audit_quantities():
    from shapely.geometry import box, shape
    payload = read(OUT / "当前计算结果.json")
    scope = read(OUT / "计算范围与施工依据.json")
    sections = {row["section_id"]: row for row in payload["sections"]}
    assert len(sections) == len(payload["sections"])
    for asset in payload["rows"]:
        a,b=asset["station_start"],asset["station_end"]
        expected=sorted({a,b,*[10.*i for i in range(math.ceil(a/10.),math.floor(b/10.)+1) if a<10.*i<b]})
        actual=sorted({section["station"] for section in sections.values() if section["asset_id"]==asset["asset_id"]})
        assert len(actual)==len(expected) and all(math.isclose(x,y,abs_tol=1e-7) for x,y in zip(actual,expected)), "断面不是沿原路线0桩起算的统一10m网格"
        cells=sorted((s for s in payload["segments"] if s["asset_id"]==asset["asset_id"]),key=lambda s:s["station_start"])
        assert math.isclose(cells[0]["station_start"],a,abs_tol=1e-7)
        assert math.isclose(cells[-1]["station_end"],b,abs_tol=1e-7)
        assert all(math.isclose(x["station_end"],y["station_start"],abs_tol=1e-7) for x,y in zip(cells,cells[1:])), "区间有漏段或重复"
    excluded = payload["excluded_assets"]
    assert len(excluded) == 1 and excluded[0]["construction_method"] == "定向钻"
    left, right = excluded[0]["station_start"], excluded[0]["station_end"]
    errors = {key: 0. for key in VOLUMES}
    sum_volume = {key: 0. for key in VOLUMES}
    for segment in payload["segments"]:
        assert segment["integration_rule"] == "average_end_sections"
        a, b = segment["station_start"], segment["station_end"]
        assert 0. < b-a <= 10. + 1e-7
        assert not (a < right-1e-7 and b > left+1e-7)
        start, end = [sections[segment[k]] for k in ("start_section_id", "end_section_id")]
        expected = {}
        for role, key in (("excavation", "excavation_volume"), ("backfill", "backfill_volume"), ("embankment", "embankment_volume")):
            areas = []
            for section in (start, end):
                assert abs(section.get("curvature_right", 0.)) < 1e-12
                geometry = shape(section["roles"][role]["geometry"])
                assert geometry.is_valid
                areas.append(geometry.area)
                assert math.isclose(geometry.area, section["roles"][role]["area"], abs_tol=1e-7)
            expected[key] = (b-a)*sum(areas)/2
        expected["total_fill_volume"] = expected["backfill_volume"] + expected["embankment_volume"]
        for key in VOLUMES:
            errors[key] = max(errors[key], abs(expected[key]-segment[key]))
            assert math.isclose(expected[key], segment[key], rel_tol=1e-10, abs_tol=1e-6)
            sum_volume[key] += expected[key]
    dimensions = []
    for section in sections.values():
        pipe = section["structure_geometry"]["pipes"][0]
        diameter = pipe["outer_diameter"]
        floor = section["construction_floor"]
        assert diameter in {.9, .6} and pipe["earthwork_envelope_only"]
        assert math.isclose(floor[-1][0]-floor[0][0], diameter+1.6, abs_tol=1e-7)
        assert math.isclose(floor[0][1], pipe["outer_bottom"]-.2, abs_tol=1e-7)
        measured = shape(section["construction_geometry"]["measured"])
        assert not measured.is_empty and measured.is_valid
        assert math.isclose(measured.bounds[2]-measured.bounds[0], diameter+1.6, abs_tol=1e-7)
        assert math.isclose(measured.bounds[0], floor[0][0], abs_tol=1e-7)
        assert math.isclose(measured.bounds[2], floor[-1][0], abs_tol=1e-7)
        assert math.isclose(measured.bounds[1], pipe["outer_bottom"]-.2, abs_tol=1e-7)
        expected_top=pipe["outer_bottom"]+(pipe["axis_elevation"]-pipe["outer_bottom"])*.5
        assert math.isclose(measured.bounds[3],expected_top,abs_tol=1e-7)
        pipe_outer = shape(section["structure_geometry"]["outer"])
        expected_bedding = box(floor[0][0], pipe["outer_bottom"]-.2,
            floor[-1][0], expected_top).difference(pipe_outer)
        assert measured.symmetric_difference(expected_bedding).area < 1e-7
        assert section.get("material_areas", {}).get("concrete", 0.) == 0.
        if not any(row["outer_diameter"] == diameter for row in dimensions):
            dimensions.append({"outer_diameter": diameter, "trench_bottom_width": floor[-1][0]-floor[0][0],
                "base_depth_below_pipe_bottom": .2, "support_angle_degrees": 120.,
                "derived_cradle_bottom_width": measured.bounds[2]-measured.bounds[0]})
    for key in VOLUMES:
        assert math.isclose(sum_volume[key], payload[key], rel_tol=1e-10, abs_tol=1e-6)
    length = math.fsum(s["length"] for s in payload["segments"])
    assert math.isclose(length, scope["included_length_m"], abs_tol=1e-6)
    assert all(sha(p) == digest for p, digest in scope["source_sha256"].items())
    result = {"status": "PASS", "input_hash": payload["input_hash"],
        "payload_sha256": sha(OUT / "当前计算结果.json"), "section_count": len(sections),
        "segment_count": len(payload["segments"]), "included_length_m": length,
        "excluded_length_m": right-left, "independent_volumes_m3": sum_volume,
        "max_segment_error_m3": errors, "all_sections_match_user_dimensions": True,
        "all_sections_match_unified_10m_route_grid":True,"integration_ranges_complete_without_overlap_or_gap":True,
        "dimensions": dimensions, "source_files_unchanged": True,
        "method": "独立读取保存断面多边形面积，按每段长度乘两端断面均值重算全部积分段"}
    write(EVIDENCE / "挖填量与施工几何独立核对.json", result)
    previous_path = ROOT / "outputs/双桥支管有压管道挖填_10m_20261016/当前计算结果.json"
    if previous_path.is_file():
        previous = read(previous_path)
        old_sections = {(s["asset_id"], s["station"], s["side"]): s for s in previous["sections"]}
        new_sections = {(s["asset_id"], s["station"], s["side"]): s for s in payload["sections"]}
        assert old_sections.keys() == new_sections.keys()
        max_excavation_change = 0.
        max_occupancy_balance_error = 0.
        for key, current in new_sections.items():
            old = old_sections[key]
            assert current["design_elevation"] == old["design_elevation"]
            assert current["construction_floor"] == old["construction_floor"]
            excavation_change = abs(current["roles"]["excavation"]["area"]-old["roles"]["excavation"]["area"])
            assert excavation_change < 1e-7
            added_bedding = current["material_areas"]["bedding"]-old["material_areas"]["bedding"]
            reduced_backfill = old["roles"]["backfill"]["area"]-current["roles"]["backfill"]["area"]
            assert added_bedding > 0 and abs(added_bedding-reduced_backfill) < 1e-7
            max_excavation_change = max(max_excavation_change, excavation_change)
            max_occupancy_balance_error = max(max_occupancy_balance_error, abs(added_bedding-reduced_backfill))
        delta = {key: payload[key]-previous[key] for key in (*VOLUMES, "bedding_volume")}
        assert abs(delta["excavation_volume"]) < 1e-6
        assert abs(delta["bedding_volume"]+delta["backfill_volume"]) < 1e-6
        write(EVIDENCE / "垫层修正前后对照.json", {"status": "PASS", "input_hash": payload["input_hash"],
            "payload_sha256": sha(OUT / "当前计算结果.json"), "previous_payload_sha256": sha(previous_path),
            "revision": "垫层由包角弦宽修正为铺满整个槽底工作面；管轴、开挖槽形及排除范围保持本次设计输入",
            "before_m3": {k:previous[k] for k in (*VOLUMES, "bedding_volume")},
            "after_m3": {k:payload[k] for k in (*VOLUMES, "bedding_volume")}, "delta_m3": delta,
            "checked_sections": len(new_sections), "max_excavation_area_change_m2": max_excavation_change,
            "max_added_bedding_vs_reduced_backfill_error_m2": max_occupancy_balance_error})
    print(json.dumps(result, ensure_ascii=False), flush=True)


def reopen_panel():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont, QFontDatabase
    from matplotlib import rcParams
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    rcParams["font.sans-serif"] = ["Microsoft YaHei"]
    rcParams["axes.unicode_minus"] = False
    app = QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    destination = EVIDENCE / "搬移后重开"
    destination.mkdir(parents=True, exist_ok=True)
    project_path = DELIVERY / "算量工程.qxproj"
    relocated = destination / project_path.name
    shutil.copy2(project_path, relocated)
    resources = project_path.with_name(project_path.name + ".resources")
    shutil.copytree(resources, relocated.with_name(relocated.name + ".resources"), dirs_exist_ok=True)
    snapshot = ProjectCodec.read(str(relocated))
    state = snapshot["earthwork_panel"]
    assert state["result_status"] == "READY" and not state.get("resource_issues")
    assert state["settings"]["sampling_mode"] == "fixed" and state["settings"]["profile_step"] == 10.
    panel = SectionWorkbenchPanel()
    screenshots = []
    try:
        panel.resize(1800, 1120)
        panel.from_project_dict(state)
        del snapshot, state
        gc.collect()
        panel.show()
        app.processEvents()
        assert panel._valid and panel.export_button.isEnabled()
        assert panel.table.rowCount() == 3
        for index, station in enumerate((3000., 4917.013393476722, 9000.), 1):
            choices = [(i, a) for i, (_, a) in enumerate(panel._all_assets())
                if a["station_start"] <= station <= a["station_end"]]
            row, asset = choices[0]
            panel.table.selectRow(row)
            app.processEvents()
            position = min(range(len(panel._records)), key=lambda i: abs(panel._records[i]["station"]-station))
            panel.slider.setValue(position)
            panel.canvas.draw()
            app.processEvents()
            section = panel._records[position]
            image = EVIDENCE / f"工作台重开_{index:02d}_K{section['station']:.3f}.png"
            assert panel.grab().save(str(image))
            screenshots.append({"path": str(image), "station": section["station"], "asset_id": asset["asset_id"]})
            if index in (2, 3):
                pipe = section["structure_geometry"]["pipes"][0]
                floor = section["construction_floor"]
                axes = panel.figure.axes[0]
                axes.set_xlim(floor[0][0]-.4, floor[-1][0]+.4)
                axes.set_ylim(pipe["outer_bottom"]-.45, pipe["outer_top"]+.4)
                diameter_label = "DN900" if pipe["outer_diameter"] == .9 else "DN600"
                axes.set_title(f"{diameter_label} K{section['station']:.3f} 垫层局部核对：铺满槽底工作面")
                panel.canvas.draw()
                detail = EVIDENCE / f"垫层局部核对_{diameter_label}.png"
                panel.figure.savefig(str(detail), dpi=180)
                screenshots[-1]["bedding_detail"] = str(detail)
        panel.view_combo.setCurrentIndex(panel.view_combo.findData("profile"))
        panel.canvas.draw()
        app.processEvents()
        image = EVIDENCE / "工作台重开_纵断面.png"
        assert panel.grab().save(str(image))
        result = {"status": "PASS", "project_sha256": sha(project_path), "relocated_project": str(relocated),
            "payload_sha256":sha(OUT / "当前计算结果.json"),
            "relocated_project_sha256": sha(relocated), "input_hash": panel._result["input_hash"],
            "native_workbench_current_and_exportable": bool(panel._valid and panel.export_button.isEnabled()),
            "all_resource_references_restored": True, "section_count": len(panel._result["sections"]),
            "screenshots": screenshots, "profile_screenshot": str(image)}
        write(EVIDENCE / "真实工作台搬移重开验收.json", result)
        print("实际工作台搬移重开通过，10m设置、施工断面和纵断面已保存。", flush=True)
    finally:
        panel.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def finalize():
    summary = read(OUT / "计算摘要.json")
    payload = read(OUT / "当前计算结果.json")
    geometric=read(EVIDENCE / "挖填量与施工几何独立核对.json")
    native=read(EVIDENCE / "真实工作台搬移重开验收.json")
    for evidence in (geometric,native):
        assert evidence["status"]=="PASS" and evidence["input_hash"]==payload["input_hash"]
        assert evidence["payload_sha256"]==sha(OUT / "当前计算结果.json")
    assert native["project_sha256"]==sha(DELIVERY / "算量工程.qxproj")
    assert (DELIVERY / "工程量.xlsx").is_file()
    workbook=read(EVIDENCE / "工程量表/workbook_verification.json")
    assert workbook["passed"] and workbook["outputSha256"]==sha(DELIVERY / "工程量.xlsx")
    assert workbook["inputSha256"]==sha(OUT / "工作簿数据.json")
    provenance=read(OUT / "工作簿数据.json")["provenance"]
    assert provenance["payloadSha256"]==sha(OUT / "当前计算结果.json")
    assert provenance["payloadInputHash"]==payload["input_hash"]
    assert provenance["sourceContextSha256"]==sha(OUT / "计算范围与施工依据.json")
    assert summary["input_hash"]==payload["input_hash"]
    assert all(sha(path)==digest for path,digest in summary["source_sha256"].items())
    q = summary["volumes"]
    text = ["双桥支管有压管道挖填成果", "",
        f"线路全长：{summary['total_route_length_m']:,.3f}m。计量长度：{summary['included_length_m']:,.3f}m。",
        f"不计遂广定向钻K3+996.898～K4+091.916，长度{summary['excluded_length_m']:.3f}m；原表无顶管。",
        "程序已固化：顶管、定向钻均不计算天然开挖、周边回填、新增填筑。",
        f"沿路线0桩起算统一10m平均断面法，仅在非开挖和变径等结构/材料界面补必要断面；{summary['section_count']}个断面、{summary['segment_count']}个积分段。", "",
        "参数：管外径0.9m/0.6m；纵剖为用户确认的管中心线；开挖坡比1:1。",
        "工作面：从管外壁两侧各量0.8m，槽底宽分别2.5m和2.2m。",
        "垫层：铺满整个槽底工作面，DN900段宽2.5m、DN600段宽2.2m；120°包角控制顶面高程，基底位于管外底以下0.20m，扣除与管外包络重合部分。",
        "按真实管外包络扣除管体及管基占位，再回填至原地面。未假设管壁厚度，管材工程量未计。", ""]
    text.extend(["本次轴线："+Path(summary["axis_source"]["profile_dwg"]).name,
        "纵剖源文件SHA256："+summary["axis_source"]["profile_sha256"],
        "垫层包角与管外底以下厚度可在施工参数中修改，修改后重新计算，设置随工程保存。", ""])
    text.extend(f"{label}：{q[key]:,.3f} m³" for key, label in zip(VOLUMES, ("天然开挖", "结构周边回填", "新增填筑", "总填方")))
    text.extend(["", "工程量.xlsx：汇总、分项、全部分段积分、断面面积、排除清单和施工依据。",
        "施工断面.dxf：可编辑平面、纵断面和全部计算施工横断面。",
        "算量工程.qxproj：在主程序打开，保留10m设置、设计资料、地形及本次结果。搬移时携带同名资源目录。",
        "资料范围：本次仅计算有压管道挖填。阀井、镇墩、支护、管道安装、弃渣运输等未纳入。无地层数据，天然挖方不拆分土方和石方。", ""])
    (DELIVERY / "先读_双桥挖填成果.txt").write_text("\n".join(text), encoding="utf8")
    write(DELIVERY / "施工参数与计量范围.json", read(OUT / "计算范围与施工依据.json"))
    files = [{"path": str(path.relative_to(DELIVERY)), "size": path.stat().st_size, "sha256": sha(path)}
        for path in sorted(DELIVERY.rglob("*")) if path.is_file() and path.name != "成果清单.json"]
    write(DELIVERY / "成果清单.json", {"status": "READY", "input_hash": payload["input_hash"],
        "calculation_contract": payload["calculation_contract"], "sampling_mode": "fixed", "profile_step_m": 10.,
        "scope": "双桥支管有压管道明挖段全线，顶管/定向钻按规则排除", "quantities": q,
        "included_length_m": summary["included_length_m"], "excluded_length_m": summary["excluded_length_m"],
        "section_count": summary["section_count"], "segment_count": summary["segment_count"],
        "native_reopen_passed": True, "independent_integration_passed": True, "files": files})
    print("双桥有压管道成果与验收文件清单已完成。", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("quantity", "panel", "finalize"))
    args = parser.parse_args()
    {"quantity": audit_quantities, "panel": reopen_panel, "finalize": finalize}[args.stage]()
