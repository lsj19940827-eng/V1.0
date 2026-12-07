"""A stationary special construction record can only occupy its open-cut pipe."""
from copy import deepcopy

import pytest

from test_section_workbench_trenchless_scope import mixed_inputs, pipe
from test_section_workbench_ui import ui
from test_special_pipe_materials import road, selected
from 土石方计算.services.earthwork_scope import trenchless_exclusion
from 土石方计算.services.pipe_special_segments import (
    positioned_pipe_spans, save_pipe_segment, save_positioned_pipe_spans, segment_records,
)
from 土石方计算.services.special_pipe_materials import list_special_material_groups


def test_saved_non_open_cut_ranges_take_precedence_over_legacy_pipe_extent():
    route, _ = mixed_inputs()
    exclusions = [trenchless_exclusion(asset, route_id=route["route_id"])
                  for asset in route["assets"] if asset["asset_id"] in {"drill", "jack"}]
    # A separate route can have a bore at identical stationing without affecting this pipe.
    exclusions.append(trenchless_exclusion(
        {**pipe("other-bore", 21., 24.), "source_type": "定向钻"}, route_id="other"
    ))
    route["assets"] = [pipe("broad", 0., 50.)]
    inputs = {"networks": [route], "excluded": exclusions}
    group, = list_special_material_groups(inputs)
    scheme = selected("tzk_pipe_d")
    overrides = road()["overrides"]

    with pytest.raises(ValueError, match="定向钻或顶管"):
        save_pipe_segment(inputs, group["group_id"], mode="station", start=5., end=45.,
                          scheme=scheme, overrides=overrides)
    with pytest.raises(ValueError, match="没有明挖管段"):
        positioned_pipe_spans(inputs, [group], 12., 18.)
    spans, gaps = positioned_pipe_spans(inputs, [group], 5., 45.)
    expected = [(5., 10.), (20., 30.), (40., 45.)]
    assert [(span.start, span.end) for span in spans] == expected
    assert gaps == [(10., 20.), (30., 40.)]

    updated = save_positioned_pipe_spans(inputs, spans, scheme=scheme, overrides=overrides)
    assert [(record["start"], record["end"]) for pool in list_special_material_groups(updated)
            for record in segment_records(pool)] == expected
    assert updated["excluded"] == exclusions
    assert "section_scheme_binding" not in inputs["networks"][0]["assets"][0]


def test_workbench_siphon_cannot_target_adjacent_pressure_pipe(ui):
    app, create, _, _ = ui
    route, parts = mixed_inputs()
    parts[0].update(kind="siphon", section_type="circular_siphon", source_type="倒虹吸")
    panel = create()
    panel._inputs = {"networks": [route]}
    panel._refresh_assets()
    panel.show()
    assert panel._show_pipe_segments(route["route_id"], "before", add=True)
    app.processEvents()

    special = panel.pipe_segments
    assert special.schemes.currentData() == "tzk_siphon_d"
    special._draft()["overrides"] = road()["overrides"]
    before = deepcopy(panel._inputs["networks"][0]["assets"])
    special.edits["start"].setText("K0+021")
    special.edits["end"].setText("K0+024")
    assert not special.save()
    assert "当前倒虹吸范围 K0+000.000 ～ K0+010.000" in special.error.text()
    assert panel._inputs["networks"][0]["assets"] == before

    special.edits["start"].setText("K0+002")
    special.edits["end"].setText("K0+004")
    assert special.save(), special.error.text()
    assert [(pool["asset_id"], record["start"], record["end"])
            for pool in list_special_material_groups(panel._inputs)
            for record in segment_records(pool)] == [("before", 2., 4.)]
