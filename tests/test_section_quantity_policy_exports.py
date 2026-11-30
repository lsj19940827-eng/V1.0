"""Saved outputs describe the recorded overlap policy without changing quantities."""
from copy import deepcopy
import csv

import ezdxf
from openpyxl import load_workbook
import pytest

from 土石方计算.io.quantity_policy import delivery_method_note, overlap_policy_note
from 土石方计算.io.section_exporter import _csv
from 土石方计算.io.workbench_drawings import save_dxf, save_xlsx
from test_section_workbench_drawings import payload


def independent_payload():
    source = payload()
    source["inputs"]["accuracy"] = {"overlap_policy": "independent_sections"}
    return source


@pytest.mark.parametrize("policy", [None, "spatial_union"])
def test_historical_results_keep_their_original_note(policy):
    source = payload()
    if policy:
        source["inputs"]["accuracy"] = {"overlap_policy": policy}
    assert overlap_policy_note(source) == ""
    assert "混凝土优先、垫层扣重" in delivery_method_note(source)


def test_workbook_and_csv_save_independent_policy_and_keep_numeric_records(tmp_path):
    source = independent_payload()
    before = deepcopy(source)
    note = overlap_policy_note(source)
    path = tmp_path / "各断面分别计量.xlsx"
    save_xlsx(source, path)
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for title in ("工程量汇总", "计算说明"):
            assert ("重叠计量口径", note) in list(workbook[title].values)
        rows = list(workbook["断面面积"].values)
        assert len(rows) == len(source["sections"]) + 1
        assert rows[1][4:7] == tuple(source["sections"][0]["roles"][role]["area"] for role in ("excavation", "backfill", "embankment"))
    finally:
        workbook.close()
    csv_path = tmp_path / "断面面积.csv"
    assert _csv(source, csv_path, "sections")["saved_record_count_exact"]
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[2][-2:] == ["重叠计量口径", note]
    assert source == before
    assert "混凝土优先、垫层扣重" not in delivery_method_note(source)


def test_each_native_dxf_page_records_policy_in_hidden_metadata_and_keeps_footer_short(tmp_path):
    from ezdxf import bbox
    source = independent_payload()
    before = deepcopy(source)
    path = tmp_path / "各断面分别计量.dxf"
    audit = save_dxf(source, path, paper="A3")
    assert audit["saved_reopened"] and audit["audit_errors"] == 0
    saved = ezdxf.readfile(path)
    for layout in saved.layouts:
        if layout.name == "Model":
            continue
        footer = [entity for entity in layout.query("MTEXT") if entity.has_xdata("QX_DRAWING_META")]
        assert len(footer) == 1
        visible = footer[0].plain_text()
        assert visible.startswith("单位：m")
        assert overlap_policy_note(source) not in visible
        assert source["input_hash"] not in visible
        hidden = [tag.value for tag in footer[0].get_xdata("QX_DRAWING_META") if tag.code == 1000]
        assert "overlap_policy=independent_sections" in hidden
        assert "input_hash="+source["input_hash"] in hidden
        extent = bbox.extents(footer)
        assert extent.extmin.y >= 10
    assert source == before
