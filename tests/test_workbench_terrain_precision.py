"""Real K3942.900122 shared-vertex cuts: preserve exact tiny intervals."""
from pathlib import Path
import numpy as np
import pytest
from 土石方计算.models.terrain import TINModel
from 土石方计算.core.terrain_sections import TerrainSectionIndex


@pytest.mark.parametrize("index,limit",[(0,3.1499999999999995),(1,4.199999999999999),(2,6.299999999999999)])
def test_real_vertex_cut_rechecks_exact_original_edges_without_merging(index,limit):
    fixture=Path(__file__).parent/"fixtures"/f"workbench_tin_exact_repro_{index}.npz"
    with np.load(fixture) as data:tin=TINModel(data["points"],data["triangles"])
    origin=[622114.2664068379,3479213.262763019]
    direction=[-.7991405443822907,.6011442342103732]
    legacy=TerrainSectionIndex(tin)
    def refuse_fallback(*args):
        raise ValueError("original_float_path_reported_conflict")
    legacy._exact_edge_section=refuse_fallback
    with pytest.raises(ValueError,match="original_float_path_reported_conflict"):
        legacy.section_line(origin,direction,-limit,limit)
    repaired=TerrainSectionIndex(tin)
    result=repaired.section_line(origin,direction,-limit,limit)
    offsets=[p[0] for p in result]
    assert all(b>a for a,b in zip(offsets,offsets[1:]))
    assert all(np.isfinite(z) for x,z in result)
    peak=[p for p in result if 1.3594690513<p[0]<1.3594690515]
    assert len(peak)==5
    assert max(p[0] for p in peak)-min(p[0] for p in peak)<1e-10
    # The exact shared vertex is 410.52m; its distinct approaching edge hits
    # retain their different offsets and heights, rather than being averaged.
    assert all(abs(z-410.52)<5e-11 for x,z in peak)
    assert next(z for x,z in result if x==0)==pytest.approx(408.9340772835563,abs=1e-12)
