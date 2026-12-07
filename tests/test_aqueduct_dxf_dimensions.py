import ezdxf
import pytest

from tests.test_aqueduct_substructure_geometry import pier
from 土石方计算.io import aqueduct_substructure_dxf as drawings
from 土石方计算.io.aqueduct_annotation_geometry import PrintedTextClearance, dimension_clearance


def test_two_beam_tiers_dimension_both_heights_and_clear_spans(tmp_path):
    doc = ezdxf.new("R2013")
    drawings.ensure_yds_standards(doc)
    row = pier("S1_SPREAD", 6.5)
    members = drawings._draw_elevation_view(doc, doc.modelspace(), row, "front", .3125)
    drawings._space_dimension_text(members, .3125)
    path = tmp_path / "两层横梁.dxf"
    doc.saveas(path)
    model = ezdxf.readfile(path).modelspace()
    right_chain = sorted((d.dxf.defpoint2.y, d.get_geometry_block().query("MTEXT")[0].plain_text())
                         for d in model.query("DIMENSION") if d.dxf.angle == 90
                         and d.dxf.defpoint.x > d.dxf.defpoint2.x)
    assert [label for _, label in right_chain] == ["h1 1.3", "0.35", "2", "0.35", "2", "0.5"]
    assert not dimension_clearance(model, 125)[1]


@pytest.mark.parametrize("key,offset", [("front", "y_offset"), ("side", "x_offset")])
def test_pile_length_drawn_witnesses_reach_outermost_shaft(tmp_path, key, offset):
    doc = ezdxf.new("R2013")
    drawings.ensure_yds_standards(doc)
    row = pier("DP_PILE", 18.1)
    members = drawings._draw_elevation_view(doc, doc.modelspace(), row, key, .5)
    drawings._space_dimension_text(members, .5)
    path = tmp_path / "四桩承台.dxf"
    doc.saveas(path)
    model = ezdxf.readfile(path).modelspace()
    length, = [d for d in model.query("DIMENSION") if d.dxf.text == "L <>"]
    pile = max(row["piles"], key=lambda p: p[offset] + p["diameter"]/2)
    shaft_edge = pile[offset] + pile["diameter"]/2
    for height in (pile["top_elevation"], pile["bottom_elevation"]):
        witness, = [line for line in length.get_geometry_block().query("LINE")
                    if line.dxf.start.y == pytest.approx(height) and line.dxf.end.y == pytest.approx(height)]
        assert witness.dxf.start.x == pytest.approx(shaft_edge)
        assert witness.dxf.end.x >= length.dxf.defpoint.x


def test_narrow_interior_labels_clear_neighbouring_witnesses_and_site_lines(tmp_path):
    doc = ezdxf.new("R2013")
    drawings.ensure_yds_standards(doc)
    model = doc.modelspace()
    txt = .3125
    chain = drawings._add_dim_chain(model, [0, 1, 1.15, 1.6, 2, 3.1], 0., -.6, False, txt)
    slope = model.add_lwpolyline([(-2, -.4), (4.1, .1)], dxfattribs={"layer": "基坑坡线"})
    drawings._space_dimension_text(chain + [slope], txt)
    path = tmp_path / "中间窄间距.dxf"
    doc.saveas(path)
    model = ezdxf.readfile(path).modelspace()
    dims = list(model.query("DIMENSION"))
    assert [d.get_measurement() for d in dims] == pytest.approx([1., .15, .45, .4, 1.1])
    assert any(d.dxf.dimtype & 128 and d.override().get("dimtmove") == 1 for d in dims[1:-1])
    _, conflicts = dimension_clearance(model, 125.)
    assert not conflicts
    printed = PrintedTextClearance(model.doc)
    printed.check_view("中间窄间距", list(model), 125.)
    assert printed.result()["minimum_text_to_stroke_mm"] >= .35
