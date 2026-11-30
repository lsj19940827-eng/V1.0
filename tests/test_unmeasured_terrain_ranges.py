"""Survey holes outside the route center still affect the full section cut."""
from itertools import count

import numpy as np
import pytest

from test_automatic_unsupported_pipe_calculation import source, terrain
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.unmeasured_terrain_ranges import (
    BOUNDARY_TOLERANCE_M,
    detect_unmeasured_terrain_ranges,
)


def test_short_missing_daylight_strip_between_fixed_stations():
    xs, ys = (-10., 6.99, 7.01, 30.), (-30., 2., 2.1, 30.)
    points = np.array([(x, y, 11.) for x in xs for y in ys])
    faces = []
    for i in range(len(xs)-1):
        for j in range(len(ys)-1):
            if (i, j) == (1, 1):
                continue
            a, b = i*len(ys)+j, (i+1)*len(ys)+j
            faces.extend(((a, b, b+1), (a, b+1, a+1)))
    tin = TINModel(points, np.asarray(faces))
    data = source()
    rows = detect_unmeasured_terrain_ranges(tin, data, accuracy={"profile_step": 5.})
    assert len(rows) == 1
    assert rows[0]["station_start"] == pytest.approx(6.99, abs=BOUNDARY_TOLERANCE_M)
    assert rows[0]["station_end"] == pytest.approx(7.01, abs=BOUNDARY_TOLERANCE_M)


def test_coverage_progress_restores_source_station_for_second_route(monkeypatch):
    from 土石方计算.services import unsupported_pipe_ranges

    data = source()
    route = source()["networks"][0]
    route["network_id"] = "second"
    route["alignment"] = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 20., "y": 0.}], start_station=12000.)
    asset = route["assets"][0]
    asset.update(name="第二段", station_start=12000., station_end=12020.)
    asset["design_profile"] = normalize_design_profile(
        [{"station": 12000., "elevation": 10.}, {"station": 12020., "elevation": 10.}],
        reference="pipe_axis",
    )
    data["networks"].append(route)
    ticks = count(step=2)
    monkeypatch.setattr(unsupported_pipe_ranges, "monotonic", lambda: next(ticks))
    updates = []

    actual = detect_unmeasured_terrain_ranges(terrain(valley=False), data,
                                               progress=lambda *event: updates.append(event))

    assert actual == []
    assert updates[0][:2] == ("terrain_coverage", 0.)
    assert any(fraction == .5 and "2/2 第二段 · 桩号 12000.000 m" in message
               for _, fraction, message in updates)
    assert updates[-1][:2] == ("terrain_coverage", 1.)
