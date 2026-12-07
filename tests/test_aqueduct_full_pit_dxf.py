import ezdxf
import pytest

from 土石方计算.io.aqueduct_substructure_dxf import (
    _audit_full_pit_annotations, _build_full_pit, ensure_yds_standards,
)
from 土石方计算.io.workbench_drawings import _translate_section_members


def test_steep_full_pit_callouts_remain_attached_to_measured_crests_after_saving(tmp_path):
    # The two slopes differ by more than sixty metres in uphill run. The same
    # view must show the actual column and cap underneath that opening.
    left = (-5.871204, 1077.492248)
    right = (75.299960, 1126.788758)
    parts = [
        ("excavation", [(-2.2, 1072.603), left], False),
        ("excavation", [(2.2, 1072.603), right], False),
        ("excavation", [(-2.2, 1072.603), (2.2, 1072.603)], False),
        ("ground", [(-7., 1077.), left, (0., 1081.), right, (78., 1128.)], False),
        ("columns", [(-.2, 1073.), (.2, 1073.), (.2, 1080.), (-.2, 1080.)], True),
        ("cap", [(-.8, 1080.), (.8, 1080.), (.8, 1080.5), (-.8, 1080.5)], True),
    ]
    pier = {"label": "15#", "contours": {"side": [
        {"kind": kind, "points": points, "closed": closed} for kind, points, closed in parts
    ]}}
    doc = ezdxf.new("R2013")
    ensure_yds_standards(doc)
    members, bounds, scale = _build_full_pit(doc.modelspace(), pier, "side", 181., 213.)
    shift = 12345.
    _translate_section_members(members, shift, 0.)
    layout = doc.layouts.new("基坑全断面015")
    viewport = layout.add_viewport(center=(100., 110.), size=(181., 213.), view_height=.213*scale,
                                   view_center_point=(shift+(bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2))
    drawing = tmp_path/"全断面.dxf"
    doc.saveas(drawing)
    saved = ezdxf.readfile(drawing)
    members = list(saved.modelspace())
    viewport = saved.entitydb[viewport.dxf.handle]
    audit = _audit_full_pit_annotations(members, pier, "side", shift, viewport)
    assert audit["center_axis_count"] == audit["column_outline_count"] == audit["cap_outline_count"] == 1
    assert audit["crest_callout_count"] == 2
    assert audit["minimum_text_height_mm"] == pytest.approx(2.5)
    assert [(c["signed_offset_m"], c["elevation_m"]) for c in audit["crests"]] == [left, right]
    texts = {e.plain_text(): e for e in members if e.dxftype() == "MTEXT"}
    assert set(texts) == {"墩中心", "左坡顶  距墩心 -5.871 m\n高程 1077.492 m",
                          "右坡顶  距墩心 +75.300 m\n高程 1126.789 m"}
    axis, = saved.modelspace().query('LWPOLYLINE[layer=="渡槽中心线"]')
    assert axis.get_points("x") == [(shift,), (shift,)]
    assert [z for z, in axis.get_points("y")] == sorted(z for z, in axis.get_points("y"))
    for x, z in (left, right):
        assert any(e.get_points("xy")[0] == pytest.approx((x+shift, z), abs=1e-7, rel=0)
                   for e in saved.modelspace().query('LWPOLYLINE[layer=="渡槽标注"]'))

    # Keep the saved drawing valid but move one label over the cap.
    left_label = texts["左坡顶  距墩心 -5.871 m\n高程 1077.492 m"]
    left_label.dxf.insert = (shift, 1080.)
    with pytest.raises(ValueError, match="文字与线条或其他文字相交"):
        _audit_full_pit_annotations(members, pier, "side", shift, viewport)
