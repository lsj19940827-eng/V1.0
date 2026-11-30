# -*- coding: utf-8 -*-
"""所有成果格式共同保护原地形，包括不同路径的硬链接。"""
import csv
import json
import os

import pytest
from shapely.geometry import Polygon, mapping

from 土石方计算.io.independent_exporter import export_result


def ready_payload(source, metadata_key="terrain"):
    boundary = mapping(Polygon([(100, 200), (102, 200), (102, 202), (100, 202)]))
    return {"kind": "site", "status": "READY", "converged": True, "units": "m",
            metadata_key: {"path": str(source)}, "input_hash": "declared-input",
            "excavation_volume": 12.5, "backfill_volume": None, "embankment_volume": None,
            "surface_fill_volume": 0, "bottom_boundary": boundary,
            "calculation_boundary": boundary, "segments": [], "convergence_history": []}


@pytest.mark.parametrize("suffix", [".json", ".dxf", ".xlsx", ".csv"])
@pytest.mark.parametrize("metadata_key", ["terrain", "terrain_metadata"])
def test_each_format_refuses_original_path_before_any_write(tmp_path, suffix, metadata_key):
    source = tmp_path/f"原地形{suffix}"
    original = b"original-terrain-must-remain-byte-identical"
    source.write_bytes(original)
    with pytest.raises(ValueError, match="不能覆盖原地形"):
        export_result(ready_payload(source, metadata_key), source)
    assert source.read_bytes() == original


def test_resolved_parent_traversal_cannot_bypass_source_protection(tmp_path):
    source = tmp_path/"原地形.json"
    source.write_bytes(b"original")
    alias = tmp_path/"not-created"/".."/source.name
    with pytest.raises(ValueError, match="不能覆盖原地形"):
        export_result(ready_payload(source), alias)
    assert source.read_bytes() == b"original"
    assert not (tmp_path/"not-created").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows case-insensitive source paths")
def test_windows_case_alias_cannot_overwrite_source(tmp_path):
    source = tmp_path/"OriginalTerrain.json"
    source.write_bytes(b"original")
    with pytest.raises(ValueError, match="不能覆盖原地形"):
        export_result(ready_payload(source), str(source).upper())
    assert source.read_bytes() == b"original"


@pytest.mark.parametrize("suffix", [".json", ".dxf", ".xlsx", ".csv"])
def test_hardlink_with_different_name_and_suffix_cannot_overwrite_source(tmp_path, suffix):
    source = tmp_path/"原地形.npz"
    original = b"original-terrain-through-another-link"
    source.write_bytes(original)
    alias = tmp_path/f"成果链接{suffix}"
    os.link(source, alias)
    assert alias.samefile(source)
    with pytest.raises(ValueError, match="不能覆盖原地形"):
        export_result(ready_payload(source), alias)
    assert source.read_bytes() == alias.read_bytes() == original


@pytest.mark.parametrize("suffix", [".json", ".dxf", ".xlsx", ".csv"])
def test_normal_separately_named_result_is_saved_and_reopened(tmp_path, suffix):
    source = tmp_path/"原地形.json"
    original = b"original-terrain"
    source.write_bytes(original)
    target = tmp_path/"新成果"/f"工程量{suffix}"
    data = ready_payload(source)
    assert export_result(data, target) == str(target.resolve())
    assert source.read_bytes() == original
    assert target.is_file() and target.stat().st_size > 0
    if suffix == ".json":
        assert json.loads(target.read_text(encoding="utf-8"))["excavation_volume"] == 12.5
    elif suffix == ".csv":
        with target.open(encoding="utf-8-sig", newline="") as stream:
            assert ["天然开挖", "12.5", "m³"] in list(csv.reader(stream))
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        workbook = load_workbook(target, read_only=True)
        try:
            assert ("天然开挖", 12.5, "m³") in [row[:3] for row in workbook.active.values]
        finally:
            workbook.close()
    else:
        import ezdxf
        document = ezdxf.readfile(target)
        assert document.units == 6
        assert len(document.modelspace().query('LWPOLYLINE[layer=="坑底边界"]')) == 1
