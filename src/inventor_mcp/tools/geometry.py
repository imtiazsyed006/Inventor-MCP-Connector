"""Finding and measuring geometry."""

import math
from typing import Any

from inventor_mcp.app import tool
from inventor_mcp.com import ASSEMBLY, PART, InventorError, box, deg, gap, inv, mm, point, pt
from inventor_mcp.refs import edge_info, face_info, occurrence, resolve


def owner(doc: Any, component: str | None) -> tuple[Any, str]:
    if doc.DocumentType == ASSEMBLY:
        if not component:
            raise InventorError("In an assembly, give the component to look in.")
        return occurrence(doc.ComponentDefinition, component), component + "|"
    return doc.ComponentDefinition, ""


def bodies(own: Any, only: str | None) -> list[tuple[Any, str]]:
    many = own.SurfaceBodies.Count > 1
    out = [(b, f"Body:{i}/" if many else "") for i, b in enumerate(own.SurfaceBodies, 1)
           if only is None or only in (b.Name, str(i)) or only.lower() == f"body:{i}"]
    if not out:
        raise InventorError("No such body." if only else "This model has no solid body yet.")
    return out


def close(a: list[float], b: list[float], tol: float) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def span(p: Any, q: Any) -> float:
    return math.dist((p.X, p.Y, p.Z), (q.X, q.Y, q.Z))


def pieces(obj: Any) -> list[Any] | None:
    """The faces of a body, or the face or edge itself; None for anything without real edges of its own."""
    if hasattr(obj, "GetClosestPointTo"):
        return [obj]
    return list(obj.Faces) if hasattr(obj, "Faces") and hasattr(obj, "IsSolid") else None


def nearest(parts: list[Any], p: Any) -> Any:
    return min((x.GetClosestPointTo(p) for x in parts), key=lambda q: span(p, q))


def true_gap(a: Any, b: Any) -> tuple[float, Any, Any]:
    """Smallest distance between two bounded shapes, and the points where it is.

    Inventor measures flat faces as if they went on for ever. Instead, bounce between the closest points of the two
    shapes, starting from every corner and from the middle of every face and edge, and keep the best.
    """
    pa, pb = pieces(a), pieces(b)
    seeds: dict[tuple, tuple[float, Any, bool]] = {}
    for own, other in ((pa, b), (pb, a)):
        rb = other.RangeBox if hasattr(other, "RangeBox") else other.Evaluator.RangeBox
        lo, hi = (rb.MinPoint.X, rb.MinPoint.Y, rb.MinPoint.Z), (rb.MaxPoint.X, rb.MaxPoint.Y, rb.MaxPoint.Z)
        for x in own:
            pts = [x.PointOnFace if hasattr(x, "PointOnFace") else x.PointOnEdge]
            pts += [v.Point for v in x.Vertices] if hasattr(x, "Vertices") else \
                [v.Point for v in (x.StartVertex, x.StopVertex) if v is not None]
            for p in pts:
                xyz = (p.X, p.Y, p.Z)
                away = math.hypot(*(max(m - v, v - n, 0) for v, m, n in zip(xyz, lo, hi)))
                seeds[(*(round(v, 6) for v in xyz), own is pa)] = (away, p, own is pa)
    best: tuple[float, Any, Any] | None = None
    # Starting points that lie nearest the other shape's box are the promising ones.
    close_by = sorted(seeds.values(), key=lambda s: s[0])[:24]
    ranked = sorted((span(p, nearest(pb if on_a else pa, p)), i) for i, (_, p, on_a) in enumerate(close_by))
    for _, i in ranked[:5]:
        _, p, on_a = close_by[i]
        p, last = p if on_a else nearest(pa, p), math.inf
        for _ in range(60):
            q = nearest(pb, p)
            p = nearest(pa, q)
            d = span(p, q)
            if last - d < 1e-9:
                break
            last = d
        if best is None or d < best[0]:
            best = (d, p, q)
    return best


def rank(rows: list[tuple[float, dict]], limit: int) -> dict:
    rows.sort(key=lambda r: r[0])
    return {"found": len(rows), "items": [r[1] for r in rows[:limit]]}


@tool("read", "Find faces")
def find_faces(type: str | None = None, normal: list[float] | None = None, radius: float | None = None,
               holes_only: bool = False, near: list[float] | None = None, min_area: float = 0, body: str | None = None,
               component: str | None = None, limit: int = 40, document: str | None = None) -> dict:
    """List faces with their references, sizes and positions.

    Filters: type (plane, cylinder, cone, sphere, torus, spline), normal (outward direction of flat faces), radius,
    holes_only (round holes), min_area in mm2. near sorts by distance to a point; otherwise the largest come first.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    own, prefix = owner(doc, component)
    if normal:
        k = math.sqrt(sum(n * n for n in normal))
        normal = [n / k for n in normal]
    here, rows = point(near) if near else None, []
    for b, bp in bodies(own, body):
        for i, f in enumerate(b.Faces, 1):
            info = face_info(f, f"{prefix}{bp}Face:{i}")
            if type and info["type"] != type.lower():
                continue
            if normal and not (info["type"] == "plane" and close(info["normal"], normal, 1e-3)):
                continue
            if radius is not None and abs(info.get("radius", -1e9) - radius) > 1e-3:
                continue
            if (holes_only and not info.get("is_hole")) or info["area_mm2"] < min_area:
                continue
            key = -info["area_mm2"]
            if here is not None:
                key = span(f.GetClosestPointTo(here), here)
                info["distance"] = mm(key)
            rows.append((key, info))
    return rank(rows, limit)


@tool("read", "Find edges")
def find_edges(type: str | None = None, radius: float | None = None, direction: list[float] | None = None,
               at_z: float | None = None, face: str | None = None, near: list[float] | None = None, body: str | None = None,
               component: str | None = None, limit: int = 40, document: str | None = None) -> dict:
    """List edges with their references, lengths and positions.

    Filters: type (line, circle, arc, ellipse, spline), radius, direction (of straight edges, either way),
    at_z (whole edge at that height), face (only edges of that face). near sorts by distance to a point.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    own, prefix = owner(doc, component)
    keys = {e.TransientKey for e in resolve(doc, face).Edges} if face else None
    if direction:
        k = math.sqrt(sum(n * n for n in direction))
        direction = [n / k for n in direction]
    here, rows = point(near) if near else None, []
    for b, bp in bodies(own, body):
        for i, e in enumerate(b.Edges, 1):
            if keys is not None and e.TransientKey not in keys:
                continue
            info = edge_info(e, f"{prefix}{bp}Edge:{i}")
            if type and info["type"] != type.lower():
                continue
            if radius is not None and abs(info.get("radius", -1e9) - radius) > 1e-3:
                continue
            if direction:
                if info["type"] != "line":
                    continue
                d = [y - x for x, y in zip(info["start"], info["end"])]
                k = math.sqrt(sum(v * v for v in d)) or 1
                if abs(abs(sum(x * y / k for x, y in zip(d, direction))) - 1) > 1e-5:
                    continue
            if at_z is not None:
                zs = [info[k][2] for k in ("start", "end", "center") if k in info]
                if not zs or any(abs(z - at_z) > 1e-3 for z in zs) or (info.get("axis") and abs(abs(info["axis"][2]) - 1) > 1e-4):
                    continue
            key = -info["length"]
            if here is not None:
                key = span(e.GetClosestPointTo(here), here)
                info["distance"] = mm(key)
            rows.append((key, info))
    return rank(rows, limit)


@tool("read", "List bodies")
def list_bodies(document: str | None = None, component: str | None = None) -> list:
    """Solid and surface bodies with their size and volume."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    own, prefix = owner(doc, component)
    return [{"ref": f"{prefix}Body:{i}", "name": b.Name, "solid": bool(b.IsSolid), "faces": b.Faces.Count,
             "edges": b.Edges.Count, "volume_mm3": round(b.Volume(0.1) * 1000, 3) if b.IsSolid else None,
             "visible": bool(b.Visible), "box_mm": box(b.RangeBox)} for i, b in enumerate(own.SurfaceBodies, 1)]


@tool("read", "Measure")
def measure(a: str, b: str, kind: str = "distance", document: str | None = None) -> dict:
    """Smallest distance or the angle between two things: faces, edges, bodies, work features or components.

    kind: distance; angle; or plane_distance, where flat faces count as endless, as for a thickness or an offset.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    x, y = resolve(doc, a), resolve(doc, b)
    if kind == "angle":
        return {"angle_deg": deg(inv.app.MeasureTools.GetAngle(x, y))}
    if kind == "distance" and pieces(x) and pieces(y):
        d, p, q = true_gap(x, y)
        return {"distance_mm": mm(d), "from": pt(p), "to": pt(q)}
    if kind not in ("distance", "plane_distance"):
        raise ValueError("kind must be distance, plane_distance or angle.")
    return {"distance_mm": mm(gap(x, y))}


@tool("read", "What is selected")
def get_selection(document: str | None = None) -> list:
    """What the person has selected in Inventor, so that they can point at things."""
    doc = inv.doc(document)
    out = []
    for obj in doc.SelectSet:
        t = obj._oleobj_.GetTypeInfo().GetDocumentation(-1)[0]
        row: dict[str, Any] = {"type": t.replace("Proxy", "")}
        for part in ("Face", "Edge"):
            if t in (part, part + "Proxy"):
                prefix = ""
                if t.endswith("Proxy"):
                    prefix = "|".join(o.Name for o in obj.ContainingOccurrence.OccurrencePath) + "|"
                own = obj.ContainingOccurrence if prefix else doc.ComponentDefinition
                many = own.SurfaceBodies.Count > 1
                for bi, b in enumerate(own.SurfaceBodies, 1):
                    for i, g in enumerate(getattr(b, part + "s"), 1):
                        if g.TransientKey == obj.TransientKey:
                            ref = f"{prefix}{f'Body:{bi}/' if many else ''}{part}:{i}"
                            row.update((face_info if part == "Face" else edge_info)(g, ref))
        if "ref" not in row:
            try:
                row["ref"] = obj.Name
            except Exception:  # noqa: BLE001 - not everything has a name
                pass
        out.append(row)
    return out


@tool("app", "Select in Inventor")
def select(refs: list[str], document: str | None = None) -> dict:
    """Highlight things in Inventor's window, to show the person what is meant. Replaces the selection."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    doc.SelectSet.Clear()
    for r in refs:
        doc.SelectSet.Select(resolve(doc, r))
    return {"selected": refs}
