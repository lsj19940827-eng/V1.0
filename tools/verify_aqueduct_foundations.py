"""Full generated columns, spread footings, pits and saved drawing acceptance."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/aqueduct_foundations_20261019/acceptance"
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from openpyxl import load_workbook

from tools import verify_section_extensions as base
from tools.verify_aqueduct_weathering import asset, layout
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames

os.environ["LOCALAPPDATA"] = str(OUT / "runtime_cache")


def foundation_config():
    return {"enabled": True, "length_m": 2., "width_m": 2., "material": "concrete", "grade": "C25",
            "pit_construction": {**{f"working_space_{side}": .25 for side in ("left", "right", "front", "back")},
                                 **{f"excavation_slope_{side}": 0. for side in ("left", "right", "front", "back")},
                                 "bedding_thickness": 0., "bedding_extension": 0.}}


def main():
    app = QApplication.instance() or QApplication([])
    for name in ("msyh.ttc", "arial.ttf", "simhei.ttf"):
        path = Path("C:/Windows/Fonts") / name
        if path.is_file(): QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont("Microsoft YaHei", 9))
    base.OUT = OUT
    cases = []
    for layer, name, expected_columns, expected_cut, expected_backfill in (
        ("strong", "强风化扩大基础_TEST", 4.96, 40., 23.52),
        ("weak", "弱风化扩大基础_TEST", 6.72, 95., 76.76),
    ):
        route, ground = base.line(100., 140.), base.ground()
        config = layout(layer); config["foundation"] = foundation_config()
        generated = generate_aqueduct_frames(asset(), ground, layout=config, alignment=route)
        members = generated["section"]["discrete_components"]
        columns = [row for row in members if row.get("generated_aqueduct_frame")]
        footings = [row for row in members if row.get("generated_aqueduct_foundation_member")]
        assert len(columns) == len(footings) == 4 and len(members) == 8
        assert math.isclose(sum(row["width"]*(row["station_end"]-row["station_start"])*(row["top_elevation"]-row["bottom_elevation"])
                                for row in footings), 16., abs_tol=1e-8)
        data = base.source(generated, route); data["project_name"] = name
        payload, audit = base.save_case(name, data, ground)
        column_ids = {row["component_id"] for row in columns}
        column_volume = sum(row["quantity"] for row in payload["quantity_items"] if row["component_id"] in column_ids)
        footing_rows = [row for row in payload["rows"] if row.get("generated_aqueduct_foundation")]
        foundation_volume = sum(row["concrete_volume"] for row in footing_rows)
        excavation = sum(row["excavation_volume"] for row in footing_rows)
        backfill = sum(row["backfill_volume"] for row in footing_rows)
        for actual, expected in ((column_volume, expected_columns), (foundation_volume, 16.),
                                 (excavation, expected_cut), (backfill, expected_backfill)):
            assert math.isclose(actual, expected, abs_tol=1e-7), (name, actual, expected)
        assert len(footing_rows) == 4
        assert audit["dxf"]["supplementary_quantities"]["saved_hidden_records_exact"]
        assert not audit["dxf"]["supplementary_quantities"]["layouts"]
        wb = load_workbook(OUT/name/"测试工程量.xlsx", read_only=True, data_only=True)
        assert wb["排架扩大基础"].max_row == 5
        wb.close()
        editor = base.AqueductFramesDialog(generated, ground, alignment=route)
        editor.resize(1220, 900); editor.show(); assert editor.preview()
        app.processEvents(); assert editor.grab().save(str(OUT/name/"柱与扩大基础预览.png"))
        editor.preview_table.horizontalScrollBar().setValue(editor.preview_table.horizontalScrollBar().maximum())
        app.processEvents(); assert editor.grab().save(str(OUT/name/"扩大基础尺寸与混凝土预览.png"))
        editor.reject()
        cases.append({**audit, "bearing_layer": layer, "column_concrete_m3": column_volume,
                      "foundation_concrete_m3": foundation_volume, "foundation_pit_excavation_m3": excavation,
                      "foundation_pit_backfill_m3": backfill, "foundation_count": 4,
                      "foundation_dimensions_m": [2., 2., 1.], "generated_from_user_dimensions": True})
    report = {"status": "passed", "notice": "人工倾斜地形与显式TEST参数，仅验证软件，不是实际工程重算",
              "earthwork_policy": "independent_sections", "associated_pier_excluded_from_pit_fill": True,
              "cases": cases}
    target = OUT/"验收回读.json"
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    target.write_text(text, encoding="utf8"); assert json.loads(target.read_text(encoding="utf8")) == json.loads(text)
    print(json.dumps({"status": "passed", "projects": [row["project"] for row in cases],
                      "foundation_concrete_m3": [row["foundation_concrete_m3"] for row in cases],
                      "pit_excavation_m3": [row["foundation_pit_excavation_m3"] for row in cases],
                      "pit_backfill_m3": [row["foundation_pit_backfill_m3"] for row in cases]}, ensure_ascii=False))


if __name__ == "__main__": main()
