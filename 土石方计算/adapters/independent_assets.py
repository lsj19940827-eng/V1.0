"""施工断面的实测地面与分级坡度。"""
import math
import numpy as np

from ..core.cross_section import CrossSectionCalculator
from ..models.section import SlopeGrade
from ..services.construction_templates import _number
from ..services.contracts import ConstructionInputError


def _ground_component(interp, origin, lateral, required):
    xmin, ymin, xmax, ymax = interp._tin.get_bbox()
    corners = np.asarray([(xmin, ymin), (xmin, ymax), (xmax, ymin), (xmax, ymax)])-origin
    projections = corners @ lateral
    data = interp.section_line(origin, lateral, float(projections.min()), float(projections.max()))
    parts, current = [], []
    for point in data:
        if math.isfinite(point[1]):
            current.append(point)
        elif current:
            parts.append(current)
            current = []
    if current:
        parts.append(current)
    left, right = min(0, required[0]), max(0, required[1])
    for part in parts:
        if len(part) > 1 and part[0][0] <= left+1e-9 and part[-1][0] >= right-1e-9:
            return part
    raise ConstructionInputError("结构、工作面或目标范围存在缺测地形；禁止跨孔洞或外推")


def _ground_at(ground, offset):
    if not ground[0][0]-1e-9 <= offset <= ground[-1][0]+1e-9:
        raise ConstructionInputError("施工边坡超出有效地形范围，未生成工程量")
    return CrossSectionCalculator._get_ground_elev_at_offset(ground, offset)


def _grades(construction, side):
    stages = construction.get("excavation_stages_"+side)
    if stages is None:
        return [SlopeGrade(_number(construction, "excavation_slope_"+side, nonnegative=True), math.inf, 0)]
    if not isinstance(stages, list) or not stages:
        raise ConstructionInputError("分级开挖坡必须为非空级段列表")
    return [SlopeGrade(_number(s, "slope", nonnegative=True),
                       math.inf if i == len(stages)-1 else _number(s, "height", positive=True),
                       _number(s, "berm_width", nonnegative=True)) for i, s in enumerate(stages)]
