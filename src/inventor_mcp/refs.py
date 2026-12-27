"""Reference strings: the short names tools use to point at geometry."""

import re
from typing import Any

import pywintypes

from inventor_mcp.com import ASSEMBLY, DRAWING, InventorError, mm, pt, vec

ORIGIN = {
    "yz plane": ("WorkPlanes", 1), "yz": ("WorkPlanes", 1), "xz plane": ("WorkPlanes", 2), "xz": ("WorkPlanes", 2),
    "xy plane": ("WorkPlanes", 3), "xy": ("WorkPlanes", 3), "x axis": ("WorkAxes", 1), "x": ("WorkAxes", 1),
    "y axis": ("WorkAxes", 2), "y": ("WorkAxes", 2), "z axis": ("WorkAxes", 3), "z": ("WorkAxes", 3),
    "center point": ("WorkPoints", 1), "origin": ("WorkPoints", 1),
}
SKETCH_KINDS = {"line": "SketchLines", "circle": "SketchCircles", "arc": "SketchArcs", "point": "SketchPoints",
                "spline": "SketchSplines", "ellipse": "SketchEllipses", "entity": "SketchEntities"}
SURFACES = {5890: "plane", 5891: "cylinder", 5892: "elliptical_cylinder", 5893: "cone", 5894: "elliptical_cone",
            5895: "torus", 5896: "sphere", 5897: "spline"}
CURVES = {5122: "line", 5123: "line", 5124: "circle", 5125: "arc", 5126: "ellipse", 5127: "elliptical_arc",
          5128: "spline", 5129: "polyline"}


def item(col: Any, key: str | int, what: str) -> Any:
    """Collection lookup with a useful message."""
    if isinstance(key, str) and re.fullmatch(r"#?\d+", key):
        key = int(key.lstrip("#"))
    if isinstance(key, int):
        if not 1 <= key <= col.Count:
            raise InventorError(f"There is no {what} number {key}; this has {col.Count}.")
        return col.Item(key)
    names = []
    for it in col:
        if it.Name.lower() == key.lower():
            return it
        names.append(it.Name)
    shown = ", ".join(names[:30]) + (" ..." if len(names) > 30 else "")
    raise InventorError(f"There is no {what} called '{key}'. Available: {shown or 'none'}.")


def occurrence(cdef: Any, path: str) -> Any:
    """'Sub:1|Bolt:2' to an occurrence, through any depth of sub-assembly."""
    parts = [p.strip() for p in path.split("|")]
    occ = item(cdef.Occurrences, parts[0], "component")
    for p in parts[1:]:
        occ = item(occ.SubOccurrences, p, "component")
    return occ


def sketch(cdef: Any, name: str | int) -> Any:
    return item(cdef.Sketches, name, "sketch")


def body(cdef: Any, name: str | int | None = None) -> Any:
    bodies = cdef.SurfaceBodies
    if bodies.Count == 0:
        raise InventorError("This model has no solid body yet.")
    return bodies.Item(1) if name is None else item(bodies, name, "body")


def _local(cdef: Any, ref: str) -> Any:
    text = ref.strip()
    low = text.lower()
    if low in ORIGIN:
        col, i = ORIGIN[low]
        return getattr(cdef, col).Item(i)
    m = re.fullmatch(r"(?:body:([^/]+)/)?(face|edge|vertex):(\d+)", text, re.I)
    if m:
        b = body(cdef, m[1])
        plural = {"face": "Faces", "edge": "Edges", "vertex": "Vertices"}[m[2].lower()]
        return item(getattr(b, plural), int(m[3]), m[2].lower())
    m = re.fullmatch(r"body:(.+)", text, re.I)
    if m:
        return body(cdef, m[1])
    m = re.fullmatch(r"(.+)/(line|circle|arc|point|spline|ellipse|entity):(\d+)", text, re.I)
    if m:
        return item(getattr(sketch(cdef, m[1]), SKETCH_KINDS[m[2].lower()]), int(m[3]), m[2].lower())
    for col in ("WorkPlanes", "WorkAxes", "WorkPoints", "Sketches", "Features"):
        try:
            group = getattr(cdef, col)
        except (AttributeError, pywintypes.com_error):
            continue
        for it in group:
            if it.Name.lower() == low:
                return it
    raise InventorError(f"Could not find '{ref}'. Use forms like 'XY Plane', 'Face:3', 'Edge:5', 'Sketch1/Line:2', "
                        "or in an assembly 'Part:1|Face:3'.")


def resolve(doc: Any, ref: str) -> Any:
    if doc.DocumentType == DRAWING:
        raise InventorError("Drawings have no model geometry to refer to.")
    cdef = doc.ComponentDefinition
    if "|" in ref:
        path, local = ref.rsplit("|", 1)
        occ = occurrence(cdef, path)
        low = local.strip().lower()
        if re.match(r"(body:|face:|edge:|vertex:)", low):
            return _local(occ, local)  # an occurrence's bodies are already in assembly space
        return occ.CreateGeometryProxy(_local(occ.Definition, local), None)
    if doc.DocumentType == ASSEMBLY:
        for occ in cdef.Occurrences:
            if occ.Name.lower() == ref.strip().lower():
                return occ
    return _local(cdef, ref)


def resolve_all(doc: Any, refs: list[str]) -> list[Any]:
    return [resolve(doc, r) for r in refs]


# --------------------------------------------------------------------------- describing geometry


def face_info(f: Any, ref: str) -> dict:
    kind = SURFACES.get(f.SurfaceType, "other")
    out: dict[str, Any] = {"ref": ref, "type": kind, "area_mm2": round(f.Evaluator.Area * 100, 4)}
    g = f.Geometry
    if kind == "plane":
        p = f.PointOnFace
        out["point"] = pt(p)
        # Geometry.Normal ignores the face's own sense; the evaluator points out of the material.
        out["normal"] = [round(n, 6) + 0.0 for n in f.Evaluator.GetNormalAtPoint([p.X, p.Y, p.Z], [])[1]]
    elif kind == "cylinder":
        out.update(radius=mm(g.Radius), axis_point=pt(g.BasePoint), axis=vec(g.AxisVector))
        n = f.Evaluator.GetNormalAtPoint([f.PointOnFace.X, f.PointOnFace.Y, f.PointOnFace.Z], [])[1]
        d = [a - b for a, b in zip((f.PointOnFace.X, f.PointOnFace.Y, f.PointOnFace.Z),
                                   (g.BasePoint.X, g.BasePoint.Y, g.BasePoint.Z))]
        ax = vec(g.AxisVector)
        along = sum(a * b for a, b in zip(d, ax))
        radial = [a - along * b for a, b in zip(d, ax)]
        out["is_hole"] = sum(a * b for a, b in zip(n, radial)) < 0
    elif kind == "cone":
        out.update(radius=mm(g.Radius), axis_point=pt(g.BasePoint), axis=vec(g.AxisVector))
    elif kind == "sphere":
        out.update(radius=mm(g.Radius), center=pt(g.CenterPoint))
    elif kind == "torus":
        out.update(major_radius=mm(g.MajorRadius), minor_radius=mm(g.MinorRadius), center=pt(g.CenterPoint))
    b = f.Evaluator.RangeBox
    out["box"] = [pt(b.MinPoint), pt(b.MaxPoint)]
    return out


def edge_info(e: Any, ref: str) -> dict:
    kind = CURVES.get(e.GeometryType, "other")
    out: dict[str, Any] = {"ref": ref, "type": kind}
    ev = e.Evaluator
    lo, hi = ev.GetParamExtents()
    out["length"] = mm(ev.GetLengthAtParam(lo, hi))
    if kind in ("circle", "arc"):
        out.update(radius=mm(e.Geometry.Radius), center=pt(e.Geometry.Center), axis=vec(e.Geometry.Normal))
    elif e.StartVertex is not None:
        out.update(start=pt(e.StartVertex.Point), end=pt(e.StopVertex.Point))
    return out
