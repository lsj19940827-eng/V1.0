"""Calculated-section rendering tolerates absent earthwork without invented slopes."""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication
from shapely.geometry import GeometryCollection, Polygon, box, mapping

from app_渠系计算前端.earthwork.section_scheme_view import SectionSchemeView


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def section_with_one_earthwork_role(role):
    outer = box(-1., .2, 1., 1.2)
    inner = box(-.8, .4, .8, 1.)
    if role == "embankment":
        slope = Polygon([(-4., 0.), (4., 0.), (2., 2.), (-2., 2.)])
        ground_z, construction_role = 0., "target"
    else:
        slope = Polygon([(-2., 0.), (2., 0.), (4., 2.), (-4., 2.)])
        ground_z, construction_role = 2., "excavation"
    roles = {name: {"geometry": mapping(GeometryCollection()), "area": 0.}
             for name in ("excavation", "embankment")}
    if role:
        area = slope.difference(outer)
        roles[role] = {"geometry": mapping(area), "area": area.area}
    else:
        roles = {}
    return {
        "station": 100., "design_elevation": .4,
        "ground_points": [[-6., ground_z], [6., ground_z]],
        "effective_asset": {"section_type": "rectangular_channel", "section": {}},
        "structure_geometry": {
            "outer": mapping(outer), "net_void": mapping(inner),
            "materials": {"concrete": mapping(outer.difference(inner))},
        },
        "roles": roles,
        # Even when no earthwork exists, a construction outline is not evidence
        # that an excavation or embankment slope should be labelled.
        "construction_geometry": {construction_role: mapping(slope)},
    }


@pytest.mark.parametrize("role,expected_label", [
    ("excavation", "挖坡 1:1"),
    ("embankment", "填坡 1:1"),
    (None, None),
])
def test_render_empty_earthwork_roles_keeps_record_and_labels_only_actual_slopes(app, role, expected_label):
    section = section_with_one_earthwork_role(role)
    original = deepcopy(section)
    view = SectionSchemeView()
    try:
        view.set_section(section)
        assert view.section_record is section
        assert view.scene().items() and not view.sceneRect().isEmpty()
        texts = [item.text() for item in view.scene().items() if hasattr(item, "text")]
        slopes = [text for text in texts if text.startswith(("挖坡", "填坡"))]
        if expected_label:
            assert slopes == [expected_label, expected_label]
        else:
            assert slopes == []
        assert any(text.startswith("净宽 ") for text in texts)
        assert section == original
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def test_steep_dn_envelope_labels_distinguish_round_pipe_from_vertical_cut(app):
    from 土石方计算.services.section_geometry import section_structure, structure_mapping

    asset = {
        "kind": "siphon",
        "section_type": "circular_siphon",
        "section": {"nominal_diameter_m": 1.3, "outer_diameter": 1.3,
                    "earthwork_envelope_only": True},
    }
    elevation = 361.224
    geometry = section_structure(asset, elevation=elevation, slope=-.630350194532)
    section = {
        "station": 14577.768,
        "design_elevation": elevation,
        "structure_geometry": structure_mapping(geometry),
        "ground_points": [[-5., 363.], [5., 363.4]],
    }
    original = deepcopy(section)
    view = SectionSchemeView()
    try:
        view.set_section(section)
        labels = [item.text() for item in view.scene().items() if hasattr(item, "text")]
        assert "竖直施工剖切 · DN1300 施工外径 Ø1.300 m" in labels
        assert "竖切外包宽 1.300 m" in labels
        assert "竖切外包高 1.537 m" in labels
        assert "管轴高程 ▽361.224 m" in labels
        assert view.transform().m11() == pytest.approx(view.transform().m22())
        assert section == original
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()


def test_mechanical_backfill_thickness_uses_each_pipe_crown_and_only_fill_intervals(app):
    section = section_with_one_earthwork_role(None)
    section["structure_geometry"]["pipes"] = [{"offset": -.7, "outer_top_offset": -.4}, {"offset": .6}]
    section["roles"]["mechanical_backfill"] = {"geometry": mapping(GeometryCollection([
        box(-.5, 1.2, -.25, 1.5), box(-.5, 1.6, -.25, 1.8),
    ]))}
    view = SectionSchemeView()
    try:
        view.set_section(section)
        labels = [item.text() for item in view.scene().items() if hasattr(item, "text")]
        assert "机械夯填厚度（第1根正上方） 0.500 m" in labels
        assert "机械夯填厚度（第2根正上方） 0.000 m" in labels
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()
