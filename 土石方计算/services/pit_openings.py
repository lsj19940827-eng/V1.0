"""Plan extent of a four-sided pit daylighting on the original triangulation."""
import numpy as np
from shapely.geometry import Polygon, LineString, box, mapping
from shapely import set_precision, union_all

from .contracts import ConstructionInputError


def _clip(vertices, coefficient, bound):
    """Clip vertices in local x,y,height against one affine half-space."""
    if not vertices:
        return []
    result = []
    last = vertices[-1]
    last_distance = bound - np.dot(last, coefficient)
    for point in vertices:
        distance = bound - np.dot(point, coefficient)
        if (distance < 0.) != (last_distance < 0.):
            result.append(last + (point-last)*(last_distance/(last_distance-distance)))
        if distance >= 0.:
            result.append(point)
        last, last_distance = point, distance
    return result


def surveyed_opening(cfg, tin):
    """Return the connected projected TIN face patches above the excavation.

    Plan clipping locates daylight only. All measured volumes still come from
    actual vertical sections through the unchanged survey triangles.
    """
    from .pit_sections import offset_at_height
    origin, d = np.asarray(cfg["center"]), cfg["direction"]
    n = np.array([d[1], -d[0]])
    xy = tin.points[:,:2]-origin
    local = np.column_stack((xy@d, xy@n, tin.points[:,2]-cfg["floor"]))
    extent = cfg["extents"]
    bottom = box(-extent["back"], -extent["left"], extent["front"], extent["right"])
    axes = {"front":(1.,0.), "back":(-1.,0.), "left":(0.,-1.), "right":(0.,1.)}
    heights = {0., max(0., float(local[:,2].max()))}
    for grades in cfg["grades"].values():
        z = 0.
        for grade in grades[:-1]:
            z += grade.height
            heights.add(z)
    stages = sorted(heights)
    pieces, survey = [], []
    for low, high in zip(stages, stages[1:]):
        slopes, edges = {}, {}
        for side, grades in cfg["grades"].items():
            begin = offset_at_height(grades, low)
            end = offset_at_height(grades, high, upper_side=False)
            slopes[side] = (end-begin)/(high-low)
            edges[side] = (extent[side]+begin-slopes[side]*low, extent[side]+end)
        bounds = [-edges["back"][1], -edges["left"][1], edges["front"][1], edges["right"][1]]
        for first in range(0, len(tin.triangles), 65536):
            faces = local[tin.triangles[first:first+65536]]
            lo, hi = faces.min(axis=1), faces.max(axis=1)
            mask = ((lo[:,0] <= bounds[2]) & (hi[:,0] >= bounds[0]) &
                    (lo[:,1] <= bounds[3]) & (hi[:,1] >= bounds[1]))
            survey.extend(Polygon(v[:,:2]) for v in faces[mask])
            for triangle in faces[mask & (lo[:,2]<=high) & (hi[:,2]>=low)]:
                vertices = _clip(list(triangle), (0.,0.,-1.), -low)
                vertices = _clip(vertices, (0.,0.,1.), high)
                for side,(ax,ay) in axes.items():
                    vertices = _clip(vertices, (ax, ay, -slopes[side]), edges[side][0])
                if len(vertices) >= 3:
                    poly = Polygon(np.asarray(vertices)[:,:2])
                    if poly.area > 1e-15:
                        pieces.append(poly)
    if not pieces:
        return mapping(Polygon())
    surface = set_precision(union_all(pieces, grid_size=1e-9), 1e-9)
    faces = [surface] if surface.geom_type=="Polygon" else list(surface.geoms)
    opening = union_all([face for face in faces if face.intersects(bottom)])
    if opening.is_empty:
        return mapping(Polygon())
    # A free excavation edge ending on a survey boundary with positive cut
    # depth would truncate real earthwork. Check each touched boundary span.
    domain = union_all(survey, grid_size=1e-9)
    contact = domain.boundary.intersection(opening.boundary)
    edges = [contact] if contact.geom_type=="LineString" else contact.geoms if hasattr(contact,"geoms") else []
    from ..core.tin_interpolator import TINInterpolator
    interp = None
    for edge in edges:
        if edge.geom_type!="LineString" or edge.length<=1e-7:
            continue
        x,y = edge.interpolate(.5, normalized=True).coords[0]
        from .pit_sections import height_for_offset
        height = max(height_for_offset(cfg["grades"][side], ax*x+ay*y-extent[side])
                     for side,(ax,ay) in axes.items())
        interp = interp or TINInterpolator(tin)
        z = interp.query(*(origin+x*d+y*n))
        if z is None or z-cfg["floor"] > height+1e-6:
            raise ConstructionInputError("基坑实际开挖边界在有效测区内未接地")
    return mapping(opening)


def slice_spans(opening, local):
    if opening.is_empty:
        return []
    xmin,ymin,xmax,ymax = opening.bounds
    if local < xmin-1e-8 or local > xmax+1e-8:
        return []
    inset = min((xmax-xmin)/4, 1e-9)
    x = min(xmax-inset,max(xmin+inset,local))
    hit = opening.intersection(LineString([(x,ymin-1.),(x,ymax+1.)]))
    pieces = [hit] if hit.geom_type in ("LineString","Point") else getattr(hit,"geoms",())
    return [(p.bounds[1],p.bounds[3]) for p in pieces if not p.is_empty]
