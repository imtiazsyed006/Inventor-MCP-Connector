"""Sketches and work geometry."""

import math
from typing import Any

from inventor_mcp.app import tool
from inventor_mcp.com import ASSEMBLY, PART, Value, angle, health, inv, length, mm, point, pt, rename, unit, vec
from inventor_mcp.refs import SKETCH_KINDS, resolve, sketch


def p2(sk: Any, p: list[float]) -> Any:
    """Two numbers are sketch coordinates; three are a model position dropped onto the sketch plane."""
    if len(p) == 3:
        return sk.ModelToSketchSpace(point(p))
    return inv.tg.CreatePoint2d(p[0] / 10.0, p[1] / 10.0)


def sk_info(sk: Any) -> dict:
    o = sk.SketchToModelSpace(inv.tg.CreatePoint2d(0, 0))
    x = sk.SketchToModelSpace(inv.tg.CreatePoint2d(1, 0))
    y = sk.SketchToModelSpace(inv.tg.CreatePoint2d(0, 1))
    axis = lambda a: [round(getattr(a, k) - getattr(o, k), 6) + 0.0 for k in ("X", "Y", "Z")]  # noqa: E731
    return {"sketch": sk.Name, "origin": pt(o), "x_axis": axis(x), "y_axis": axis(y)}


@tool("change", "Create a sketch")
def create_sketch(plane: str = "XY Plane", offset: Value = 0, name: str | None = None, project_edges: bool = False,
                  document: str | None = None) -> dict:
    """Start a sketch on a plane or flat face, optionally offset from it. Returns where its X and Y axes point.

    A non-zero offset adds a work plane. project_edges brings in the outline of a face.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    c = doc.ComponentDefinition
    base = resolve(doc, plane)
    if offset not in (0, "0", ""):
        base = c.WorkPlanes.AddByPlaneAndOffset(base, length(offset))
        base.Visible = False
    sk = c.Sketches.Add(base, project_edges)
    if name:
        rename(sk, name)
    return sk_info(sk)


@tool("change", "Draw in a sketch")
def draw(sketch_name: str, entities: list[dict], document: str | None = None) -> dict:
    """Add geometry to a sketch. Points are [x, y] in the sketch, or [x, y, z] in the model.

    Each entity is one of:
      {"type":"line","points":[p1,p2,...],"closed":false}       a chain that shares its end points
      {"type":"circle","center":p,"radius":r}  or "diameter"
      {"type":"arc","center":p,"radius":r,"start":deg,"sweep":deg}  or  {"type":"arc","points":[start,mid,end]}
      {"type":"rectangle","corners":[p1,p2]}  or  {"type":"rectangle","center":p,"width":w,"height":h}
      {"type":"polygon","center":p,"radius":r,"sides":6,"rotation":0,"inscribed":true}
      {"type":"slot","points":[c1,c2],"width":w}
      {"type":"spline","points":[p1,p2,...]}
      {"type":"ellipse","center":p,"major":a,"minor":b,"rotation":0}
      {"type":"point","at":p,"hole_center":true}
      {"type":"text","at":p,"text":"ABC","height":5}
    Add "construction":true for construction geometry. Returns a reference for each piece.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    sk = sketch(doc.ComponentDefinition, sketch_name)
    made = []
    for e in entities:
        before = {k: getattr(sk, col).Count for k, col in SKETCH_KINDS.items() if k != "entity"}
        items = _draw(sk, e)
        if e.get("construction"):
            for it in items:
                it.Construction = True
        new = [f"{sk.Name}/{k.capitalize()}:{i}" for k, col in SKETCH_KINDS.items() if k not in ("entity", "point")
               for i in range(before[k] + 1, getattr(sk, col).Count + 1)]
        if e["type"].lower() == "point":
            new = [f"{sk.Name}/Point:{sk.SketchPoints.Count}"]
        made.append({"type": e["type"], "refs": new})
    return {"sketch": sk.Name, "drawn": made}


def _draw(sk: Any, e: dict) -> list:
    kind = e.get("type", "").lower()
    lines = sk.SketchLines
    if kind == "line":
        ps = [p2(sk, p) for p in e["points"]]
        out = [lines.AddByTwoPoints(ps[0], ps[1])]
        for p in ps[2:]:
            out.append(lines.AddByTwoPoints(out[-1].EndSketchPoint, p))
        if e.get("closed"):
            if len(ps) < 3:
                raise ValueError("A closed line chain needs at least three points.")
            out.append(lines.AddByTwoPoints(out[-1].EndSketchPoint, out[0].StartSketchPoint))
        return out
    if kind == "circle":
        r = e["radius"] if "radius" in e else e["diameter"] / 2
        return [sk.SketchCircles.AddByCenterRadius(p2(sk, e["center"]), r / 10.0)]
    if kind == "arc":
        if "points" in e:
            a, m, b = (p2(sk, p) for p in e["points"])
            return [sk.SketchArcs.AddByThreePoints(a, m, b)]
        return [sk.SketchArcs.AddByCenterStartSweepAngle(p2(sk, e["center"]), e["radius"] / 10.0,
                                                         math.radians(e.get("start", 0)), math.radians(e["sweep"]))]
    if kind == "rectangle":
        if "corners" in e:
            return list(lines.AddAsTwoPointRectangle(*(p2(sk, p) for p in e["corners"])))
        c, w, h = p2(sk, e["center"]), e["width"] / 20.0, e["height"] / 20.0
        return list(lines.AddAsTwoPointRectangle(inv.tg.CreatePoint2d(c.X - w, c.Y - h), inv.tg.CreatePoint2d(c.X + w, c.Y + h)))
    if kind == "polygon":
        c, r, t = p2(sk, e["center"]), e["radius"] / 10.0, math.radians(e.get("rotation", 0))
        rim = inv.tg.CreatePoint2d(c.X + r * math.cos(t), c.Y + r * math.sin(t))
        return list(lines.AddAsPolygon(int(e["sides"]), c, rim, bool(e.get("inscribed", True))))
    if kind == "slot":
        a, b = (p2(sk, p) for p in e["points"])
        return list(sk.AddStraightSlotByCenterToCenter(a, b, e["width"] / 10.0))
    if kind == "spline":
        return [sk.SketchSplines.Add(inv.collection([p2(sk, p) for p in e["points"]]))]
    if kind == "ellipse":
        t = math.radians(e.get("rotation", 0))
        return [sk.SketchEllipses.Add(p2(sk, e["center"]), inv.tg.CreateUnitVector2d(math.cos(t), math.sin(t)),
                                      e["major"] / 10.0, e["minor"] / 10.0)]
    if kind == "point":
        return [sk.SketchPoints.Add(p2(sk, e["at"]), bool(e.get("hole_center", True)))]
    if kind == "text":
        size = e.get("height", 5) / 10.0
        body = str(e["text"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return [sk.TextBoxes.AddFitted(p2(sk, e["at"]), f"<StyleOverride FontSize='{size}'>{body}</StyleOverride>")]
    raise ValueError(f"Unknown sketch entity '{kind}'.")


@tool("change", "Project geometry into a sketch")
def project_geometry(sketch_name: str, refs: list[str], document: str | None = None) -> dict:
    """Project edges, work features or points onto a sketch, so that the sketch follows the model."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    sk = sketch(doc.ComponentDefinition, sketch_name)
    for r in refs:
        sk.AddByProjectingEntity(resolve(doc, r))
    return {"sketch": sk.Name, "projected": len(refs)}


@tool("change", "Dimension a sketch")
def add_dimension(sketch_name: str, kind: str, refs: list[str], value: Value | None = None, name: str | None = None,
                  document: str | None = None) -> dict:
    """Add a driving dimension and set its value (mm, degrees or an expression).

    kind: length (one line), distance (two points), horizontal, vertical (two points), offset (line and entity),
    radius, diameter (circle or arc), angle (two lines). name renames the parameter. Refs look like "Sketch1/Line:2",
    "Sketch1/Point:3".
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    sk = sketch(doc.ComponentDefinition, sketch_name)
    es = [resolve(doc, r if "/" in r else f"{sk.Name}/{r}") for r in refs]
    dc = sk.DimensionConstraints
    k = kind.lower()

    def near(*qs: Any) -> Any:
        return inv.tg.CreatePoint2d(sum(q.X for q in qs) / len(qs) + 0.5, sum(q.Y for q in qs) / len(qs) + 0.5)

    orient = {"length": "kAlignedDim", "distance": "kAlignedDim", "horizontal": "kHorizontalDim", "vertical": "kVerticalDim"}
    if k in orient:
        a, b = (es[0].StartSketchPoint, es[0].EndSketchPoint) if len(es) == 1 else es
        d = dc.AddTwoPointDistance(a, b, inv.const(orient[k]), near(a.Geometry, b.Geometry))
    elif k == "offset":
        d = dc.AddOffset(es[0], es[1], near(es[0].Geometry.MidPoint), False)
    elif k in ("radius", "diameter"):
        d = getattr(dc, f"Add{k.capitalize()}")(es[0], near(es[0].CenterSketchPoint.Geometry))
    elif k == "angle":
        d = dc.AddTwoLineAngle(es[0], es[1], near(es[0].Geometry.MidPoint, es[1].Geometry.MidPoint))
    else:
        raise ValueError("kind must be length, distance, horizontal, vertical, offset, radius, diameter or angle.")
    p = d.Parameter
    if name:
        rename(p, name)
    if value is not None:
        p.Expression = value if isinstance(value, str) else f"{value} {'deg' if k == 'angle' else 'mm'}"
        sk.Solve()
    return {"parameter": p.Name, "expression": p.Expression}


GEOMETRIC = {"coincident": "AddCoincident", "collinear": "AddCollinear", "concentric": "AddConcentric",
             "equal_length": "AddEqualLength", "equal_radius": "AddEqualRadius", "fix": "AddGround",
             "horizontal": "AddHorizontal", "vertical": "AddVertical", "horizontal_align": "AddHorizontalAlign",
             "vertical_align": "AddVerticalAlign", "midpoint": "AddMidpoint", "parallel": "AddParallel",
             "perpendicular": "AddPerpendicular", "symmetric": "AddSymmetry", "tangent": "AddTangent",
             "smooth": "AddSmooth"}


@tool("change", "Constrain a sketch")
def add_sketch_constraint(sketch_name: str, kind: str, refs: list[str], document: str | None = None) -> dict:
    """Add a geometric constraint between sketch entities.

    kind: coincident, collinear, concentric, equal_length, equal_radius, fix, horizontal, vertical, horizontal_align,
    vertical_align, midpoint, parallel, perpendicular, symmetric (two entities and an axis), tangent, smooth.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    sk = sketch(doc.ComponentDefinition, sketch_name)
    if kind.lower() not in GEOMETRIC:
        raise ValueError(f"kind must be one of: {', '.join(GEOMETRIC)}.")
    es = [resolve(doc, r if "/" in r else f"{sk.Name}/{r}") for r in refs]
    getattr(sk.GeometricConstraints, GEOMETRIC[kind.lower()])(*es)
    return {"sketch": sk.Name, "added": kind}


@tool("read", "Sketch details")
def sketch_info(sketch_name: str, document: str | None = None) -> dict:
    """Everything in a sketch, with references and sketch coordinates, plus its dimensions."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    sk = sketch(doc.ComponentDefinition, sketch_name)
    out: dict[str, Any] = {**sk_info(sk), "health": health(sk), "consumed": bool(sk.Consumed), "entities": []}
    for i, l in enumerate(sk.SketchLines, 1):
        out["entities"].append({"ref": f"{sk.Name}/Line:{i}", "start": pt(l.StartSketchPoint.Geometry),
                                "end": pt(l.EndSketchPoint.Geometry), "construction": bool(l.Construction)})
    for i, c in enumerate(sk.SketchCircles, 1):
        out["entities"].append({"ref": f"{sk.Name}/Circle:{i}", "center": pt(c.CenterSketchPoint.Geometry), "radius": mm(c.Radius)})
    for i, a in enumerate(sk.SketchArcs, 1):
        out["entities"].append({"ref": f"{sk.Name}/Arc:{i}", "center": pt(a.CenterSketchPoint.Geometry), "radius": mm(a.Radius),
                                "start": pt(a.StartSketchPoint.Geometry), "end": pt(a.EndSketchPoint.Geometry)})
    for i, p in enumerate(sk.SketchPoints, 1):
        out["entities"].append({"ref": f"{sk.Name}/Point:{i}", "at": pt(p.Geometry), "hole_center": bool(p.HoleCenter)})
    out["splines"], out["ellipses"] = sk.SketchSplines.Count, sk.SketchEllipses.Count
    out["dimensions"] = [{"parameter": d.Parameter.Name, "expression": d.Parameter.Expression}
                         for d in sk.DimensionConstraints]
    return out


@tool("change", "Work plane")
def add_work_plane(method: str, refs: list[str] | None = None, value: Value = 0, origin: list[float] | None = None,
                   x_axis: list[float] | None = None, y_axis: list[float] | None = None, name: str | None = None,
                   document: str | None = None) -> dict:
    """Add a work plane.

    method: offset (plane + value mm), angle (line, plane + value degrees), three_points, point_normal
    (point, line or curve it is normal to), parallel_through_point (plane, point), midplane (two planes),
    tangent (plane, curved face; near `origin`), fixed (origin, x_axis, y_axis in model space; not in assemblies).
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    wp, es, m = doc.ComponentDefinition.WorkPlanes, [resolve(doc, r) for r in refs or []], method.lower()
    if m == "offset":
        w = wp.AddByPlaneAndOffset(es[0], length(value))
    elif m == "angle":
        w = wp.AddByLinePlaneAndAngle(es[0], es[1], angle(value))
    elif m == "three_points":
        w = wp.AddByThreePoints(*es)
    elif m == "point_normal":
        w = wp.AddByNormalToCurve(es[1], es[0])
    elif m == "parallel_through_point":
        w = wp.AddByPlaneAndPoint(es[0], es[1])
    elif m == "midplane":
        w = wp.AddByTwoPlanes(es[0], es[1])
    elif m == "tangent":
        w = wp.AddByPlaneAndTangent(es[0], es[1], point(origin or [0, 0, 0]))
    elif m == "fixed":
        w = wp.AddFixed(point(origin or [0, 0, 0]), unit(x_axis or [1, 0, 0]), unit(y_axis or [0, 1, 0]))
    else:
        raise ValueError("Unknown method for a work plane.")
    if name:
        rename(w, name)
    pl = w.Plane
    return {"plane": w.Name, "point": pt(pl.RootPoint), "normal": vec(pl.Normal), "health": health(w)}


@tool("change", "Work axis")
def add_work_axis(method: str, refs: list[str] | None = None, origin: list[float] | None = None,
                  direction: list[float] | None = None, name: str | None = None, document: str | None = None) -> dict:
    """Add a work axis.

    method: line (an edge or sketch line), cylinder (a round face), two_points, two_planes, normal (point, plane),
    fixed (origin and direction; not in assemblies).
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    wa, es = doc.ComponentDefinition.WorkAxes, [resolve(doc, r) for r in refs or []]
    calls = {"line": "AddByLine", "cylinder": "AddByRevolvedFace", "two_points": "AddByTwoPoints",
             "two_planes": "AddByTwoPlanes", "normal": "AddByPointAndPlane"}
    m = method.lower()
    if m == "fixed":
        w = wa.AddFixed(point(origin or [0, 0, 0]), unit(direction or [0, 0, 1]))
    elif m in calls:
        w = getattr(wa, calls[m])(*es)
    else:
        raise ValueError(f"method must be one of: {', '.join(calls)}, fixed.")
    if name:
        rename(w, name)
    return {"axis": w.Name, "point": pt(w.Line.RootPoint), "direction": vec(w.Line.Direction)}


@tool("change", "Work point")
def add_work_point(method: str = "fixed", refs: list[str] | None = None, at: list[float] | None = None,
                   name: str | None = None, document: str | None = None) -> dict:
    """Add a work point.

    method: fixed (at; not in assemblies), on (a vertex or sketch point), midpoint (an edge), two_lines,
    three_planes, intersect (a line and a plane or face), sphere_center.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    wps, es = doc.ComponentDefinition.WorkPoints, [resolve(doc, r) for r in refs or []]
    calls = {"on": "AddByPoint", "midpoint": "AddByMidPoint", "two_lines": "AddByTwoLines", "three_planes": "AddByThreePlanes",
             "intersect": "AddByCurveAndEntity", "sphere_center": "AddBySphereCenterPoint"}
    m = method.lower()
    if m == "fixed":
        if at is None:
            raise ValueError("Give `at` as [x, y, z].")
        w = wps.AddFixed(point(at))
    elif m in calls:
        w = getattr(wps, calls[m])(*es)
    else:
        raise ValueError(f"method must be one of: fixed, {', '.join(calls)}.")
    if name:
        rename(w, name)
    return {"point": w.Name, "at": pt(w.Point)}


@tool("change", "Show or hide")
def set_visibility(refs: list[str], visible: bool, document: str | None = None) -> dict:
    """Show or hide work features, sketches, bodies or components."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    for r in refs:
        resolve(doc, r).Visible = visible
    return {"changed": refs, "visible": visible}
