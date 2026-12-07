"""The construction editor draws the same geometry adopted by quantities."""
from copy import deepcopy
from itertools import combinations
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsSimpleTextItem
from shapely.geometry import Polygon

from app_渠系计算前端.earthwork.parameter_section_view import ParameterSectionView, supports_parameter_section
from app_渠系计算前端.earthwork.parameter_section_geometry import parameter_geometry
from 土石方计算.services.pipe_construction_defaults import PIPE_BACKFILL_HEIGHT_PATH
from 土石方计算.services.section_geometry import add_foundation_materials, section_structure


@pytest.fixture
def view():
    app = QApplication.instance() or QApplication([])
    widget = ParameterSectionView()
    widget.resize(520, 390)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def pipe():
    return {"section_type": "circular_culvert", "kind": "pipe", "workbench_geometry": True,
            "section": {"inner_diameter": 1.0, "wall_thickness": .1, "material": "steel"},
            "construction": {"working_space_left": .5, "working_space_right": .8,
                "working_space_reference": "pipe_foundation", "bedding_thickness": 0,
                "excavation_slope_left": .6, "excavation_slope_right": .7,
                "pipe_seat": {"enabled": True, "support_angle": 120., "base_thickness": .2,
                              "separate_material": True, "bottom_width_mode": "support_chord_plus_sides", "extension": .15},
                "foundation_replacement_thickness": .5, "foundation_replacement_width": 2.6,
                "foundation_replacement": {"side_slope": .5, "material": "rockfill", "excavation_follows_outline": True}}}


def _assert_completion_labels(view, expected):
    labels = [item for item in view.scene().items()
              if isinstance(item, QGraphicsSimpleTextItem) and item.isVisible()]
    completion = {}
    for key, text in expected.items():
        path = "construction." + key
        matches = [item for item in labels if item.data(0) == path and item.text() == text]
        assert len(matches) == 1, (path, text)
        completion[path] = matches[0]
    for first, second in combinations(labels, 2):
        assert not first.sceneBoundingRect().intersects(second.sceneBoundingRect()), (first.text(), second.text())
    return completion


def test_real_sections_and_partial_draft():
    asset = pipe()
    before = deepcopy(asset)
    scheme = {"required_fields": ["section.outer_diameter","construction.foundation_replacement.side_slope"]}
    model = parameter_geometry(asset, scheme)
    calculated = add_foundation_materials(section_structure(asset), asset["construction"])
    for role in ("foundation_replacement", "pipe_seat"):
        assert model.structure["component_regions"][role]["geometry"].equals(calculated["component_regions"][role]["geometry"])
    assert set(model.slopes) == {"left", "right"}
    assert model.floor == calculated["replacement_excavation_floor"]
    assert not model.pending and asset == before
    del asset["construction"]["foundation_replacement"]["side_slope"]
    partial = parameter_geometry(asset, scheme)
    assert partial.pending == {"construction.foundation_replacement.side_slope"}
    assert "pipe_seat" in partial.structure["component_regions"]
    assert "foundation_replacement" not in partial.structure["component_regions"]
    assert partial.floor == []


def test_pipe_comparison_draws_both_slopes_above_the_pipe_crown():
    asset = pipe()
    asset["construction"]["excavation_stages_left"] = [
        {"height": .35, "slope": .25, "berm_width": .15}, {"slope": .6},
    ]
    previous = deepcopy(asset)
    model = parameter_geometry(asset, show_pipe_trench=True)
    left, right = model.trench_top
    left_points, right_points = (model.slopes[side][0] for side in ("left", "right"))
    assert left == left_points[-1] and right == right_points[-1]
    assert left[1] == pytest.approx(right[1])
    assert left[1] > model.structure["outer"].bounds[3]
    assert left_points[1][1] - left_points[0][1] == pytest.approx(.35)
    assert left_points[1][0] - left_points[2][0] == pytest.approx(.15)
    assert (left_points[-2][0] - left[0]) / (left[1] - left_points[-2][1]) == pytest.approx(.6)
    assert (right[0] - right_points[0][0]) / (right[1] - right_points[0][1]) == pytest.approx(.7)
    assert not parameter_geometry(asset).trench_top
    assert asset == previous


def test_pipe_backfill_layers_use_outer_crown_and_exclude_materials():
    asset = pipe()
    before = deepcopy(asset)
    scheme = {"scheme_id": "tzk_pipe_c"}
    model = parameter_geometry(asset, scheme, show_pipe_trench=True)
    layers = model.pipe_backfill
    manual = layers.regions["manual_backfill"]
    mechanical = layers.regions["mechanical_backfill"]
    crown = max(pipe["outer_top"] for pipe in model.structure["pipes"])
    assert layers.height == .5
    assert manual.bounds[3] == mechanical.bounds[1] == pytest.approx(crown + .5)
    assert manual.intersection(mechanical).area == 0
    assert manual.union(mechanical).intersection(model.structure["occupancy"]).area == pytest.approx(0)
    left, right = (model.slopes[side][0] for side in ("left", "right"))
    trench = Polygon([*model.floor, *right[1:], *reversed(left[1:])])
    assert manual.area + mechanical.area == pytest.approx(trench.difference(model.structure["occupancy"]).area)
    assert layers.regions["embankment"].is_empty
    assert asset == before

    asset["construction"]["backfill_partition"] = {"above_crown_height_m": .75}
    changed = parameter_geometry(asset, scheme, show_pipe_trench=True).pipe_backfill
    assert changed.dimension[0][1] == pytest.approx(crown)
    assert changed.dimension[1][1] == pytest.approx(crown + .75)
    assert changed.regions["manual_backfill"].area > manual.area


def test_source_surfaces_keep_restoration_and_road_drawing_levels_distinct():
    asset = pipe()
    ordinary = parameter_geometry(asset, {"scheme_id": "tzk_pipe_b"}, show_pipe_trench=True).pipe_backfill
    cut = parameter_geometry(asset, {"scheme_id": "tzk_pipe_hillside"}, show_pipe_trench=True).pipe_backfill
    assert ordinary.original_surface != ordinary.finished_surface
    assert cut.original_surface[-1][1] > cut.original_surface[0][1] > cut.finished_surface[0][1]
    assert ordinary.regions["embankment"].is_empty and cut.regions["embankment"].is_empty

    del asset["construction"]["pipe_seat"]
    for key in ("foundation_replacement", "foundation_replacement_thickness", "foundation_replacement_width"):
        del asset["construction"][key]
    asset["construction"]["encasement"] = {"side_thickness": .35, "top_thickness": .35, "bottom_thickness": .35}
    road = parameter_geometry(asset, {"scheme_id": "tzk_pipe_d"}, show_pipe_trench=True)
    jacket = road.structure["component_regions"]["pipe_encasement"]["geometry"]
    layer = road.pipe_backfill
    assert layer.original_surface[0][1] > layer.finished_surface[0][1] > jacket.bounds[3]
    assert layer.encasement_interface.bounds[1] == pytest.approx(jacket.bounds[3])
    assert layer.interface.bounds[1] > layer.encasement_interface.bounds[1]
    assert len(layer.encasement_interface.geoms) == 2


def test_pipe_completion_surface_uses_current_cover_platforms_and_fill_slopes(view):
    asset = pipe()
    construction = asset["construction"]
    construction.update(target_mode="cover_depth", final_cover_depth=2.,
                        bank_top_width_left=.35, bank_top_width_right=.7,
                        bank_slope_left=.5, bank_slope_right=1.25)
    before = deepcopy(asset)
    comparison = ParameterSectionView(show_pipe_trench=True)
    comparison.set_section_parameters(asset, {"scheme_id": "tzk_pipe_b"})
    model = comparison.geometry_model
    layer = model.pipe_backfill
    left, _, right, crown = model.structure["outer"].bounds
    crest = crown + 2.
    ground = layer.original_surface[0][1]
    rise = crest - ground
    expected = ((left - .35 - .5 * rise, ground), (left - .35, crest),
                (right + .7, crest), (right + .7 + 1.25 * rise, ground))
    for point in expected:
        assert any(actual == pytest.approx(point) for actual in layer.finished_surface)
    assert rise > 0 and layer.regions["embankment"].area > 0
    assert layer.regions["embankment"].intersection(model.structure["occupancy"]).area == 0
    labels = {item.text() for item in comparison.scene().items() if isinstance(item, QGraphicsSimpleTextItem)}
    assert {"原地面（示意）", "回填完成面"} <= labels
    assert asset == before


def test_pipe_completion_labels_stay_separate_when_selected_edited_and_resized(view):
    asset = pipe()
    construction = asset["construction"]
    construction.update(target_mode="cover_depth", final_cover_depth=3.,
                        bank_top_width_left=.2, bank_top_width_right=.6,
                        bank_slope_left=1., bank_slope_right=1.25)
    scheme = {"scheme_id": "tzk_pipe_b"}
    comparison = ParameterSectionView(show_pipe_trench=True)
    comparison.resize(780, 550)
    comparison.show()
    comparison.set_section_parameters(asset, scheme)
    QApplication.processEvents()
    expected = {
        "final_cover_depth": "管外顶至完成面 3 m",
        "bank_top_width_left": "左平台 0.2 m",
        "bank_top_width_right": "右平台 0.6 m",
        "bank_slope_left": "左填坡 1:1",
        "bank_slope_right": "右填坡 1:1.25",
    }
    received = []
    comparison.parameterRequested.connect(received.append)
    for key in expected:
        path = "construction." + key
        item = _assert_completion_labels(comparison, expected)[path]
        previous_count = len(received)
        QTest.mouseClick(comparison.viewport(), Qt.LeftButton,
                         pos=comparison.mapFromScene(item.sceneBoundingRect().center()))
        assert received[previous_count:] == [path]
    _assert_completion_labels(comparison, expected)
    assert comparison.focusParameter(PIPE_BACKFILL_HEIGHT_PATH)
    _assert_completion_labels(comparison, expected)
    assert sum(item.text() == "管顶＋0.5 m" for item in comparison.scene().items()
               if isinstance(item, QGraphicsSimpleTextItem) and item.isVisible()) == 1

    construction.update(final_cover_depth=3.4, bank_top_width_left=0., bank_slope_right=2.)
    expected.update(final_cover_depth="管外顶至完成面 3.4 m", bank_top_width_left="左平台 0 m",
                    bank_slope_right="右填坡 1:2")
    comparison.set_section_parameters(asset, scheme)
    comparison.resize(260, 190)
    QApplication.processEvents()
    viewport = comparison.viewport().rect()
    for item in _assert_completion_labels(comparison, expected).values():
        assert viewport.contains(comparison.mapFromScene(item.sceneBoundingRect()).boundingRect())
    comparison.close()


def test_pipe_cover_completion_clips_trench_backfill_when_ground_is_higher(view):
    asset = pipe()
    construction = asset["construction"]
    construction.update(bank_top_width_left=.35, bank_top_width_right=.7)
    restored = parameter_geometry(asset, show_pipe_trench=True).pipe_backfill
    construction.update(target_mode="cover_depth", final_cover_depth=.2)
    model = parameter_geometry(asset, show_pipe_trench=True)
    cut = model.pipe_backfill
    level = cut.original_surface[0][1]
    left, _, right, crown = model.structure["outer"].bounds
    crest = crown + .2
    assert level > crest
    assert (left - .35, crest) in cut.finished_surface
    assert (right + .7, crest) in cut.finished_surface
    assert cut.regions["embankment"].is_empty
    combined = cut.regions["manual_backfill"].union(cut.regions["mechanical_backfill"])
    original = restored.regions["manual_backfill"].union(restored.regions["mechanical_backfill"])
    assert combined.area < original.area
    comparison = ParameterSectionView(show_pipe_trench=True)
    comparison.set_section_parameters(asset)
    _assert_completion_labels(comparison, {
        "final_cover_depth": "管外顶至完成面 0.2 m",
        "bank_top_width_left": "左平台 0.35 m",
        "bank_top_width_right": "右平台 0.7 m",
    })
    for side in ("left", "right"):
        assert not comparison.focusParameter("construction.bank_slope_" + side)
    construction["target_mode"] = "cover_above_terrain"
    retained = parameter_geometry(asset, show_pipe_trench=True).pipe_backfill
    assert retained.finished_surface == retained.original_surface
    assert retained.regions["manual_backfill"].union(retained.regions["mechanical_backfill"]).equals(original)


def test_pipe_drawing_case_updates_surface_and_outline(view):
    comparison = ParameterSectionView(show_pipe_trench=True)
    comparison.set_section_parameters(pipe(), {"scheme_id": "tzk_pipe_hillside"})
    assert comparison.geometry_model.pipe_backfill.regions["embankment"].is_empty
    comparison.set_pipe_terrain_case("mixed")
    layer = comparison.geometry_model.pipe_backfill
    assert layer.regions["embankment"].area > 0
    labels = {item.text() for item in comparison.scene().items() if isinstance(item, QGraphicsSimpleTextItem)}
    assert {"新增填筑", "土石回填（人工夯实）", "土石填筑（机械夯填）", "填坡 1:2"} <= labels
    assert comparison.focusParameter(PIPE_BACKFILL_HEIGHT_PATH)
    assert comparison._details[PIPE_BACKFILL_HEIGHT_PATH][1] == "管顶＋0.5 m"
    comparison.set_pipe_terrain_case("cut")
    assert comparison.geometry_model.pipe_backfill.regions["embankment"].is_empty


def test_click_navigates_and_redraw_keeps_zoom_and_selection(view):
    asset = pipe()
    view.set_section_parameters(asset)
    events = []
    view.parameterRequested.connect(events.append)
    field = "construction.pipe_seat.base_thickness"
    label = next(item for item in view.scene().items() if isinstance(item,QGraphicsSimpleTextItem) and item.data(0)==field)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.mapFromScene(label.sceneBoundingRect().center()))
    assert events == [field]
    assert view.focusParameter("construction.foundation_replacement_width") and len(events)==1
    view.zoom(1.3)
    scale = view.transform().m11()*view._scale
    asset["construction"]["foundation_replacement_width"] = 3.
    view.set_section_parameters(asset)
    assert view.transform().m11()*view._scale == pytest.approx(scale)
    assert view._selected_path == "construction.foundation_replacement_width"
    assert any(isinstance(i, QGraphicsSimpleTextItem) and "上宽 3 m" == i.text() for i in view.scene().items())


def test_box_channel_and_multitube(view):
    asset = {"section_type": "rectangular_culvert", "section": {"inner_width": 2., "inner_height": 1.5,
             "wall_thickness": .2, "base_thickness": .3, "roof_thickness": .3}}
    assert supports_parameter_section(asset) and not supports_parameter_section({"section_type":"unknown"})
    view.set_section_parameters(asset)
    assert view.geometry_model.structure["outer"].bounds == pytest.approx((-1.2,-.3,1.2,1.8))
    del asset["section"]["roof_thickness"]
    view.set_section_parameters(asset)
    assert "outer" not in view.geometry_model.structure and view.geometry_model.structure["net_void"].area == 3.
    asset["section_type"] = "rectangular_channel"
    view.set_section_parameters(asset)
    assert not view.geometry_model.structure["outer"].is_empty
    asset = pipe()
    asset["section"]["pipes"] = [dict(asset["section"]), {"inner_diameter": .6, "wall_thickness": .05, "material": "steel"}]
    asset["section"]["pipe_spacing"] = [.4]
    view.set_section_parameters(asset)
    assert len(view.geometry_model.structure["pipes"])==2
    assert view.focusParameter("section.pipes[2].outer_diameter")
    assert view.focusParameter("section.pipe_spacing")


def test_gate_dimension_click_keeps_the_complete_drawing_after_switching(view):
    view.set_section_parameters(pipe())
    view.show_message("请选择断面")
    view.set_gate_section(dict(inner_width=3., inner_height=2., base_thickness=.4,
                               wall_thickness_left=.3, wall_thickness_right=.35))
    selected = []
    view.parameterRequested.connect(selected.append)
    for field in ("base_thickness", "wall_thickness_left", "wall_thickness_right"):
        path = "section." + field
        label = next(i for i in view.scene().items() if isinstance(i, QGraphicsSimpleTextItem) and i.data(0) == path)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.mapFromScene(label.sceneBoundingRect().center()))
        assert selected[-1] == path
        assert view.sceneRect().contains(view.scene().itemsBoundingRect())
        assert not view._text_only


@pytest.mark.parametrize("component", ["pipe_seat", "pipe_encasement"])
def test_linear_quantities_include_separate_concrete_regions(view, component):
    asset = pipe()
    if component == "pipe_encasement":
        del asset["construction"]["pipe_seat"]
        asset["construction"]["encasement"] = dict(side_thickness=.3, bottom_thickness=.2, top_thickness=.2)
    summaries = []
    view.quantities_changed.connect(summaries.append)
    view.set_section_parameters(asset)
    actual = view.geometry_model.structure["component_regions"][component]["geometry"].area
    assert actual > 0
    assert f"结构砼 {actual:.3f} m³/m" in summaries[-1]
    view.show_message("请选择断面")
    assert summaries[-1] == ""


def test_unequal_encasement_is_complete_and_tracks_actual_edges(view):
    asset = pipe()
    c = asset["construction"]
    c.pop("pipe_seat")
    c.pop("foundation_replacement")
    c.pop("foundation_replacement_thickness")
    c["encasement"] = {"left_thickness": .25, "right_thickness": .35, "bottom_thickness": .2, "top_thickness": .18}
    view.set_section_parameters(asset, {"required_fields":["construction.encasement.side_thickness"]})
    assert not view.geometry_model.pending
    assert view.focusParameter("construction.encasement.right_thickness")
    assert view._details["construction.encasement.right_thickness"][1]=="右厚 0.35 m"


def test_curved_sections_ignore_historical_rectangular_width_and_redraw_after_message(view):
    section = {"inner_radius": .9, "inner_height": 1.4, "wall_thickness": .14, "base_thickness": .2,
               "inner_width": 29., "roof_thickness": None}
    view.set_section_parameters({"section_type": "u_channel", "section":section})
    labels = [item.text() for item in view.scene().items() if isinstance(item,QGraphicsSimpleTextItem)]
    assert "R 0.9 m" in labels and all("29" not in label for label in labels)
    assert view.focusParameter("section.inner_radius")
    view.show_message("请选择本段的图纸规格")
    assert not view.focusParameter("section.inner_radius") and view.geometry_model is None
    view.set_section_parameters({"section_type": "circular_tunnel","section":{"inner_diameter":2., "inner_width":8.}})
    assert view.geometry_model.structure["net_void"].bounds == pytest.approx((-1.,0.,1.,2.))
    assert view.focusParameter("section.inner_diameter")
    assert not any(isinstance(item,QGraphicsSimpleTextItem) and "净宽 8" in item.text() for item in view.scene().items())


def test_missing_aqueduct_dimensions_keep_instruction_at_reading_size(view):
    view.resize(1100, 600)
    view.set_section_parameters({"section_type": "aqueduct_u", "section": {"wall_thickness": .15}})
    assert 0.95 < view.transform().m11() <= 1
    view.resize(1280, 720)
    QApplication.processEvents()
    assert 0.95 < view.transform().m11() <= 1


def test_shared_b1_selects_drawn_thickness_and_separate_side_keeps_its_dimension(view):
    asset = pipe()
    asset["construction"] = {"encasement":{
        "top_thickness": .35, "bottom_thickness": .35, "side_thickness": .35}}
    scheme = {"encasement_uniform_dimension": "b1"}
    view.set_section_parameters(asset, scheme)
    path = "construction.encasement.side_thickness"
    assert view.focusParameter(path) and view._details[path][1] == "b1 0.35 m"
    edges = []
    view.parameterRequested.connect(edges.append)
    outline = view.geometry_model.structure["component_regions"]["pipe_encasement"]["geometry"]
    r,t = outline.bounds[2:]
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.mapFromScene(view._point(r,t*.55)))
    assert edges == ["construction.encasement.right_thickness"]
    asset["construction"]["encasement"]["right_thickness"] = .52
    view.set_section_parameters(asset, scheme)
    assert view._details["construction.encasement.right_thickness"][1] == "右厚 0.52 m"


def test_siphon_c_uses_the_gabion_outline_supplied_for_the_crossing(view):
    from 土石方计算.services.section_parameter_decisions import section_parameter_decisions
    from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
    from 土石方计算.services.section_scheme_catalog import load_section_schemes

    scheme = next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_siphon_c")
    source = {"section_type": "circular_siphon", "kind": "siphon",
              "section": {"inner_diameter": 1.5, "wall_thickness": .1, "material": "steel"}}
    decisions = section_parameter_decisions(source, scheme)
    assert {path for path, row in decisions.items() if row["required"] and row["missing"]} == {
        "section.gabion_profile", "section.source_review_confirmed",
    }
    design = {"section.gabion_profile": [[3., 0.], [5., 0.], [5., 1.], [3., 1.]],
              "section.source_review_confirmed": True}
    asset, _ = draft_section_scheme_fields(source, scheme, design)
    view.set_section_parameters(asset, scheme)
    regions = view.geometry_model.structure["component_regions"]
    assert "pipe_seat" in regions and "foundation_replacement" not in regions
    assert regions["gabion"]["geometry"].area == pytest.approx(2.)
    assert view.focusParameter("section.gabion_profile")


def test_siphon_a_sand_cradle_clicks_the_adopted_base_thickness(view):
    from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
    from 土石方计算.services.section_scheme_catalog import load_section_schemes

    scheme = next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_siphon_a")
    source = {"section_type": "circular_siphon", "kind": "siphon",
              "section": {"inner_diameter": 1.5, "wall_thickness": .1, "material": "steel"}}
    asset, _ = draft_section_scheme_fields(source, scheme, {})
    path = "construction.pipe_seat.base_thickness"
    view.set_section_parameters(asset, scheme)
    sand = next(item for item in view.scene().items()
                if isinstance(item,QGraphicsSimpleTextItem) and "砂垫层" in item.text())
    received = []
    view.parameterRequested.connect(received.append)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.mapFromScene(sand.sceneBoundingRect().center()))
    assert received == [path]
    endpoints, _ = view._details[path]
    depth = asset["construction"]["pipe_seat"]["base_thickness"]
    assert endpoints[1][1] - endpoints[0][1] == pytest.approx(depth)
    assert "construction.pipe_seat.support_angle" in view._angles
    assert "construction.bedding_thickness" not in view._details
    asset["construction"]["bedding_thickness"] = .07
    view.set_section_parameters(asset, scheme)
    assert view._details[path][0] == endpoints
    assert view._details["construction.bedding_thickness"][0][1][1] == pytest.approx(endpoints[1][1])


def test_pipe_b_diameter_and_bedding_labels_clear_the_pipe_and_follow_edits(view):
    from 土石方计算.services.section_scheme_bindings import draft_section_scheme_fields
    from 土石方计算.services.section_scheme_catalog import load_section_schemes

    scheme = next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_pipe_b")
    source = {"section_type": "circular_culvert", "kind": "pipe", "workbench_geometry": True,
              "section": {"nominal_diameter_m": .7, "outer_diameter": .7, "earthwork_envelope_only": True},
              "construction": {"working_space_left": .6, "working_space_right": .6,
                               "excavation_slope_left": 1., "excavation_slope_right": 1.}}
    path = "construction.pipe_seat.base_thickness"
    asset, _ = draft_section_scheme_fields(source, scheme, {path: .2})
    comparison = ParameterSectionView(show_pipe_trench=True)
    comparison.resize(650, 420)
    comparison.show()
    try:
        comparison.set_section_parameters(asset, scheme)
        structure = comparison.geometry_model.structure
        crown_y = comparison._point(0, structure["outer"].bounds[3]).y()
        bedding_left = comparison._point(structure["materials"]["bedding"].bounds[0], 0).x()
        labels = {item.text(): item for item in comparison.scene().items()
                  if isinstance(item, QGraphicsSimpleTextItem) and item.isVisible()}
        assert labels["Ø 0.7 m"].sceneBoundingRect().bottom() < crown_y
        assert labels["基底厚度 0.2 m"].sceneBoundingRect().right() < bedding_left
        endpoints, _ = comparison._details[path]
        assert endpoints[1][1] == pytest.approx(structure["outer"].bounds[1])
        assert endpoints[1][1] - endpoints[0][1] == pytest.approx(.2)
        comparison.focusParameter("section.outer_diameter")
        selected_diameter, = [item for item in comparison.scene().items()
                              if isinstance(item, QGraphicsSimpleTextItem) and item.text() == "外径 0.7 m"]
        assert selected_diameter.sceneBoundingRect().bottom() < crown_y
        comparison.focusParameter("")

        received = []
        comparison.parameterRequested.connect(received.append)
        QTest.mouseClick(comparison.viewport(), Qt.LeftButton,
                         pos=comparison.mapFromScene(labels["基底厚度 0.2 m"].sceneBoundingRect().center()))
        assert received == [path]
        asset["construction"]["pipe_seat"]["base_thickness"] = .25
        comparison.set_section_parameters(asset, scheme)
        comparison.resize(320, 250)
        QApplication.processEvents()
        visible_thickness, = [item for item in comparison.scene().items() if isinstance(item, QGraphicsSimpleTextItem)
                              and item.text() == "基底厚度 0.25 m" and item.isVisible()]
        assert comparison.viewport().rect().contains(comparison.mapFromScene(visible_thickness.sceneBoundingRect()).boundingRect())
    finally:
        comparison.close()
