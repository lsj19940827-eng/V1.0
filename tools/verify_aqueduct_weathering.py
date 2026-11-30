"""Saved TEST projects for foundation-level control of aqueduct column heights."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/aqueduct_weathering_20261019/acceptance"
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LOCALAPPDATA"] = str(OUT / "runtime_cache")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from openpyxl import load_workbook

from tools import verify_section_extensions as base
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames

os.environ["LOCALAPPDATA"] = str(OUT / "runtime_cache")


def asset():
    return {
        "asset_id": "weathering_aqueduct", "name": "人工地层取高 TEST 渡槽",
        "kind": "aqueduct", "section_type": "aqueduct_rectangular",
        "station_start": 100., "station_end": 140.,
        "profile_points": [{"station": 100., "elevation": 10.}, {"station": 140., "elevation": 10.4}],
        "section": {"inner_width": 2., "inner_height": 2., "base_thickness": .3,
                    "wall_thickness_left": .3, "wall_thickness_right": .3},
        "construction": {"working_space_left": 0., "working_space_right": 0.,
                         "bedding_thickness": 0., "bedding_extension": 0.,
                         "target_mode": "restore_terrain", "excavation_slope_left": 0.,
                         "excavation_slope_right": 0.},
    }


def layout(layer):
    return {
        "mode": "explicit", "stations": [110., 130.], "invert_to_column_top_m": .6,
        "foundation_mode": "weathering",
        "weathering_foundation": {
            "bearing_layer": layer, "strong_top_depth_m": .8,
            "strong_bottom_depth_m": 3., "weak_bottom_depth_m": 8.,
            "embedment_m": .5, "foundation_thickness_m": 1.,
        },
        "columns": [
            {"column_id": "left", "name": "左柱", "offset": -2., "width": .4,
             "length": .5, "material": "concrete", "grade": "C30"},
            {"column_id": "right", "name": "右柱", "offset": 2., "width": .4,
             "length": .5, "material": "concrete", "grade": "C30"},
        ],
    }


def main():
    app = QApplication.instance() or QApplication([])
    for name in ("msyh.ttc", "arial.ttf", "simhei.ttf"):
        file = Path("C:/Windows/Fonts") / name
        if file.is_file():
            QFontDatabase.addApplicationFont(str(file))
    app.setFont(QFont("Microsoft YaHei", 9))
    base.OUT = OUT
    cases = []
    for layer, name, expected_heights, expected_volume in (
        ("strong", "强风化持力层_TEST", [6.4, 7.2, 4.6, 5.4], 4.72),
        ("weak", "弱风化持力层_TEST", [8.6, 9.4, 6.8, 7.6], 6.48),
    ):
        route, terrain = base.line(100., 140.), base.ground()
        generated = generate_aqueduct_frames(asset(), terrain, layout=layout(layer), alignment=route)
        members = list(generated["section"]["discrete_components"])
        expected_bottoms = []
        for member, expected in zip(members, expected_heights, strict=True):
            proof = member["frame_height_basis"]
            ground = proof["terrain_elevation"]
            depth = .8 if layer == "strong" else 3.
            base_bottom = ground - depth - .5
            base_top = base_bottom + 1.
            assert math.isclose(proof["height_m"], expected, abs_tol=1e-9)
            assert math.isclose(proof["foundation_bottom_elevation"], base_bottom, abs_tol=1e-9)
            assert math.isclose(proof["foundation_top_elevation"], base_top, abs_tol=1e-9)
            assert math.isclose(member["bottom_elevation"], base_top, abs_tol=1e-9)
            expected_bottoms.append(base_bottom)
            # Explicit TEST footing inputs supplied through the existing manual
            # member interface. This is not a production foundation generator.
            generated["section"]["discrete_components"].append({
                "component_id": "test_foundation_" + member["component_id"],
                "name": "人工指定2m×2m扩大基础 TEST · " + member["name"],
                "scope_category": "foundation", "material": "concrete", "grade": "C30",
                "station_start": proof["station"] - 1., "station_end": proof["station"] + 1.,
                "offset": member["offset"], "width": 2., "bottom_elevation": base_bottom,
                "top_elevation": base_top, "excavate": True,
                "construction": {**{f"working_space_{side}": .25 for side in ("left", "right", "front", "back")},
                                 **{f"excavation_slope_{side}": 0. for side in ("left", "right", "front", "back")},
                                 "bedding_thickness": 0., "bedding_extension": 0.},
            })
        data = base.source(generated, route)
        data["project_name"] = name
        payload, audit = base.save_case(name, data, terrain)
        assert audit["dxf"]["supplementary_quantities"]["saved_hidden_records_exact"]
        assert not audit["dxf"]["supplementary_quantities"]["layouts"]
        actual = sum(row["quantity"] for row in payload["quantity_items"]
                     if row["component_id"].startswith("aqueduct_frame_"))
        assert math.isclose(actual, expected_volume, abs_tol=1e-9)
        foundation_volume = sum(row["quantity"] for row in payload["quantity_items"]
                                if row.get("scope_category") == "foundation" and row["component_id"] == "concrete")
        assert math.isclose(foundation_volume, 16., abs_tol=1e-9)
        # Only columns carry the generated flag. Foundation width and pits
        # were supplied explicitly as separate TEST construction members.
        assert all(row.get("generated_aqueduct_frame") for row in members)
        assert len(members) == 4
        workbook = load_workbook(OUT / name / "测试工程量.xlsx", read_only=True, data_only=True)
        sheet = workbook["渡槽排架柱高"]
        rows = list(sheet.iter_rows(values_only=True))
        assert len(rows) == 5
        assert all(any(isinstance(value, (float, int)) and math.isclose(value, wanted, abs_tol=1e-9)
                       for value in row) for row, wanted in zip(rows[1:], expected_bottoms, strict=True))
        workbook.close()
        editor = base.AqueductFramesDialog(generated, terrain, alignment=route)
        editor.resize(1200, 880)
        editor.show()
        assert editor.preview()
        app.processEvents()
        assert editor.grab().save(str(OUT / name / "地层基础与柱高预览.png"))
        editor.preview_table.horizontalScrollBar().setValue(editor.preview_table.horizontalScrollBar().maximum())
        app.processEvents()
        assert editor.grab().save(str(OUT / name / "基础底顶高程明细.png"))
        editor.reject()
        cases.append({**audit, "bearing_layer": layer, "column_heights_m": expected_heights,
                      "column_concrete_m3": actual, "explicit_test_foundation_concrete_m3": foundation_volume})
    report = {"status": "passed", "notice": "人工地形及假定地层，仅用于软件流程和公式核验；未计算实际工程",
              "formula": "base_bottom=ground-layer_top_depth-embedment; column_bottom=base_bottom+foundation_thickness; height=column_top-column_bottom",
              "cases": cases}
    target = OUT / "验收回读.json"
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    target.write_text(serialized, encoding="utf8")
    assert json.loads(target.read_text(encoding="utf8")) == json.loads(serialized)
    print(json.dumps({"status": "passed", "projects": [x["project"] for x in cases],
                      "volumes_m3": [x["column_concrete_m3"] for x in cases]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
