"""Partial-scope notes preserve actual saved geometry and numeric records."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import ezdxf
import numpy as np
from openpyxl import load_workbook
import pytest

from 土石方计算.io.independent_terrain import load_terrain, save_terrain
from 土石方计算.io.scope_annotations import annotate_saved_scope
from 土石方计算.io.workbench_drawings import save_dxf, save_xlsx
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import section_result_publishable
from 土石方计算.services.workbench_calculator import calculate_workbench


ROOT = Path(__file__).resolve().parents[1]
LABEL = "仅所选局部范围：张家山K13+002.790-K17+460.568未计"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def actual_partial(tmp_path_factory):
    from test_new_case_export_scope_records import scope as sample_scope
    folder = tmp_path_factory.mktemp("actual_partial_export")
    terrain = TINModel(np.array([[-30., -30., 10.], [30., -30., 10.], [30., 30., 10.], [-30., 30., 10.]]),
                       np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64))
    terrain.import_report = {"terrain_mode": "points", "units": "m"}
    save_terrain(terrain, folder / "original_terrain.npz")
    actual_terrain = load_terrain(folder / "original_terrain.npz")
    # This export fixture constructs its own geometry. Historical file/hash
    # verification runs separately in test_luojisi_defined_scope_qa.
    scope = sample_scope()
    scope.pop("authorization_file")
    asset = {"asset_id": "measured-pipe", "name": "实际纳入管道", "kind": "pipe", "enabled": True,
             "section_type": "circular_siphon", "station_start": 0., "station_end": 10.,
             "profile_points": [{"station": 0., "elevation": 8.}, {"station": 10., "elevation": 8.}],
             "section": {"inner_diameter": 1., "wall_thickness": .1, "material": "concrete"},
             "construction": {"installation_mode": "buried", "target_mode": "restore_terrain",
                              "bedding_thickness": .1, "bedding_extension": .2,
                              "working_space_left": .5, "working_space_right": .5,
                              "excavation_slope_left": 0., "excavation_slope_right": 0.}}
    deferred = deepcopy(asset)
    deferred.update(asset_id="source-0027", name="张家山", enabled=False,
                    station_start=scope["station_start"], station_end=scope["station_end"])
    source = {"networks": [{"alignment": build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}]),
                            "assets": [asset, deferred]}], "pits": [],
              "excluded": [{"asset_id": "source-0027", "name": "张家山", "section_type": "circular_siphon",
                            "station_start": scope["station_start"], "station_end": scope["station_end"],
                            "reason": "真实接头待补齐；本次未计", "original_asset_snapshot": deferred},
                           {"asset_id": "deferred-tunnel", "name": "暂缓隧洞", "section_type": "tunnel",
                            "station_start": 30., "station_end": 40., "reason": "首版未纳入"}],
              "defined_scope": scope, "partial_acceptance": True,
              "acceptance_scope": "实际小算例明确纳入对象；张家山全对象未计。当前局部TEST不是完整全线验收。"}
    _, payload = calculate_workbench(actual_terrain, source,
                                     accuracy={"profile_step": 5., "sampling_mode": "fixed", "relative_tolerance": .001,
                                               "absolute_tolerance": .01, "max_refinements": 2})
    assert payload["status"] == "READY" and section_result_publishable(payload)
    payload.update(test_only=True, defined_scope=scope, partial_acceptance=True,
                   acceptance_scope=source["acceptance_scope"])
    (folder / "actual_public_API_payload.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf8")
    return folder, payload


@pytest.mark.parametrize("flag", [False, None])
def test_public_export_cannot_hide_declared_partial_scope_and_preserves_previous_file(actual_partial, tmp_path, flag):
    from 土石方计算.io.section_exporter import export_section_result
    _, actual = actual_partial
    payload = deepcopy(actual)
    payload["partial_acceptance"] = flag
    previous = deepcopy(payload)
    path = tmp_path / "已有工程量.xlsx"
    path.write_bytes(b"previous-deliverable")
    with pytest.raises(ValueError, match="局部范围成果"):
        export_section_result(payload, path)
    assert path.read_bytes() == b"previous-deliverable" and payload == previous
    assert not path.with_suffix(".xlsx.audit.json").exists()


@pytest.mark.parametrize("paper", ["A3", "A1"])
@pytest.mark.parametrize("footer_format", ["metadata", "legacy_prefix"])
def test_each_saved_dxf_page_scope_note_preserves_actual_geometry_and_viewports(actual_partial, tmp_path, paper, footer_format):
    _, payload = actual_partial
    before = deepcopy(payload)
    path = tmp_path / f"actual_partial_{paper}_{footer_format}.dxf"
    metadata = save_dxf(payload, path, paper=paper)
    if footer_format == "legacy_prefix":
        legacy = ezdxf.readfile(path)
        for layout in legacy.layouts:
            if layout.name == "Model":
                continue
            footers = [entity for entity in layout.query("MTEXT")
                       if entity.has_xdata("QX_DRAWING_META") or "单位：m；输入 " in entity.plain_text()]
            assert len(footers) == 1
            footer = footers[0]
            if footer.has_xdata("QX_DRAWING_META"):
                footer.discard_xdata("QX_DRAWING_META")
            footer.text = "单位：m；输入 legacy-saved-input"
        legacy.saveas(path)
    original_metadata = deepcopy(metadata)
    result = annotate_saved_scope(payload, path, metadata)
    assert payload == before and metadata == original_metadata
    annotation = result["scope_annotation"]
    assert annotation["label"] == LABEL and result["formal_complete_line_acceptance"] is False
    assert annotation["before_file_sha256"] != annotation["after_file_sha256"] == sha(path)
    invariance = annotation["saved_record_geometry_invariance"]
    assert invariance["original_model_entity_tags_sha256"] == invariance["annotated_model_entity_tags_sha256"]
    assert invariance["all_original_structure_dimension_blocks_exact"]
    assert invariance["all_original_paper_entities_and_viewports_exact"]
    assert invariance["footer_attributes_exact"] and invariance["footer_inside_frame_without_content_overlap"]
    assert invariance["footer_nontext_tags_including_metadata_exact"]
    saved = ezdxf.readfile(path)
    assert not saved.audit().errors
    pages = [layout for layout in saved.layouts if layout.name != "Model"]
    assert len(pages) == invariance["annotated_layout_count"]
    for page in pages:
        assert sum(LABEL in entity.plain_text() for entity in page.query("MTEXT")) == 1
        footers = [entity for entity in page.query("MTEXT") if LABEL in entity.plain_text()]
        if footer_format == "metadata":
            assert footers[0].has_xdata("QX_DRAWING_META")
        else:
            assert footers[0].plain_text().startswith("单位：m；输入 legacy-saved-input；")
    (tmp_path / "actual_partial_audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


def test_saved_excel_scope_title_and_actual_rows_preserve_every_original_record_cell(actual_partial, tmp_path):
    _, payload = actual_partial
    before = deepcopy(payload)
    path = tmp_path / "actual_partial.xlsx"
    metadata = save_xlsx(payload, path)
    original_metadata = deepcopy(metadata)
    result = annotate_saved_scope(payload, path, metadata)
    assert payload == before and metadata == original_metadata
    invariance = result["scope_annotation"]["saved_record_geometry_invariance"]
    assert invariance["all_original_numeric_and_record_cells_exact"]
    assert invariance["original_cells_except_summary_A1_sha256"] == invariance["annotated_cells_except_summary_A1_sha256"]
    assert invariance["actual_measured_row_count"] == len(payload["rows"])
    assert invariance["actual_excluded_record_count"] == len(payload["excluded_assets"])
    saved = load_workbook(path, data_only=False)
    try:
        assert saved["工程量汇总"]["A1"].value == "断面法工程量（仅所选局部范围，张家山K13+002.790-K17+460.568未计）"
        scope = saved["计量范围说明"]
        assert scope["B1"].value == "仅所选局部范围"
        assert scope["B3"].value == payload["acceptance_scope"].replace("局部TEST", "局部试算")
        actual = list(scope.iter_rows(min_row=7, values_only=True))
        measured = [row for row in actual if row[0] == "已计"]
        excluded = [row for row in actual if row[0] == "未计"]
        assert len(measured) == len(payload["rows"]) and len(excluded) == len(payload["excluded_assets"])
        assert any(row[1] == "source-0027" and row[3] == pytest.approx(payload["defined_scope"]["station_start"], rel=0, abs=1e-10)
                   and row[4] == pytest.approx(payload["defined_scope"]["station_end"], rel=0, abs=1e-10) for row in excluded)
    finally:
        saved.close()
    (tmp_path / "actual_partial_excel_audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


@pytest.mark.parametrize("suffix", [".dxf", ".xlsx"])
@pytest.mark.parametrize("condition", ["no_defined_scope", "partial_flag_false"])
def test_full_scope_or_unconfirmed_partial_is_exact_file_and_metadata_noop(actual_partial, tmp_path, suffix, condition):
    _, payload = actual_partial
    source = deepcopy(payload)
    if condition == "no_defined_scope":
        source.pop("defined_scope")
    else:
        source["partial_acceptance"] = False
    path = tmp_path / ("normal_saved_result" + suffix)
    metadata = save_dxf(source, path) if suffix == ".dxf" else save_xlsx(source, path)
    before_sha, before_metadata, before_payload = sha(path), deepcopy(metadata), deepcopy(source)
    result = annotate_saved_scope(source, path, metadata)
    assert result is metadata and result == before_metadata
    assert sha(path) == before_sha and source == before_payload


def test_deferred_measured_object_cannot_be_labelled_uncounted(actual_partial, tmp_path):
    _, payload = actual_partial
    source = deepcopy(payload)
    source["rows"][0]["original_asset_id"] = "source-0027"
    path = tmp_path / "untouched.bin"
    path.write_bytes(b"actual staged copy")
    original = sha(path)
    with pytest.raises(ValueError, match="未计对象仍包含工程量"):
        annotate_saved_scope(source, path, {})
    assert sha(path) == original


def test_workbench_section_export_names_selected_scope_on_paper(actual_partial, tmp_path):
    from 土石方计算.io.section_exporter import export_section_result
    _, payload = actual_partial
    path = tmp_path / "施工断面.dxf"
    export_section_result(payload, path, drawing_options={"sections_only": True}, write_audit=False)
    document = ezdxf.readfile(path)
    titles = [entity.plain_text() for layout in document.layouts if layout.name != "Model"
              for entity in layout.query("MTEXT") if "土石方施工横断面" in entity.plain_text()]
    assert titles and all("仅所选局部范围" in title and "TEST" not in title for title in titles)


def test_missing_original_footer_rejected_without_altering_saved_file(actual_partial, tmp_path):
    _, payload = actual_partial
    path = tmp_path / "missing_original_footer.dxf"
    metadata = save_dxf(payload, path)
    document = ezdxf.readfile(path)
    layout = document.layouts.get("横断面001")
    for entity in list(layout.query("MTEXT")):
        if entity.has_xdata("QX_DRAWING_META") or "单位：m；输入 " in entity.plain_text():
            layout.delete_entity(entity)
    document.saveas(path)
    original = sha(path)
    with pytest.raises(ValueError, match="缺少唯一原图脚"):
        annotate_saved_scope(payload, path, metadata)
    assert sha(path) == original


@pytest.mark.parametrize("location", ["paper", "visible_model"])
def test_actual_paper_or_projected_model_content_overlap_rejected(actual_partial, tmp_path, location):
    _, payload = actual_partial
    path = tmp_path / f"actual_overlap_{location}.dxf"
    metadata = save_dxf(payload, path)
    document = ezdxf.readfile(path)
    layout = document.layouts.get("平面范围001")
    if location == "paper":
        layout.add_text("实际遮挡", dxfattribs={"insert": (30., 15.), "height": 1.})
    else:
        viewport = document.entitydb[metadata["plan"]["viewport_handle"]]
        factor = viewport.dxf.height / viewport.dxf.view_height
        center, target = viewport.dxf.center, viewport.dxf.view_center_point
        document.modelspace().add_text("实际遮挡", dxfattribs={
            "insert": ((30. - center.x) / factor + target.x, (15. - center.y) / factor + target.y),
            "height": 1. / factor})
    document.saveas(path)
    with pytest.raises(ValueError, match="与原图纸内容重叠"):
        annotate_saved_scope(payload, path, metadata)


def test_original_frozen_physics_and_drawing_bytes_preserved():
    qa = ROOT / "outputs/section_workbench_core_20261014"
    manifest_path = qa / "finite_helix_final_freeze_manifest.json"
    if not manifest_path.is_file():
        pytest.skip("需要本地历史工程冻结验收归档")
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    for relative, expected in manifest["backend_sha256"].items():
        assert sha(ROOT / relative) == expected
    for name, expected in manifest["qa_helper_sha256"].items():
        assert sha(qa / name) == expected
    assert sha(ROOT / "土石方计算/io/workbench_drawings.py") == "4ebd5a63f1bd553e59d4a409e792c75a05c1cee92afea9da993a8199edb860c2"
