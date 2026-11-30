"""Production section drawings use space efficiently without losing drawing truth."""
from collections import defaultdict
from copy import deepcopy
import json

import ezdxf
from ezdxf import bbox
import pytest
from shapely.geometry import box, mapping
from shapely.ops import unary_union

from test_network_section_exports import payload_fixture
from 土石方计算.io.section_exporter import export_section_result


def section_payload(count=60, *, name="测试渠", mixed_sizes=False):
    source = payload_fixture()
    sample = source["sections"][0]
    source["sections"] = []
    for index in range(count):
        section = deepcopy(sample)
        section.update(section_id=f"compact-{index}", station=index * 5.,
                       center_xy=[436000. + index * 5., 3042000.])
        if mixed_sizes:
            width = (6., 12., 35., 70.)[index % 4]
            height = (3., 8., 15.)[index % 3]
            geometry = box(-width / 2, 2300., width / 2, 2300. + height)
            section["roles"]["excavation"].update(geometry=mapping(geometry), area=geometry.area)
            section["ground_points"] = [[-width / 2, 2300. + height], [width / 2, 2300. + height]]
        source["sections"].append(section)
    for asset in source["rows"] + source["assets"] + source["inputs"]["network"]["assets"]:
        asset.update(name=name, station_end=(count - 1) * 5.)
    return source


def export(source, target, **options):
    export_section_result(source, target, drawing_options={"all_sections": True, **options})
    audit = json.loads(target.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    saved = ezdxf.readfile(target)
    assert not saved.audit().errors
    return saved, audit


@pytest.mark.parametrize("all_sections,interval,grid_stations", [
    (False, 20., {0., 20., 40., 60., 80., 100.}),
    (False, 40., {0., 40., 80., 100.}),
    (True, 40., set(range(0, 101, 5))),
])
def test_export_spacing_with_dense_longitudinal_nodes(tmp_path, all_sections, interval, grid_stations):
    source = section_payload(count=21)
    asset = source["inputs"]["network"]["assets"][0]
    stations = [section["station"] for section in source["sections"]]
    asset["profile_points"] = [{"station": station, "elevation": 2301.} for station in stations]
    asset["design_profile"] = {"elements": [
        {"kind": "line", "station_start": start, "station_end": end, "z_start": 2301., "slope": 0.}
        for start, end in zip(stations, stations[1:])
    ]}
    reasons = {30.: "construction_interface", 45.: "curve_start", 55.: "curve_midpoint",
               65.: "curve_subdivision", 75.: "curve_end"}
    for section in source["sections"]:
        section["sampling_reasons"] = [reasons.get(section["station"], "route_grid")]
    interface = source["sections"][7]
    interface.update(side="left")
    interface.pop("sampling_reasons")
    source["sections"].append({**interface, "section_id": "interface-right", "side": "right"})
    expected_stations = grid_stations | {30., 35., 45., 55., 75.}
    expected_ids = {section["section_id"] for section in source["sections"]
                    if section["station"] in expected_stations}

    saved, audit = export(source, tmp_path / "sections.dxf", all_sections=all_sections, interval=interval)

    assert audit["complete_section_count"] == 22
    assert audit["display_section_count"] == len(expected_ids)
    assert {view["section_id"] for view in audit["sections"]} == expected_ids
    assert {entity.get_xdata("QX_DRAWING_VIEW")[0].value for entity in saved.modelspace()} == {
        f"{identity}:cross" for identity in expected_ids
    }


def verify_saved_model(saved, audit, count):
    assert audit["display_section_count"] == audit["complete_section_count"] == count
    assert audit["saved_no_overlap"] and audit["saved_viewport_group_isolation_verified"]
    groups = defaultdict(list)
    for entity in saved.modelspace():
        groups[entity.get_xdata("QX_DRAWING_VIEW")[0].value].append(entity)
    bounds = {}
    for identity, entities in groups.items():
        extent = bbox.extents(entities, fast=True)
        bounds[identity] = box(extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y)
    assert len(bounds) == count
    for index, first in enumerate(bounds.values()):
        for second in list(bounds.values())[index + 1:]:
            assert first.intersection(second).area < 1e-7
    coverage = defaultdict(list)
    for record in audit["viewports"]:
        allowed = set(record.get("expected_view_ids", [record["view_id"]]))
        assert allowed <= set(bounds)
        viewport = saved.entitydb[record["handle"]]
        assert viewport.dxf.view_height * 1000 / viewport.dxf.height == pytest.approx(record["scale"])
        window = box(*viewport.get_modelspace_limits())
        for identity, drawing in bounds.items():
            if identity in allowed:
                coverage[identity].append(window)
            else:
                assert window.intersection(drawing).area < 1e-7
    for view in audit["sections"]:
        assert coverage[view["view_id"]]
        assert unary_union(coverage[view["view_id"]]).buffer(1e-7).covers(bounds[view["view_id"]])
        assert box(*view["bounds"]).equals_exact(bounds[view["view_id"]], 1e-7)


def verify_saved_paper(saved, paper):
    width, height = paper if isinstance(paper, (tuple, list)) else (841., 594.) if paper == "A1" else (420., 297.)
    frame = box(10., 10., width - 10., height - 10.)
    for layout in saved.layouts:
        if layout.name == "Model":
            continue
        assert all(v.dxf.layer=="0" for v in layout.query("VIEWPORT") if v.dxf.id==1)
        objects = []
        for entity in layout:
            if entity.dxftype() == "MTEXT":
                assert entity.dxf.char_height >= 2.5
                if not entity.plain_text().strip():
                    continue
                extent = bbox.extents([entity], fast=True)
                rectangle = box(extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y)
            elif entity.dxftype() == "VIEWPORT" and entity.dxf.id > 1:
                x, y, _ = entity.dxf.center
                rectangle = box(x - entity.dxf.width / 2, y - entity.dxf.height / 2,
                                x + entity.dxf.width / 2, y + entity.dxf.height / 2)
            else:
                continue
            assert frame.buffer(1e-6).covers(rectangle), (layout.name, entity.dxftype(), rectangle.bounds)
            objects.append((entity.dxftype(), rectangle))
        for index, (kind, first) in enumerate(objects):
            for other_kind, second in objects[index + 1:]:
                assert first.intersection(second).area < .01, (layout.name, kind, other_kind,
                                                               first.bounds, second.bounds)


def test_sixty_small_sections_need_at_most_three_A3_layouts_and_compact_modelspace(tmp_path):
    source = section_payload()
    before = deepcopy(source)
    saved, audit = export(source, tmp_path / "紧凑断面.dxf", scale=1000, section_layout="pages")
    assert source == before
    assert audit["layout_count"] <= 3  # The previous fixed 12-cell grid needed five.
    assert all(view["scale"] == 1000 for view in audit["sections"])
    extent = bbox.extents(saved.modelspace(), fast=True)
    assert extent.size.x < 1000.  # Previous viewport clearances exceeded 50 km.
    assert extent.size.y < 1000.
    verify_saved_model(saved, audit, 60)
    verify_saved_paper(saved, "A3")
    texts=[e.plain_text() for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT")]
    assert any("K0+000.000" in text and "1:1000" in text for text in texts)
    assert any("20.00m2" in text for text in texts)


def test_compact_dxf_uses_smaller_native_binary_storage_with_exact_float_roundtrip(tmp_path):
    from ezdxf.lldxf.validator import is_binary_dxf_file

    target=tmp_path/"紧凑存储.dxf"
    source=section_payload(12)
    source["sections"][0]["ground_points"][0][0]=-.123456789012345
    saved,audit=export(source,target,scale=1000)
    assert is_binary_dxf_file(target)
    assert audit["section_layout"]["dxf_storage"]=="binary"
    ascii_path=tmp_path/"same_drawing_ascii.dxf"
    saved.saveas(ascii_path,fmt="asc")
    ascii_saved=ezdxf.readfile(ascii_path)
    assert target.stat().st_size<ascii_path.stat().st_size
    def polylines(document):
        return {e.dxf.handle:tuple(tuple(map(float,p)) for p in e.get_points("xy"))
                for e in document.modelspace().query("LWPOLYLINE")}
    assert polylines(saved)==polylines(ascii_saved)
    assert len(saved.modelspace())==len(ascii_saved.modelspace())
    assert saved.layouts.names()==ascii_saved.layouts.names()


@pytest.mark.parametrize("paper,scale", [("A1", 1000), ("A3", 0)])
def test_compact_layout_supports_paper_choice_and_automatic_scale(tmp_path, paper, scale):
    source = section_payload(12, mixed_sizes=True)
    before = deepcopy(source)
    saved, audit = export(source, tmp_path / f"{paper}_{scale}.dxf", paper=paper, scale=scale, section_layout="pages")
    assert source == before
    verify_saved_model(saved, audit, 12)
    verify_saved_paper(saved, paper)


def test_mixed_sizes_and_long_names_keep_text_clear_and_all_sections_visible(tmp_path):
    source = section_payload(20, name="山区渠道施工断面" * 8, mixed_sizes=True)
    saved, audit = export(source, tmp_path / "长题签断面.dxf", scale=1000, section_layout="pages")
    verify_saved_model(saved, audit, 20)
    verify_saved_paper(saved, "A3")
    titles = [entity for layout in saved.layouts if layout.name != "Model"
              for entity in layout.query("MTEXT") if "山区渠道" in entity.plain_text()]
    assert len(titles) == 20
    assert all("\\P" in entity.text for entity in titles)


def test_oversized_section_keeps_fixed_scale_and_complete_tiled_coverage(tmp_path):
    source = section_payload(2)
    for section in source["sections"]:
        geometry = box(-50., 2300., 50., 2306.)
        section["roles"]["excavation"].update(geometry=mapping(geometry), area=geometry.area)
        section["ground_points"] = [[-50., 2306.], [50., 2306.]]
    saved, audit = export(source, tmp_path / "等比例分幅.dxf", scale=50, section_layout="pages")
    assert all(view["scale"] == 50 for view in audit["sections"])
    assert len(audit["viewports"]) > 2
    verify_saved_model(saved, audit, 2)
    verify_saved_paper(saved, "A3")


def verify_overview_captions(saved, audit):
    groups = defaultdict(list)
    for entity in saved.modelspace():
        groups[entity.get_xdata("QX_DRAWING_VIEW")[0].value].append(entity)
    for view in audit["sections"]:
        geometry = box(*view["geometry_bounds"])
        cell = box(*view["model_cell_bounds"])
        assert cell.buffer(1e-7).covers(box(*view["bounds"]))
        captions = []
        for entity in groups[view["view_id"]]:
            if entity.dxftype() != "MTEXT":
                continue
            assert entity.dxf.char_height * 1000 / view["scale"] >= 2.5
            extent = bbox.extents([entity], fast=True)
            rectangle = box(extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y)
            assert rectangle.intersection(geometry).area < 1e-7
            assert all(rectangle.intersection(other).area < 1e-7 for other in captions)
            captions.append(rectangle)
        assert len(captions) == 2
        titles = [e.plain_text() for e in groups[view["view_id"]] if e.dxftype() == "MTEXT"]
        assert any(f"1:{view['scale']:g}" in title for title in titles)


@pytest.mark.parametrize("count", [60, 449])
def test_default_overview_keeps_every_section_in_one_viewport_in_ten_columns(tmp_path, count):
    source = section_payload(count)
    before = deepcopy(source)
    saved, audit = export(source, tmp_path / f"十列总览_{count}.dxf", scale=1000)
    assert source == before
    assert audit["layout_count"] == 1
    assert [layout.name for layout in saved.layouts if layout.name != "Model"] == ["横断面001"]
    assert len(audit["viewports"]) == 1
    assert len([v for v in saved.layouts.get("横断面001").query("VIEWPORT") if v.dxf.id > 1]) == 1
    arrangement = audit["section_layout"]
    assert arrangement["strategy"] == "single_overview_10_columns"
    assert arrangement["columns"] == 10
    assert arrangement["rows"] == (count + 9) // 10
    assert arrangement["viewport_count"] == 1
    assert not audit["plan_included"] and not audit["profile_included"]
    assert not audit["detail_views"]
    assert audit["viewports"][0]["expected_view_ids"] == [v["view_id"] for v in audit["sections"]]
    for index, view in enumerate(audit["sections"]):
        assert view["row_index"] == index // 10
        assert view["column_index"] == index % 10
        assert view["scale"] == 1000
    verify_saved_model(saved, audit, count)
    verify_overview_captions(saved, audit)
    verify_saved_paper(saved, arrangement["custom_paper_size_mm"])


@pytest.mark.parametrize("paper,scale", [("A1", 1000), ("A3", 0)])
def test_overview_uses_one_common_scale_and_keeps_long_names_clear(tmp_path, paper, scale):
    source = section_payload(23, name="山区渠道施工断面" * 8, mixed_sizes=True)
    source["sections"].reverse()
    saved, audit = export(source, tmp_path / f"总览_{paper}_{scale}.dxf", paper=paper, scale=scale)
    assert audit["layout_count"] == 1 and len(audit["viewports"]) == 1
    assert len({view["scale"] for view in audit["sections"]}) == 1
    assert [view["station"] for view in audit["sections"]] == sorted(s["station"] for s in source["sections"])
    if scale:
        assert audit["viewports"][0]["scale"] == scale
    verify_saved_model(saved, audit, 23)
    verify_overview_captions(saved, audit)
    verify_saved_paper(saved, audit["section_layout"]["custom_paper_size_mm"])


def test_wide_overview_enlarges_custom_paper_without_tiling_or_changing_scale(tmp_path):
    source = section_payload(2)
    for section in source["sections"]:
        geometry = box(-50., 2300., 50., 2306.)
        section["roles"]["excavation"].update(geometry=mapping(geometry), area=geometry.area)
        section["ground_points"] = [[-50., 2306.], [50., 2306.]]
    saved, audit = export(source, tmp_path / "宽断面总览.dxf", scale=50)
    assert audit["layout_count"] == 1 and len(audit["viewports"]) == 1
    assert all(view["scale"] == 50 for view in audit["sections"])
    assert audit["section_layout"]["custom_paper_size_mm"][0] > 4000.
    verify_saved_model(saved, audit, 2)
    verify_overview_captions(saved, audit)
    verify_saved_paper(saved, audit["section_layout"]["custom_paper_size_mm"])


def test_overview_keeps_route_order_and_sorts_stations_within_each_route(tmp_path):
    source = section_payload(4)
    first = deepcopy(source["rows"][0])
    first.update(route_id="route-second-name", name="首条路线")
    second = deepcopy(first)
    second.update(asset_id="test-2", route_id="route-first-name", name="后条路线")
    source["rows"] = source["assets"] = [first, second]
    source["inputs"]["network"]["assets"] = [first, second]
    for section, asset_id, station in zip(source["sections"],
                                          [first["asset_id"], second["asset_id"], first["asset_id"], second["asset_id"]],
                                          [10., 15., 0., 5.]):
        section.update(asset_id=asset_id, station=station)
    saved, audit = export(source, tmp_path / "路线顺序总览.dxf", scale=1000)
    assert [(v["asset_id"], v["station"]) for v in audit["sections"]] == [
        (first["asset_id"], 0.), (first["asset_id"], 10.),
        (second["asset_id"], 5.), (second["asset_id"], 15.)]
    verify_saved_model(saved, audit, 4)
    verify_overview_captions(saved, audit)
