"""Real section sources, automatic families and exact construction schedules."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import pytest

from 土石方计算.services.section_scheme_catalog import (
    SectionSchemeCatalogError, is_selectable_section_scheme, load_section_scheme_catalog, load_section_schemes,
    resolve_section_scheme_fields, section_scheme_preview_path,
)

ROOT = Path(__file__).resolve().parents[1]
RESOURCE = ROOT / "土石方计算/resources/engineering_drawings"


def by_id():
    return {s["scheme_id"]: s for s in load_section_schemes()}


def test_all_original_sections_are_individual_vectors_and_source_hashes_match():
    catalog = load_section_scheme_catalog()
    assert len(catalog["schemes"]) == catalog["coverage"]["scheme_count"] == 34
    assert len(catalog["coverage"]["source_sections"]) == catalog["coverage"]["original_section_count"] == 44
    assert set(catalog["coverage"]["source_counts"]) == {"mp", "left", "tzk", "culvert"}
    for source in catalog["source_drawings"]:
        original = ROOT / "横断面图+算量" / source["file_name"]
        assert hashlib.sha256(original.read_bytes()).hexdigest() == source["sha256"]
    for crop in catalog["coverage"]["source_sections"].values():
        path = RESOURCE / crop["source_preview"]
        content = path.read_text(encoding="utf-8")
        svg = ET.fromstring(content)
        assert svg.tag.endswith("svg") and "viewBox" in svg.attrib
        assert "<path " in content and "<image" not in content
        assert set(re.findall(r"#[0-9a-fA-F]{6}", content)) <= {"#ffffff", "#111111"}
        assert crop["source_title_handle"] in crop["source_handles"]


def test_terrain_cases_and_depths_are_nested_automatic_choices():
    schemes = by_id()
    assert "mp_cut" not in schemes and "mp_mixed" not in schemes and "mp_fill" not in schemes
    assert set(schemes["mp_u_family"]["terrain_variants"]) == {"cut", "mixed", "fill"}
    assert set(schemes["tzk_rect_family"]["terrain_variants"]) == {"cut", "mixed", "fill"}
    assert "tzk_rect_d" not in schemes and "tzk_pipe_g" not in schemes and "tzk_box_road" not in schemes
    assert len(schemes["tzk_box_family"]["selectors"]) == 2
    assert schemes["tzk_pipe_paddy"]["condition"] == "paddy"
    assert schemes["tzk_pipe_d"]["condition"] == "road"
    assert schemes["tzk_box_paddy"]["fields"]["construction.foundation_replacement_thickness"] == .6


def test_exact_diameter_rows_never_cross_tables_interpolate_or_infer_outer_diameter():
    scheme = by_id()["tzk_pipe_a"]
    fields = resolve_section_scheme_fields(scheme, hydraulic_dimensions={
        "section_type": "circular_channel", "asset_kind": "pipe", "section.inner_diameter": 1.1})
    pressure = scheme["dimension_schedules"][0]
    expected = next(r["fields"] for r in pressure["rows"] if r["match_value"] == 1.1)
    assert all(fields[k] == v for k, v in expected.items())
    assert "section.outer_diameter" not in fields and "section.inner_diameter" not in fields
    unmatched = resolve_section_scheme_fields(scheme, hydraulic_dimensions={
        "section_type": "circular_channel", "asset_kind": "pipe", "section.inner_diameter": 1.11})
    assert "construction.pipe_seat.base_thickness" not in unmatched
    ambiguous = resolve_section_scheme_fields(scheme, hydraulic_dimensions={
        "section_type": "circular_culvert", "section.inner_diameter": 1.1})
    assert "construction.pipe_seat.base_thickness" not in ambiguous
    culvert = resolve_section_scheme_fields(scheme, hydraulic_dimensions={
        "section_type": "circular_culvert", "asset_kind": "culvert", "section.inner_diameter": 1.6})
    expected = next(r["fields"] for r in scheme["dimension_schedules"][1]["rows"] if r["match_value"] == 1.6)
    assert all(culvert[k] == v for k, v in expected.items())


def test_mortar_is_fill_contact_only_and_full_fill_has_an_explicit_material_choice():
    scheme = by_id()["mp_u_family"]
    cut = resolve_section_scheme_fields(scheme, terrain_case="cut")
    mixed = resolve_section_scheme_fields(scheme, terrain_case="mixed")
    assert all(c["material"] != "mortar" for c in cut["section.component_specs"])
    mortar = next(c for c in mixed["section.component_specs"] if c["material"] == "mortar")
    membrane = next(c for c in mixed["section.component_specs"] if c["material"] == "geomembrane")
    assert mortar["placement_condition"] == "on_fill_contact_only"
    assert not membrane.get("placement_condition")
    assert set(scheme["terrain_variants"]["fill"]["required_fields"]) == {"section.fill_membrane_confirmed", "section.fill_membrane_mode"}
    with_membrane = resolve_section_scheme_fields(scheme, terrain_case="fill", hydraulic_dimensions={"section.fill_membrane_mode": "with_membrane"})
    without = resolve_section_scheme_fields(scheme, terrain_case="fill", hydraulic_dimensions={"section.fill_membrane_mode": "without_membrane"})
    assert len(with_membrane["section.component_specs"]) == 2
    assert without["section.component_specs"] == []


def test_missing_project_specific_shapes_and_source_conflicts_are_not_invented():
    schemes = by_id()
    assert "section.retaining_wall_profile" in schemes["left_limestone_retaining"]["required_fields"]
    assert "section.foundation_replacement_profile" in schemes["tzk_rect_e"]["required_fields"]
    for key in ("tzk_aqueduct_u", "tzk_aqueduct_rect", "tzk_siphon_c"):
        assert schemes[key]["source_review_required"]
    assert "1FC60" in schemes["tzk_aqueduct_u"]["source_handles"]
    assert schemes["tzk_slope_a"]["calculation_status"] == "not_in_scope"


def test_siphon_selection_and_legacy_catalog_readback(tmp_path):
    original = load_section_scheme_catalog()
    expected = ["tzk_siphon_" + letter for letter in "abcde"]
    assert [s["scheme_id"] for s in original["schemes"] if is_selectable_section_scheme(s, "circular_siphon")] == expected
    old = deepcopy(original)
    old["source_drawings"].append({"drawing_id": "pipe", "title": "塘泥湾"})
    for suffix in ("1", "2", "3", "4", "anchor"):
        identity = "tangniwan_" + suffix
        retired = dict(original["schemes"][0], scheme_id=identity, drawing_id="pipe")
        old["schemes"].append(retired)
        old["coverage"]["source_sections"][identity] = {"drawing_id": "pipe"}
        with pytest.raises(SectionSchemeCatalogError, match="当前图纸库"):
            section_scheme_preview_path(retired)
    old["coverage"].update(scheme_count=39, original_section_count=49)
    old["coverage"]["source_counts"]["pipe"] = 5
    path = tmp_path / "section_schemes.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    assert load_section_scheme_catalog(path) == original


def test_catalog_loads_independent_values_and_rejects_bad_nested_parameters(tmp_path):
    original = load_section_scheme_catalog()
    isolated = load_section_schemes()
    isolated[0]["fields"].clear()
    assert load_section_schemes()[0]["fields"]
    path = tmp_path / "catalog.json"
    malformed = deepcopy(original)
    malformed["schemes"][0]["terrain_variants"]["cut"]["fields"]["section.inner_width"] = 99
    path.write_text(json.dumps(malformed), encoding="utf-8")
    with pytest.raises(SectionSchemeCatalogError, match="净尺寸"):
        load_section_scheme_catalog(path)
    malformed = deepcopy(original)
    malformed["schemes"][0]["terrain_variants"]["cut"]["source_preview"] = "../outside.svg"
    path.write_text(json.dumps(malformed), encoding="utf-8")
    with pytest.raises(SectionSchemeCatalogError, match="资料目录"):
        load_section_scheme_catalog(path)
    assert section_scheme_preview_path(original["schemes"][0], terrain_case="mixed").is_file()
