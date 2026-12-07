# -*- coding: utf-8 -*-
"""根据设计尺寸和施工参数生成断面轮廓。"""

from __future__ import annotations

from .construction_rules import effective_construction

from copy import deepcopy
import math

from .contracts import ConstructionInputError, finite_number


def _number(data, key, *, positive=False, nonnegative=False):
    value = finite_number(data.get(key), key)
    if positive and value <= 0 or nonnegative and value < 0:
        raise ConstructionInputError(f"参数 {key} 必须为{'正数' if positive else '非负数'}")
    return value


def _close(points):
    result = [[float(x), float(z)] for x, z in points]
    if not result or result[0] != result[-1]:
        result.append(result[0][:])
    return result


def _rectangle(left, right, bottom, top):
    if left >= right or bottom >= top:
        raise ConstructionInputError("矩形范围必须有正宽度与高度")
    return _close([(left, bottom), (right, bottom), (right, top), (left, top)])


def _validate_ring(ring, name):
    """只检测和拒绝无效轮廓，不使用自动修复改变工程形状。"""
    if len(ring) < 4 or ring[0] != ring[-1]:
        raise ConstructionInputError(f"{name} 必须是闭合多边形")
    for point in ring:
        if len(point) != 2:
            raise ConstructionInputError(f"{name} 的点必须为偏距和高程")
        for value in point:
            finite_number(value, name)
    area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))
    if area2 <= 1e-10:
        raise ConstructionInputError(f"{name} 必须按逆时针排列且面积为正")
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    edges = list(zip(ring, ring[1:]))
    for i, (a, b) in enumerate(edges):
        if math.hypot(a[0]-b[0], a[1]-b[1]) < 1e-12:
            raise ConstructionInputError(f"{name} 含零长度边")
        for j in range(i+2, len(edges)):
            if i == 0 and j == len(edges)-1:
                continue
            c, d = edges[j]
            ab_c, ab_d = cross(a,b,c), cross(a,b,d)
            cd_a, cd_b = cross(c,d,a), cross(c,d,b)
            if ab_c * ab_d < -1e-14 and cd_a * cd_b < -1e-14:
                raise ConstructionInputError(f"{name} 自相交")


def _offset_open_profile(inner, wall, base):
    """平行偏移衬砌下缘和侧壁，渠口封口线保持原高程。"""
    lines = []
    for a, b in zip(inner, inner[1:] + inner[:1]):
        dx, dz = b[0]-a[0], b[1]-a[1]
        length = math.hypot(dx, dz)
        if length <= 1e-12:
            raise ConstructionInputError("渠断面存在零长度边")
        thickness = 0.0 if a[1] == b[1] == max(p[1] for p in inner) else (
            base if a[1] == b[1] == 0 else wall)
        lines.append(([a[0]+dz/length*thickness, a[1]-dx/length*thickness], [dx, dz]))
    outer = []
    for index, (p, direction) in enumerate(lines):
        q, previous = lines[index-1]
        denom = previous[0]*direction[1]-previous[1]*direction[0]
        if abs(denom) < 1e-12:
            raise ConstructionInputError("相邻衬砌边平行，无法确定外轮廓")
        delta = [p[0]-q[0], p[1]-q[1]]
        t = (delta[0]*direction[1]-delta[1]*direction[0])/denom
        # Keep a horizontal crest on its exact specified elevation. A rounded
        # intersection creates a thin cap that collapses at project elevations.
        x = p[0] if direction[0] == 0 else q[0]+t*previous[0]
        z = p[1] if direction[1] == 0 else q[1]+t*previous[1]
        outer.append([x, z])
    ring = _close(outer)
    _validate_ring(ring, "衬砌外包")
    return ring


def _section_outer(section_type, section, arc_segments):
    """返回以渠底或管轴为基准的外包轮廓，永久占位包含全部内部空腔。"""
    if section_type == "box_foundation":
        width = _number(section,"foundation_width",positive=True)
        height = _number(section,"foundation_height",positive=True)
        return [_rectangle(-width/2,width/2,0,height)], {"reference":"foundation_base","height":height}
    is_open = section_type.endswith("channel")
    wall = _number(section, "wall_thickness", positive=not is_open, nonnegative=is_open)
    if section_type in {"circular_culvert", "circular_siphon", "circular_channel"}:
        diameter = _number(section, "inner_diameter", positive=True)
        radius = diameter/2 + wall
        count = _number(section, "pipe_count", positive=True)
        if count != int(count):
            raise ConstructionInputError("pipe_count 必须为正整数")
        spacing = _number(section, "pipe_spacing", nonnegative=True)
        pitch = 2*radius + spacing
        offsets = [(index-(int(count)-1)/2)*pitch for index in range(int(count))]
        rings = [_close([(offset+radius*math.cos(2*math.pi*i/arc_segments),
                          radius*math.sin(2*math.pi*i/arc_segments)) for i in range(arc_segments)])
                 for offset in offsets]
        return rings, {"outer_diameter": 2*radius, "pipe_offsets": offsets,
                       "reference": "pipe_axis", "height": radius,
                       "height_basis": "above_pipe_axis"}
    if section_type == "u_channel":
        radius = _number(section, "inner_radius", positive=True)
        height = _number(section, "inner_height", positive=True)
        theta = finite_number(section.get("u_arc_angle_degrees", 180.0), "U形底弧圆心角")
        alpha = finite_number(section.get("u_side_angle_degrees", 0.0), "U形侧墙外倾角")
        if not 0 < theta <= 360 or not 0 <= alpha < 90:
            raise ConstructionInputError("U形底弧圆心角须在(0,360]度，侧墙外倾角须在[0,90)度")
        half = math.radians(theta)/2
        alpha = math.radians(alpha)
        join_height = radius*(1-math.cos(half))
        if height < join_height-1e-12:
            raise ConstructionInputError("U形渠高不得低于底弧段高度")
        outer_radius = radius+wall
        # 原净形：底弧圆心(0,R)，侧墙由弧端按alpha外倾。
        # 外包为等法向壁厚；偏移侧墙与外圆求交，非切接时保留真实角部。
        px = radius*math.sin(half)+wall*math.cos(alpha)
        pz = join_height-wall*math.sin(alpha)
        ux, uz = math.sin(alpha), math.cos(alpha)
        projection = px*ux+(pz-radius)*uz
        discriminant = projection*projection+outer_radius**2-px**2-(pz-radius)**2
        if discriminant < -1e-12:
            raise ConstructionInputError("U形外壁与外底弧不能衔接")
        if abs(half+alpha-math.pi/2) < 1e-12:
            jx, jz = outer_radius*math.sin(half), radius-outer_radius*math.cos(half)
        else:
            root = math.sqrt(max(0.0, discriminant))
            distance = min((-projection-root, -projection+root), key=abs)
            jx, jz = px+distance*ux, pz+distance*uz
        right_angle = math.atan2(jz-radius, jx)
        if jz > height:
            # 大于半圆的底弧外偏后可能越过渠顶，沿实际渠顶截断外包。
            right_angle = math.asin((height-radius)/outer_radius)
            jx, jz = outer_radius*math.cos(right_angle), height
        half_count = max(1, math.ceil((math.pi/2+right_angle)*arc_segments/math.pi))
        left_angle, end_angle = math.pi-right_angle, 2*math.pi+right_angle
        points = [(outer_radius*math.cos(left_angle+(end_angle-left_angle)*i/(2*half_count)),
                   radius+outer_radius*math.sin(left_angle+(end_angle-left_angle)*i/(2*half_count)))
                  for i in range(2*half_count+1)]
        # 精确复用交点，避免三角函数末位差制造侧墙端缝。
        points[0], points[-1] = (-jx,jz), (jx,jz)
        top_x = px+(height-pz)*math.tan(alpha)
        if height > jz+1e-12:
            points += [(top_x,height),(-top_x,height)]
        ring = _close(points)
        _validate_ring(ring,"U形衬砌外包")
        return [ring], {"reference": "inner_invert", "height": height,
                       "u_arc_angle_degrees": theta, "u_side_angle_degrees": math.degrees(alpha),
                       "u_shell_thickness_basis": "uniform_normal_wall_thickness"}
    width = _number(section, "inner_width", positive=True)
    base = _number(section, "base_thickness", positive=not is_open, nonnegative=is_open)
    if section_type == "arch_culvert":
        wall_height = _number(section, "wall_height", nonnegative=True)
        angle = _number(section, "arch_angle_degrees", positive=True)
        roof = _number(section, "roof_thickness", positive=True)
        if angle > 180:
            raise ConstructionInputError("圆拱暗涵模板仅支持不大于180度的上拱")
        half_angle = math.radians(angle)/2
        inner_radius = width/(2*math.sin(half_angle))
        center = wall_height-inner_radius*math.cos(half_angle)
        outer_radius = inner_radius+roof
        half_width = width/2+wall
        if half_width > outer_radius:
            raise ConstructionInputError("侧墙外宽大于拱外半径，无法衔接外拱")
        end_angle = math.acos(half_width/outer_radius)
        points = [(-half_width,-base),(half_width,-base)]
        points += [(outer_radius*math.cos(end_angle+i*(math.pi-2*end_angle)/arc_segments),
                    center+outer_radius*math.sin(end_angle+i*(math.pi-2*end_angle)/arc_segments))
                   for i in range(arc_segments+1)]
        return [_close(points)], {"reference": "inner_invert", "height": center+outer_radius}
    height = _number(section, "inner_height", positive=True)
    if section_type == "rectangular_culvert":
        roof = _number(section, "roof_thickness", positive=True)
        return [_rectangle(-width/2-wall,width/2+wall,-base,height+roof)], {
            "reference": "inner_invert", "height": height+roof}
    if section_type == "rectangular_channel":
        inner = [(-width/2,0),(width/2,0),(width/2,height),(-width/2,height)]
    elif section_type == "trapezoidal_channel":
        slope = _number(section, "inner_side_slope", nonnegative=True)
        inner = [(-width/2,0),(width/2,0),(width/2+slope*height,height),
                 (-width/2-slope*height,height)]
    elif section_type == "compound_trapezoidal_channel":
        lower_h = _number(section, "compound_lower_height", positive=True)
        bench = _number(section, "compound_bench_width", positive=True)
        upper_m = _number(section, "compound_upper_slope", nonnegative=True)
        lower_m = _number(section, "compound_lower_slope", nonnegative=True)
        right_m = _number(section, "compound_right_slope", nonnegative=True)
        if lower_h >= height:
            raise ConstructionInputError("复式梯形平台高差必须小于总渠高")
        left_lower = -width/2-lower_m*lower_h
        inner = [(-width/2,0),(width/2,0),(width/2+right_m*height,height),
                 (left_lower-bench-upper_m*(height-lower_h),height),
                 (left_lower-bench,lower_h),(left_lower,lower_h)]
    else:
        raise ConstructionInputError(f"不支持的断面类型：{section_type}")
    return [_offset_open_profile(inner,wall,base)], {"reference": "inner_invert", "height": height}


def validate_construction_profile(asset, settings) -> dict:
    """独立参数校验入口，问题可直接显示在参数编辑器中。"""
    try:
        _section_outer(asset.get("section_type"), asset.get("section", {}), 32)
        construction = effective_construction(asset)
        mode=construction.get("installation_mode","buried")
        if asset.get("section_type") in {"circular_culvert","circular_siphon","circular_channel"} and mode not in {
            "buried","exposed","elevated"}:
            raise ConstructionInputError("管道安装方式必须为 buried/exposed/elevated")
        if mode=="buried" or asset.get("section_type") not in {"circular_culvert","circular_siphon","circular_channel"}:
            for field in ("working_space_left", "working_space_right", "bedding_thickness", "bedding_extension"):
                _number(construction,field,nonnegative=True)
            for side in ("left","right"):
                _excavation_side(0.0,0.0,10000.0,side,construction)
        if construction.get("target_mode") not in {"restore_terrain","union_terrain","finished_profile"}:
            raise ConstructionInputError("必须明确恢复原地面、原地面并入堤身或设计完成面")
        base, top = _number(settings,"base_z"), _number(settings,"clip_top_z")
        if base >= top:
            raise ConstructionInputError("共同域底高程必须低于上裁剪高程")
    except ConstructionInputError as exc:
        return {"valid":False,"issues":[{"severity":"error","message":str(exc)}]}
    return {"valid":True,"issues":[]}


def _excavation_side(offset, floor, top, side, construction):
    """分级坡逐级外扩；末级延伸至上裁剪面，中间平台宽度单列。"""
    direction=-1 if side=="left" else 1
    stages=construction.get("excavation_stages_"+side)
    if stages is None:
        slope=_number(construction,"excavation_slope_"+side,nonnegative=True)
        return [[offset,floor],[offset+direction*slope*(top-floor),top]]
    if not isinstance(stages,list) or not stages:
        raise ConstructionInputError("分级开挖坡必须为非空级段列表")
    points=[[offset,floor]]
    for index,stage in enumerate(stages):
        height = None if index == len(stages)-1 and stage.get("height") is None else _number(stage,"height",positive=True)
        slope=_number(stage,"slope",nonnegative=True)
        berm=_number(stage,"berm_width",nonnegative=True)
        end_z=top if index==len(stages)-1 else points[-1][1]+height
        if end_z>=top and index<len(stages)-1:
            raise ConstructionInputError("中间分级坡已超过上裁剪面，请提高clip_top_z或调整级高")
        x=points[-1][0]+direction*slope*(end_z-points[-1][1])
        points.append([x,end_z])
        if index<len(stages)-1 and berm>0:
            points.append([x+direction*berm,end_z])
    return points


def build_construction_section(asset, *, station, origin, tangent, settings, vertical_slope=0.0):
    """正偏距向右，第二坐标为绝对高程；共同域只用于裁剪。"""
    stype, section, construction = asset["section_type"], asset["section"], effective_construction(asset)
    arc_segments = int(settings.get("arc_segments",64))
    if arc_segments < 16 or arc_segments > 2048:
        raise ConstructionInputError("arc_segments 必须在16至2048之间")
    rings, metadata = _section_outer(stype,section,arc_segments)
    z = finite_number(origin[2],"设计高程")
    # 倾斜圆管在竖直横断面中为椭圆，施工槽和垫层须覆盖真实外包。
    vertical_factor = math.hypot(1.0, finite_number(vertical_slope,"管轴纵坡")) if (
        metadata["reference"]=="pipe_axis") else 1.0
    permanent = [[[x, y*vertical_factor+z] for x,y in ring] for ring in rings]
    p_left=min(p[0] for ring in permanent for p in ring)
    p_right=max(p[0] for ring in permanent for p in ring)
    p_bottom=min(p[1] for ring in permanent for p in ring)
    p_top=max(p[1] for ring in permanent for p in ring)
    unburied=metadata["reference"]=="pipe_axis" and construction.get("installation_mode","buried") in {"exposed","elevated"}
    bedding=0.0 if unburied else _number(construction,"bedding_thickness",nonnegative=True)
    extension=0.0 if unburied else _number(construction,"bedding_extension",nonnegative=True)
    left=p_left-extension-(0.0 if unburied else _number(construction,"working_space_left",nonnegative=True))
    right=p_right+extension+(0.0 if unburied else _number(construction,"working_space_right",nonnegative=True))
    floor=p_bottom-bedding
    base,top=_number(settings,"base_z"),_number(settings,"clip_top_z")
    if not base < floor <= p_bottom < p_top < top:
        raise ConstructionInputError("共同域上下界未完整覆盖结构、垫层和槽底")
    if stype in {"u_channel","trapezoidal_channel"} and not unburied:
        from .section_geometry import section_structure, add_foundation_materials, channel_crown_excavation_path
        structure=add_foundation_materials(section_structure(asset,elevation=z,arc_segments=arc_segments),construction)
        lower=channel_crown_excavation_path(asset,structure)
        right_trace=_excavation_side(*lower[-1],top,"right",construction)
        left_trace=_excavation_side(*lower[0],top,"left",construction)
        excavation=[_close([*lower,*right_trace[1:],*reversed(left_trace)])]
    else:
        excavation=[] if unburied else [_close(_excavation_side(right,floor,top,"right",construction)+
                                               list(reversed(_excavation_side(left,floor,top,"left",construction))))]
    # 明渠墙顶以上必须保持开敞，不能把施工槽内该区域恢复成填土。
    open_air=[]
    if stype.endswith("channel") and stype!="circular_channel":
        from shapely.geometry import Polygon, box
        for ring in excavation:
            above=Polygon(ring).intersection(box(-1e12,p_top,1e12,top))
            if not above.is_empty:
                from shapely.geometry.polygon import orient
                open_air.append(_close(list(orient(above,sign=1).exterior.coords)))
    measured=[] if bedding == 0 else [_rectangle(p_left-extension,p_right+extension,floor,p_bottom)]
    mode=construction.get("target_mode")
    target=[]
    if mode == "union_terrain":
        crest=z+metadata["height"]
        shoulder_left=_number(construction,"bank_top_width_left",nonnegative=True)
        shoulder_right=_number(construction,"bank_top_width_right",nonnegative=True)
        slope_left=_number(construction,"bank_slope_left",nonnegative=True)
        slope_right=_number(construction,"bank_slope_right",nonnegative=True)
        crown_left,crown_right=p_left-shoulder_left,p_right+shoulder_right
        target=[_close([(crown_left-slope_left*(crest-base),base),
                       (crown_right+slope_right*(crest-base),base),
                       (crown_right,crest),(crown_left,crest)])]
    elif mode == "finished_profile":
        profile=construction.get("target_profile")
        if not profile or len(profile)<2:
            raise ConstructionInputError("finished_profile 必须提供从左到右的 target_profile")
        if any(profile[i][0]>=profile[i+1][0] for i in range(len(profile)-1)):
            raise ConstructionInputError("target_profile 偏距必须递增")
        target=[_close([(profile[0][0],base),(profile[-1][0],base)]+list(reversed(profile)))]
    elif mode != "restore_terrain":
        raise ConstructionInputError("target_mode 未明确")
    all_rings=excavation+permanent+measured+target+open_air
    minimum=min(p[0] for ring in all_rings for p in ring)
    maximum=max(p[0] for ring in all_rings for p in ring)
    domain=[_rectangle(minimum,maximum,base,top)]
    for name, region in (("开挖",excavation),("永久占位",permanent),("垫层",measured),("目标包络",target),("明渠开敞空间",open_air)):
        for ring in region:
            _validate_ring(ring,name)
            if any(p[1] < base-1e-9 or p[1] > top+1e-9 for p in ring):
                raise ConstructionInputError(f"{name} 超出共同域上下界")
    dx,dy=finite_number(tangent[0],"tangent_x"),finite_number(tangent[1],"tangent_y")
    length=math.hypot(dx,dy)
    if length<=1e-12:
        raise ConstructionInputError("横断面切向量不能为零")
    dx,dy=dx/length,dy/length
    return {"station":float(station),"origin":list(origin),"tangent":[dx,dy,0.0],
            "lateral":[dy,-dx,0.0],"up":[0.0,0.0,1.0],
            "coordinate_mode":"offset_absolute_elevation","excavation":excavation,
            "target":target,"permanent":permanent,"measured":measured,"open_air":open_air,
            "measured_envelope":deepcopy(measured),"domain":domain,
            "target_mode":mode,"trench_floor_z":floor,
            "domain_semantics":"calculation_clip_only", "template_metadata":metadata}
