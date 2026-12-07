"""单算面板 Word 仅当前工况附图隔离及导出单位回归。"""

from __future__ import annotations

import csv
import io
import os
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from docx import Document
from matplotlib import image as mpimg
import pytest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.aqueduct.panel import AqueductPanel
from app_渠系计算前端.open_channel.panel import OpenChannelPanel
from app_渠系计算前端.tunnel.panel import TunnelPanel
from 土石方计算.io.section_exporter import METHOD, export_section_result


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def _read_docx_text_and_last_image_shape(path):
    doc = Document(path)
    parts = [p.text for p in doc.paragraphs if p.text]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" ".join(cell.text for cell in row.cells))
    with zipfile.ZipFile(path) as archive:
        media = sorted(name for name in archive.namelist() if name.startswith("word/media/"))
        assert len(media) >= 2, f"Word 未嵌入断面附图: {media}"
        raw = archive.read(media[-1])
    height, width = mpimg.imread(io.BytesIO(raw), format="png").shape[:2]
    return "\n".join(parts), raw, (width, height)


def test_tunnel_word_export_current_scope_isolates_figure_and_preserves_index_with_failed_case(app, tmp_path):
    panel = TunnelPanel()
    try:
        panel.Q_edit.setText("")  # 工况1故意失败
        panel._add_case()
        panel.Q_edit.setText("10.0")  # 工况2成功
        panel._add_case()
        panel.Q_edit.setText("4.25")  # 工况3成功
        panel._calculate()
        panel._switch_case(1)  # 选中工况2 (Q=10.0)

        cur_path = tmp_path / "tunnel_current.docx"
        all_path = tmp_path / "tunnel_all.docx"
        panel._word_export_scope = "current"
        panel._build_word_report(str(cur_path))
        panel._word_export_scope = "all"
        panel._build_word_report(str(all_path))

        cur_text, cur_bytes, (cur_w, cur_h) = _read_docx_text_and_last_image_shape(cur_path)
        all_text, all_bytes, (all_w, all_h) = _read_docx_text_and_last_image_shape(all_path)

        assert "10.000" in cur_text and "4.250" not in cur_text
        assert "10.000" in all_text and "4.250" in all_text
        assert cur_bytes != all_bytes
        assert all_w / all_h > (cur_w / cur_h) * 1.5
    finally:
        panel.close()


def test_aqueduct_word_export_current_scope_isolates_figure(app, tmp_path):
    panel = AqueductPanel()
    try:
        panel.Q_edit.setText("10.0")
        panel._add_case()
        panel.Q_edit.setText("4.25")
        panel._calculate()
        panel._switch_case(1)

        cur_path = tmp_path / "aqueduct_current.docx"
        all_path = tmp_path / "aqueduct_all.docx"
        panel._word_export_scope = "current"
        panel._build_word_report(str(cur_path))
        panel._word_export_scope = "all"
        panel._build_word_report(str(all_path))

        cur_text, cur_bytes, (cur_w, cur_h) = _read_docx_text_and_last_image_shape(cur_path)
        all_text, all_bytes, (all_w, all_h) = _read_docx_text_and_last_image_shape(all_path)

        assert "4.250" in cur_text and "10.000" not in cur_text
        assert "4.250" in all_text and "10.000" in all_text
        assert cur_bytes != all_bytes
        assert all_w / all_h > (cur_w / cur_h) * 1.5
    finally:
        panel.close()


def test_open_channel_word_export_current_scope_isolates_figure(app, tmp_path):
    panel = OpenChannelPanel()
    try:
        panel.Q_edit.setText("10.0")
        panel._add_case()
        panel.Q_edit.setText("4.25")
        panel._calculate()
        panel._switch_case(1)

        cur_path = tmp_path / "open_channel_current.docx"
        all_path = tmp_path / "open_channel_all.docx"
        panel._word_export_scope = "current"
        panel._build_word_report(str(cur_path))
        panel._word_export_scope = "all"
        panel._build_word_report(str(all_path))

        cur_text, cur_bytes, (cur_w, cur_h) = _read_docx_text_and_last_image_shape(cur_path)
        all_text, all_bytes, (all_w, all_h) = _read_docx_text_and_last_image_shape(all_path)

        assert "4.250" in cur_text and "10.000" not in cur_text
        assert "4.250" in all_text and "10.000" in all_text
        assert cur_bytes != all_bytes
        assert all_w / all_h > (cur_w / cur_h) * 1.5
    finally:
        panel.close()


def test_section_csv_exporter_maps_count_unit_to_chinese(tmp_path):
    item = {
        "asset_id": "aq1",
        "component_id": "substructure_bearing",
        "name": "支座及垫石预留",
        "material": "bearing",
        "grade": "",
        "unit": "count",
        "quantity": 32.0,
        "section_measure": 2.0,
    }
    payload = {
        "status": "READY",
        "method": METHOD,
        "converged": True,
        "validation": {"converged": True},
        "input_hash": "abc",
        "excavation_volume": 10.0,
        "backfill_volume": 4.0,
        "embankment_volume": 0.0,
        "total_fill_volume": 4.0,
        "concrete_volume": 2.0,
        "bedding_volume": 1.0,
        "inputs": {"accuracy": {"overlap_policy": "independent_sections"}},
        "quantity_items": [item],
        "rows": [{
            "asset_id": "aq1",
            "name": "渡槽",
            "station_start": 0.0,
            "station_end": 10.0,
            "excavation_volume": 10.0,
            "backfill_volume": 4.0,
            "embankment_volume": 0.0,
            "total_fill_volume": 4.0,
            "concrete_volume": 2.0,
            "bedding_volume": 1.0,
            "quantity_items": [item],
        }],
        "sections": [{
            "section_id": "s0",
            "asset_id": "aq1",
            "station": 0.0,
            "design_elevation": 100.0,
            "roles": {
                "excavation": {"area": 1.0},
                "backfill": {"area": 0.4},
                "embankment": {"area": 0.0},
            },
            "material_areas": {"concrete": 0.2, "bedding": 0.1},
            "quantity_components": [item],
        }],
        "segments": [],
    }
    assets_csv = tmp_path / "assets.csv"
    sections_csv = tmp_path / "sections.csv"
    export_section_result(payload, assets_csv, table="assets", write_audit=False)
    export_section_result(payload, sections_csv, table="sections", write_audit=False)

    for csv_path in (assets_csv, sections_csv):
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        text = "\n".join(",".join(row) for row in rows)
        assert "支座及垫石预留  件" in text
        assert "count" not in text
        assert "支座及垫石预留  铺设展开长m" not in text
