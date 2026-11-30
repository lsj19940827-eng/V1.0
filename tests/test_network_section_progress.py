"""Long section loops expose actual work and allow cancellation between cuts."""
import re
from types import SimpleNamespace

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services import network_section_calculator as calculator


def _case():
    terrain=TINModel(np.array([[-100.,-100.,10.],[200.,-100.,10.],
        [200.,100.,10.],[-100.,100.,10.]]),np.array([[0,1,2],[0,2,3]]))
    network={"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":100.,"y":0.}]),
        "assets":[{"asset_id":"a","name":"试验暗涵","section_type":"rectangular_culvert",
        "station_start":0.,"station_end":100.,"workbench_geometry":True,
        "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,
            "base_thickness":.2,"roof_thickness":.2},
        "construction":{"target_mode":"restore_terrain","installation_mode":"buried",
            "working_space_left":.5,"working_space_right":.5,"bedding_thickness":.1,
            "bedding_extension":.2,"excavation_slope_left":0.,"excavation_slope_right":0.},
        "profile_points":[{"station":0.,"elevation":8.},{"station":100.,"elevation":8.}]}]}
    return terrain,network


def _calculate(mode, **options):
    terrain,network=_case()
    return calculator.calculate_network_sections(terrain,network,sampling_mode=mode,
        profile_step=10.,max_refinements=1,terrain_event_policy="regular",
        overlap_policy="independent_sections",**options)


@pytest.mark.parametrize("mode",["fixed","adaptive"])
def test_progress_announces_first_cut_throttles_and_reports_completed_counts(monkeypatch,mode):
    baseline=_calculate(mode)
    clock=[0.]
    real_time=calculator.time
    monkeypatch.setattr(calculator,"time",SimpleNamespace(
        monotonic=lambda:clock[0],perf_counter=real_time.perf_counter))
    original_exact=calculator._Sections.exact
    original_net=calculator._net_section
    calls=[]
    events=[]

    def exact(self,part,station,side="right"):
        if not calls:
            assert events[-1][0]=="sections"
            assert "已完成 0/" in events[-1][2]
        calls.append(station)
        clock[0]+=.6
        return original_exact(self,part,station,side)

    def net(*args,**kwargs):
        clock[0]+=.6
        return original_net(*args,**kwargs)

    monkeypatch.setattr(calculator._Sections,"exact",exact)
    monkeypatch.setattr(calculator,"_net_section",net)
    result=_calculate(mode,progress=lambda *event:events.append(event))

    assert result.quantities==pytest.approx(baseline.quantities)
    assert [s["station"] for s in result.sections]==[s["station"] for s in baseline.sections]
    for stage,end_fraction in (("sections",.4),("integration",.95)):
        updates=[(fraction,message) for event_stage,fraction,message in events if event_stage==stage]
        assert updates and all("试验暗涵 K" in message for _,message in updates)
        assert any(0.<fraction<end_fraction for fraction,_ in updates)
        assert updates[-1][0]==pytest.approx(end_fraction)
        done,total=map(int,re.search(r"已完成 (\d+)/(\d+) 张断面",updates[-1][1]).groups())
        assert done==total>1
        # Slow cuts produce useful intermediate updates without two callbacks per cut.
        assert len(updates)<2*len(calls)


def test_progress_uses_elapsed_time_throttling_and_forces_phase_boundaries(monkeypatch):
    clock=[0.]
    monkeypatch.setattr(calculator,"time",SimpleNamespace(monotonic=lambda:clock[0]))
    events=[]
    updates=calculator._SectionProgress(lambda *args:events.append(args),"sections","真实地形断面")
    asset={"asset_id":"fallback"}
    updates.report(asset,0.,0,100,0.,force=True)
    for done in range(1,100):
        clock[0]=done/100
        updates.report(asset,float(done),done,100,.4*done/100)
    assert len(events)==1
    clock[0]=1.
    updates.report(asset,99.,99,100,.396)
    updates.report(asset,100.,100,100,.4,force=True)
    assert len(events)==3
    assert "fallback K100.000；已完成 100/100" in events[-1][2]
    updates.report({"asset_id":"shifted","station_offset":-100.},0.,0,10,0.,force=True)
    assert "shifted K100.000" in events[-1][2]


@pytest.mark.parametrize("mode",["fixed","adaptive"])
def test_cancellation_is_checked_between_real_terrain_cuts(monkeypatch,mode):
    original=calculator._Sections.exact
    calls=[]

    def exact(self,part,station,side="right"):
        calls.append(station)
        return original(self,part,station,side)

    monkeypatch.setattr(calculator._Sections,"exact",exact)
    with pytest.raises(calculator.NetworkSectionCalculationError) as error:
        _calculate(mode,cancelled=lambda:len(calls)>=2)
    assert error.value.code=="cancelled"
    assert len(calls)==2
