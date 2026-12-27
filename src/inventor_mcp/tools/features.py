"""Part features."""

import math
import re
from typing import Any

import pywintypes

from inventor_mcp.app import tool
from inventor_mcp.com import (
    ASSEMBLY,
    DIRECTIONS,
    OPERATIONS,
    PART,
    InventorError,
    Value,
    angle,
    box,
    health,
    inv,
    length,
    mm,
    pick,
    rename,
    unit,
)
from inventor_mcp.refs import CURVES, SURFACES, body, item, resolve, resolve_all, sketch


def ctx(document: str | None) -> tuple[Any, Any, Any]:
    doc = inv.doc(document, PART)
    c = doc.ComponentDefinition
    return doc, c, c.Features


def compute(f: Any, c: Any, only: str | None = None) -> str:
    """State of a new feature.

    In a part with several bodies Inventor aims a cut or join at the first one and fails when that is not the one it
    meets. Then find the bodies it does meet, or use the one named in `only`.
    """
    h = health(f)
    if h != "DriverLost" or c.SurfaceBodies.Count < 2:
        return h
    hits = []
    try:
        for name in [only] if only else [b.Name for b in c.SurfaceBodies]:
            f.SetAffectedBodies(inv.collection([body(c, name)]))
            h = health(f)
            if h == "UpToDate":
                hits.append(name)
        if len(hits) > 1:
            f.SetAffectedBodies(inv.collection([body(c, n) for n in hits]))
            h = health(f)
        elif hits and hits[0] != name:
            f.SetAffectedBodies(inv.collection([body(c, hits[0])]))
            h = health(f)
    except (AttributeError, pywintypes.com_error):
        h = health(f)
    return h


def result(f: Any, c: Any, name: str | None = None) -> dict:
    """Name the feature, and fail (so that the change is rolled back) when it did not compute."""
    if name:
        rename(f, name)
    h = compute(f, c)
    if h not in ("UpToDate", "NewlyAdded"):
        raise InventorError(f"Inventor made the feature but could not compute it ({h}). Nothing was changed.")
    out = {"feature": f.Name, "bodies": c.SurfaceBodies.Count}
    if c.SurfaceBodies.Count:
        out["size_mm"] = box(c.PreciseRangeBox)["size"]
        try:
            out["volume_mm3"] = round(c.MassProperties.Volume * 1000, 3)
        except pywintypes.com_error:
            out["warning"] = "Inventor cannot work out the volume, so the shape probably crosses itself. Look at it."
    return out


def solid_profile(sk: Any) -> Any:
    try:
        return sk.Profiles.AddForSolid()
    except pywintypes.com_error:
        raise InventorError(f"'{sk.Name}' has no closed region to make a solid from.") from None


@tool("change", "Extrude")
def extrude(sketch_name: str, distance: Value | None = None, operation: str = "join", direction: str = "positive",
            extent: str = "distance", to: str | None = None, second_distance: Value | None = None, taper: Value = 0,
            name: str | None = None, document: str | None = None) -> dict:
    """Extrude every closed region of a sketch; a region inside another becomes a hole.

    operation: join, cut, intersect, new_body. direction: positive (along the sketch normal), negative, symmetric.
    extent: distance, all (through everything), to (up to the face or plane named in `to`).
    second_distance also extrudes the other way. taper is in degrees.
    """
    doc, c, f = ctx(document)
    d = f.ExtrudeFeatures.CreateExtrudeDefinition(solid_profile(sketch(c, sketch_name)), pick(OPERATIONS, operation, "operation"))
    way = pick(DIRECTIONS, direction, "direction")
    if extent == "all":
        d.SetThroughAllExtent(way)
    elif extent == "to":
        if not to:
            raise ValueError("extent 'to' needs a face or plane in `to`.")
        d.SetToExtent(resolve(doc, to))
    elif extent == "distance":
        if distance is None:
            raise ValueError("Give a distance.")
        d.SetDistanceExtent(length(distance), way)
        if second_distance is not None:
            d.SetDistanceExtentTwo(length(second_distance))
    else:
        raise ValueError("extent must be distance, all or to.")
    if taper not in (0, "0"):
        d.TaperAngle = angle(taper)
    return result(f.ExtrudeFeatures.Add(d), c, name)


@tool("change", "Revolve")
def revolve(sketch_name: str, axis: str, angle_deg: Value = 360, operation: str = "join", direction: str = "positive",
            name: str | None = None, document: str | None = None) -> dict:
    """Revolve a sketch around an axis: "Z Axis", an edge, or a sketch line such as "Sketch1/Line:1"."""
    doc, c, f = ctx(document)
    pr, ax, op = solid_profile(sketch(c, sketch_name)), resolve(doc, axis), pick(OPERATIONS, operation, "operation")
    if angle_deg == 360:
        r = f.RevolveFeatures.AddFull(pr, ax, op)
    else:
        r = f.RevolveFeatures.AddByAngle(pr, ax, angle(angle_deg), pick(DIRECTIONS, direction, "direction"), op)
    return result(r, c, name)


THREAD_TYPES = {"iso": ("ISO Metric profile", "6H", "6g"), "unc": ("ANSI Unified Screw Threads", "2B", "2A"),
                "unf": ("ANSI Unified Screw Threads", "2B", "2A"), "npt": ("NPT", "", ""),
                "bsp": ("BSP Pipe Threads", "", "")}


def thread_family(designation: str, thread_type: str | None, thread_class: str | None, internal: bool) -> tuple[str, str]:
    low = designation.lower()
    key = "iso" if re.match(r"m\d", low) else next((k for k in ("unc", "unf", "npt") if k in low), None)
    t, ci, ce = THREAD_TYPES.get(key, ("", "", ""))
    t, cl = thread_type or t, thread_class or (ci if internal else ce)
    if not t:
        raise ValueError("Give thread_type as Inventor names it, for example 'ISO Metric profile'.")
    return t, cl


@tool("change", "Hole")
def hole(sketch_name: str, diameter: Value | None = None, depth: Value | None = None, kind: str = "drilled",
         thread: str | None = None, thread_type: str | None = None, thread_class: str | None = None,
         thread_depth: Value | None = None, head_diameter: Value | None = None, head_depth: Value | None = None,
         head_angle: Value = 90, direction: str = "positive", flat_bottom: bool = False, name: str | None = None,
         document: str | None = None) -> dict:
    """Make holes at every hole centre point of a sketch (draw points with "hole_center": true).

    Leave depth out for through all. kind: drilled, counterbore or spotface (head_diameter, head_depth), or
    countersink (head_diameter, head_angle). direction positive drills into the face the sketch lies on, which is
    against the sketch normal. thread, such as "M6x1" or "1/4-20 UNC", taps the hole and replaces
    diameter; such threads are cosmetic, so use modelled_thread for real ones.
    """
    doc, c, f = ctx(document)
    sk, hf = sketch(c, sketch_name), f.HoleFeatures
    centers = [p for p in sk.SketchPoints if p.HoleCenter]
    if not centers:
        raise InventorError(f"'{sk.Name}' has no hole centre points.")
    place = hf.CreateSketchPlacementDefinition(inv.collection(centers))
    if thread:
        t, cl = thread_family(thread, thread_type, thread_class, True)
        size = hf.CreateTapInfo(True, t, thread, cl, thread_depth is None, *([length(thread_depth)] if thread_depth is not None else []))
    elif diameter is not None:
        size = length(diameter)
    else:
        raise ValueError("Give a diameter or a thread.")
    way = pick(DIRECTIONS, direction, "direction")
    stem = {"drilled": "Drilled", "counterbore": "CBore", "countersink": "CSink", "spotface": "SpotFace"}.get(kind)
    if stem is None:
        raise ValueError("kind must be drilled, counterbore, countersink or spotface.")
    head: list = []
    if kind != "drilled":
        second = angle(head_angle) if kind == "countersink" else (length(head_depth) if head_depth is not None else None)
        if head_diameter is None or second is None:
            raise ValueError(f"A {kind} hole needs head_diameter and {'head_angle' if kind == 'countersink' else 'head_depth'}.")
        head = [length(head_diameter), second]
    if depth is None:
        h = getattr(hf, f"Add{stem}ByThroughAllExtent")(place, size, way, *head)
    else:
        h = getattr(hf, f"Add{stem}ByDistanceExtent")(place, size, length(depth), way, *head, flat_bottom)
    return {**result(h, c, name), "holes": len(centers)}


def edges_of(doc: Any, refs: list[str]) -> Any:
    """Edges, and all the edges of any faces, as an edge collection."""
    out = []
    for r in refs:
        e = resolve(doc, r)
        out.extend(list(e.Edges) if "face:" in r.lower() else [e])
    return inv.collection(out, "Edge")


@tool("change", "Fillet")
def fillet(edges: list[str], radius: Value, name: str | None = None, document: str | None = None) -> dict:
    """Round edges. A face reference means all of that face's edges."""
    doc, c, f = ctx(document)
    return result(f.FilletFeatures.AddSimple(edges_of(doc, edges), length(radius)), c, name)


@tool("change", "Chamfer")
def chamfer(edges: list[str], distance: Value, angle_deg: Value | None = None, second_distance: Value | None = None,
            face: str | None = None, name: str | None = None, document: str | None = None) -> dict:
    """Bevel edges by a distance, by distance and angle, or by two distances. The last two are measured from `face`."""
    doc, c, f = ctx(document)
    cf, es = f.ChamferFeatures, edges_of(doc, edges)
    if angle_deg is None and second_distance is None:
        r = cf.AddUsingDistance(es, length(distance))
    else:
        if not face:
            raise ValueError("Give the face the first distance is measured on.")
        fc = resolve(doc, face)
        r = cf.AddUsingDistanceAndAngle(es, fc, length(distance), angle(angle_deg)) if angle_deg is not None \
            else cf.AddUsingTwoDistances(es, fc, length(distance), length(second_distance))
    return result(r, c, name)


@tool("change", "Shell")
def shell(thickness: Value, open_faces: list[str] | None = None, direction: str = "inside", name: str | None = None,
          document: str | None = None) -> dict:
    """Hollow a body, leaving the given faces open. direction: inside, outside or both."""
    doc, c, f = ctx(document)
    way = pick({"inside": "kInsideShellDirection", "outside": "kOutsideShellDirection", "both": "kBothSidesShellDirection"},
               direction, "direction")
    faces = inv.collection(resolve_all(doc, open_faces or []), "Face")
    return result(f.ShellFeatures.Add(f.ShellFeatures.CreateShellDefinition(faces, length(thickness), way)), c, name)


@tool("change", "Draft faces")
def draft(faces: list[str], fixed_plane: str, angle_deg: Value, name: str | None = None, document: str | None = None) -> dict:
    """Taper faces about the line where they meet a fixed plane or flat face, for moulding."""
    doc, c, f = ctx(document)
    d = f.FaceDraftFeatures.CreateFaceDraftDefinition()
    d.SetFixedPlane(inv.collection(resolve_all(doc, faces), "Face"), resolve(doc, fixed_plane), angle(angle_deg))
    return result(f.FaceDraftFeatures.Add(d), c, name)


@tool("change", "Sweep")
def sweep(profile_sketch: str, path: str, operation: str = "join", taper: Value = 0, name: str | None = None,
          document: str | None = None) -> dict:
    """Sweep a sketch along a path. path is one curve on it, such as "Sketch2/Line:1"; connected curves follow."""
    doc, c, f = ctx(document)
    p = f.CreatePath(resolve(doc, path))
    r = f.SweepFeatures.AddUsingPath(solid_profile(sketch(c, profile_sketch)), p, pick(OPERATIONS, operation, "operation"),
                                     inv.const("kNormalToPath"), angle(taper))
    return result(r, c, name)


@tool("change", "Loft")
def loft(sketches: list[str], operation: str = "join", closed: bool = False, rails: list[str] | None = None,
         name: str | None = None, document: str | None = None) -> dict:
    """Blend through two or more sketches in order. A section may also be a work point. rails are optional curves."""
    doc, c, f = ctx(document)
    sections = []
    for s in sketches:
        obj = resolve(doc, s)
        sections.append(solid_profile(obj) if hasattr(obj, "Profiles") else obj)
    d = f.LoftFeatures.CreateLoftDefinition(inv.collection(sections), pick(OPERATIONS, operation, "operation"))
    d.Closed = closed
    for r in rails or []:
        d.LoftRails.Add(resolve(doc, r))
    return result(f.LoftFeatures.Add(d), c, name)


@tool("change", "Coil")
def coil(profile_sketch: str, axis: str, pitch: Value, height: Value | None = None, revolutions: Value | None = None,
         operation: str = "join", reverse_axis: bool = False, clockwise: bool = True, taper: Value = 0,
         name: str | None = None, document: str | None = None) -> dict:
    """Coil a sketch around an axis, for springs and augers. Give a height or a number of revolutions."""
    doc, c, f = ctx(document)
    pr, ax, op = solid_profile(sketch(c, profile_sketch)), resolve(doc, axis), pick(OPERATIONS, operation, "operation")
    if (height is None) == (revolutions is None):
        raise ValueError("Give either height or revolutions.")
    tail = (op, reverse_axis, clockwise, angle(taper))
    r = f.CoilFeatures.AddByPitchAndHeight(pr, ax, length(pitch), length(height), *tail) if height is not None \
        else f.CoilFeatures.AddByPitchAndRevolution(pr, ax, length(pitch), revolutions, *tail)
    return result(r, c, name)


@tool("change", "Thread (cosmetic)")
def thread(face: str, designation: str, thread_type: str | None = None, thread_class: str | None = None,
           right_handed: bool = True, depth: Value | None = None, start_edge: str | None = None, name: str | None = None,
           document: str | None = None) -> dict:
    """Mark a round face as threaded, as drawings and hole tables expect. Shows a thread picture, not real geometry.

    designation as Inventor lists it: "M10x1.5", "7/16-20 UNF". Leave depth out for the full length.
    """
    doc, c, f = ctx(document)
    fc = resolve(doc, face)
    if SURFACES.get(fc.SurfaceType) != "cylinder":
        raise InventorError(f"{face} is not a round face.")
    from inventor_mcp.refs import face_info

    internal = face_info(fc, face)["is_hole"]
    t, cl = thread_family(designation, thread_type, thread_class, internal)
    info = f.ThreadFeatures.CreateStandardThreadInfo(internal, right_handed, t, designation, cl)
    edge = resolve(doc, start_edge) if start_edge else next(e for e in fc.Edges if CURVES.get(e.GeometryType) in ("circle", "arc"))
    args = [fc, edge, info, False, depth is None] + ([length(depth)] if depth is not None else [])
    r = f.ThreadFeatures.Add(*args)
    return {**result(r, c, name), "internal": internal, "class": cl}


def parse_thread(designation: str) -> tuple[float, float]:
    """Major diameter and pitch in mm from "M10x1.5", "M10", "7/16-20 UNF" or "#8-32 UNC"."""
    coarse = {1: .25, 1.2: .25, 1.6: .35, 2: .4, 2.5: .45, 3: .5, 4: .7, 5: .8, 6: 1, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2,
              16: 2, 18: 2.5, 20: 2.5, 22: 2.5, 24: 3, 27: 3, 30: 3.5, 33: 3.5, 36: 4, 42: 4.5, 48: 5}
    s = designation.strip()
    m = re.match(r"[Mm]\s*(\d+(?:\.\d+)?)(?:\s*[xX×]\s*(\d+(?:\.\d+)?))?$", s)
    if m:
        d = float(m[1])
        p = float(m[2]) if m[2] else coarse.get(d)
        if p:
            return d, p
    m = re.match(r"(?:(\d+)\s+)?(?:(\d+)/(\d+)|#(\d+)|(\d*\.\d+|\d+))\s*-\s*(\d+(?:\.\d+)?)", s)
    if m:
        inch = float(m[1] or 0)
        inch += int(m[2]) / int(m[3]) if m[2] else (0.060 + 0.013 * int(m[4]) if m[4] else float(m[5]))
        return inch * 25.4, 25.4 / float(m[6])
    raise ValueError(f"Could not read '{designation}'. Give major_diameter and pitch in mm instead.")


def handedness(feature: Any, origin: list[float], ax: list[float]) -> str | None:
    """Measure which way a helical edge turns: 'right' or 'left'."""
    for fc in feature.Faces:
        for e in fc.Edges:
            if CURVES.get(e.GeometryType) not in ("spline", None):
                continue
            ev = e.Evaluator
            lo, hi = ev.GetParamExtents()
            n = 200
            ts = [lo + (hi - lo) * i / n for i in range(n + 1)]
            pts = ev.GetPointAtParam(ts, [])[1]
            ref = [1, 0, 0] if abs(ax[0]) < 0.9 else [0, 1, 0]
            dot = sum(a * b for a, b in zip(ref, ax))
            u = [a - dot * b for a, b in zip(ref, ax)]
            k = math.sqrt(sum(a * a for a in u))
            u = [a / k for a in u]
            v = [ax[1] * u[2] - ax[2] * u[1], ax[2] * u[0] - ax[0] * u[2], ax[0] * u[1] - ax[1] * u[0]]
            turn, last, z0 = 0.0, None, None
            for i in range(n + 1):
                d = [pts[3 * i + j] - origin[j] for j in range(3)]
                z = sum(a * b for a, b in zip(d, ax))
                th = math.atan2(sum(a * b for a, b in zip(d, v)), sum(a * b for a, b in zip(d, u)))
                if last is not None:
                    turn += (th - last + math.pi) % (2 * math.pi) - math.pi
                last, z0 = th, z if z0 is None else z0
            if abs(turn) > math.pi and abs(z - z0) > 1e-4:
                return "right" if turn * (z - z0) > 0 else "left"
    return None


@tool("change", "Thread (real geometry)")
def modelled_thread(face: str, designation: str | None = None, major_diameter: float | None = None, pitch: float | None = None,
                    right_handed: bool = True, clearance: float = 0.0, name: str | None = None,
                    document: str | None = None) -> dict:
    """Cut a real 60 degree helical thread along the whole of a round face, for 3D printing, machining or renders.

    face is a hole at tap-drill size, or a shaft at the major diameter. Give a designation ("M10x1.5", "7/16-20 UNF"),
    or major_diameter and pitch in mm. clearance (mm, on the radius) loosens the fit, for example 0.15 for printing.
    The hand of the finished thread is measured and reported.
    """
    doc, c, f = ctx(document)
    if designation:
        d_, p_ = parse_thread(designation)
        major_diameter, pitch = major_diameter or d_, pitch or p_
    if not major_diameter or not pitch:
        raise ValueError("Give a designation, or major_diameter and pitch.")
    from inventor_mcp.refs import face_info

    fc = resolve(doc, face)
    info = face_info(fc, face)
    if info["type"] != "cylinder":
        raise InventorError(f"{face} is not a round face.")
    g, inside = fc.Geometry, info["is_hole"]
    o = [g.BasePoint.X, g.BasePoint.Y, g.BasePoint.Z]
    ax = [g.AxisVector.X, g.AxisVector.Y, g.AxisVector.Z]
    along = []
    for v in fc.Vertices:
        along.append(sum((getattr(v.Point, k) - o[i]) * ax[i] for i, k in enumerate("XYZ")))
    for e in fc.Edges:
        if CURVES.get(e.GeometryType) in ("circle", "arc"):
            ce = e.Geometry.Center
            along.append(sum((getattr(ce, k) - o[i]) * ax[i] for i, k in enumerate("XYZ")))
    lo, hi = min(along), max(along)
    P, R, rs, gap = pitch / 10.0, major_diameter / 20.0, g.Radius, clearance / 10.0
    if inside:
        if not 0.05 * P < R - rs < 0.95 * P:
            raise InventorError(f"The hole is {2 * mm(rs):.3f} mm wide; for this thread it should be about "
                                f"{major_diameter - 1.0825 * pitch:.2f} mm (tap drill about {major_diameter - pitch:.2f}).")
        tip, root = R + gap, rs - 0.02
        half_tip = P / 16
        half_root = half_tip + (tip - root) * math.tan(math.radians(30))
    else:
        if abs(R - rs) > 0.1 * P + 1e-6:
            raise InventorError(f"The shaft is {2 * mm(rs):.3f} mm wide; it should be the major diameter, {major_diameter:.3f} mm.")
        tip, root = R - 0.6134 * P - gap, rs + 0.02
        half_tip = P / 8
        half_root = half_tip + (root - tip) * math.tan(math.radians(30))
    if 2 * half_root > 1.35 * P:
        raise InventorError("That clearance is too large for this pitch.")

    radial = [1.0, 0, 0] if abs(ax[0]) < 0.9 else [0, 1.0, 0]
    dot = sum(a * b for a, b in zip(radial, ax))
    radial = [a - dot * b for a, b in zip(radial, ax)]
    k = math.sqrt(sum(a * a for a in radial))
    radial = [a / k for a in radial]
    at = lambda r, z: [o[i] + ax[i] * z + radial[i] * r for i in range(3)]  # noqa: E731
    P3 = lambda q: inv.tg.CreatePoint(*q)  # noqa: E731
    wp = c.WorkPlanes.AddFixed(P3(at(0, lo)), unit(ax), unit(radial))
    wa = c.WorkAxes.AddFixed(P3(at(0, lo)), unit(ax))
    wp.Visible = wa.Visible = False
    start, height = lo - 1.5 * P, (hi - lo) + 3 * P
    made, vol0, owner = None, c.MassProperties.Volume, fc.SurfaceBody.Name
    label = name or f"Modelled thread {designation or f'{major_diameter:g}x{pitch:g}'}"
    # Inventor's idea of the axis direction depends on the sketch, so try both ways and measure the outcome.
    for reverse in (False, True):
        sk = c.Sketches.Add(wp)
        q = [sk.ModelToSketchSpace(P3(at(r, z))) for r, z in ((root, start - half_root), (tip, start - half_tip),
                                                             (tip, start + half_tip), (root, start + half_root))]
        l1 = sk.SketchLines.AddByTwoPoints(q[0], q[1])
        l2 = sk.SketchLines.AddByTwoPoints(l1.EndSketchPoint, q[2])
        l3 = sk.SketchLines.AddByTwoPoints(l2.EndSketchPoint, q[3])
        sk.SketchLines.AddByTwoPoints(l3.EndSketchPoint, l1.StartSketchPoint)
        for clockwise in (True, False):
            try:
                r = f.CoilFeatures.AddByPitchAndHeight(sk.Profiles.AddForSolid(), wa, P, height,
                                                       inv.const("kCutOperation"), reverse, clockwise)
            except pywintypes.com_error:
                continue
            hand = None
            if compute(r, c, owner) == "UpToDate" and r.Faces.Count:
                hand = handedness(r, o, ax)
            if hand == ("right" if right_handed else "left"):
                made = r
                break
            r.Delete(True, False, True)
        if made:
            break
        sk.Delete()
    if not made:
        raise InventorError("Inventor could not cut this thread. Check that the face is a plain, full cylinder.")
    out = result(made, c, None)
    rename(made, unique(f, label))
    return {**out, "feature": made.Name, "hand": hand, "internal": inside, "major_diameter": round(major_diameter, 4),
            "pitch": round(pitch, 4), "length": mm(hi - lo), "removed_mm3": round((vol0 - c.MassProperties.Volume) * 1000, 3)}


def unique(features: Any, name: str) -> str:
    # Inventor feature names may not hold these characters.
    name = re.sub(r'[\\/:*?"<>|]', "-", name)
    used = {x.Name.lower() for x in features}
    n, out = 2, name
    while out.lower() in used:
        out, n = f"{name} ({n})", n + 1
    return out


COMPUTE = {"identical": "kIdenticalCompute", "adjust": "kAdjustToModelCompute", "optimized": "kOptimizedCompute"}


def parents(c: Any, names: list[str]) -> Any:
    return inv.collection([item(c.Features, n, "feature") for n in names])


@tool("change", "Rectangular pattern")
def rectangular_pattern(features: list[str], direction1: str, count1: Value, spacing1: Value, direction2: str | None = None,
                        count2: Value = 1, spacing2: Value = 10, reverse1: bool = False, reverse2: bool = False,
                        compute: str = "identical", name: str | None = None, document: str | None = None) -> dict:
    """Repeat features in a row or grid along edges or axes. compute: identical, adjust or optimized."""
    doc, c, f = ctx(document)
    rf = f.RectangularPatternFeatures
    d = rf.CreateDefinition(parents(c, features), resolve(doc, direction1), not reverse1, count1, length(spacing1))
    if direction2:
        d.YDirectionEntity = resolve(doc, direction2)
        d.NaturalYDirection, d.YCount, d.YSpacing = not reverse2, count2, length(spacing2)
    d.ComputeType = pick(COMPUTE, compute, "compute")
    return result(rf.AddByDefinition(d), c, name)


@tool("change", "Circular pattern")
def circular_pattern(features: list[str], axis: str, count: Value, total_angle: Value = 360, reverse: bool = False,
                     compute: str = "identical", name: str | None = None, document: str | None = None) -> dict:
    """Repeat features around an axis, spread evenly over total_angle."""
    doc, c, f = ctx(document)
    r = f.CircularPatternFeatures.Add(parents(c, features), resolve(doc, axis), not reverse, count, angle(total_angle), True,
                                      pick(COMPUTE, compute, "compute"))
    return result(r, c, name)


@tool("change", "Mirror")
def mirror(features: list[str], plane: str, compute: str = "identical", name: str | None = None,
           document: str | None = None) -> dict:
    """Mirror features across a plane or flat face."""
    doc, c, f = ctx(document)
    r = f.MirrorFeatures.Add(parents(c, features), resolve(doc, plane), False, pick(COMPUTE, compute, "compute"))
    return result(r, c, name)


@tool("change", "Combine bodies")
def combine(base: str, tools: list[str], operation: str = "join", keep_tools: bool = False, name: str | None = None,
            document: str | None = None) -> dict:
    """Join, cut or intersect solid bodies in one part. Bodies are given by name or number."""
    doc, c, f = ctx(document)
    r = f.CombineFeatures.Add(body(c, base), inv.collection([body(c, t) for t in tools]),
                              pick(OPERATIONS, operation, "operation"), keep_tools)
    return result(r, c, name)


@tool("change", "Split")
def split(tool_ref: str, mode: str = "body", body_name: str | None = None, remove_positive_side: bool = True,
          name: str | None = None, document: str | None = None) -> dict:
    """Split with a plane, face or sketch. mode: body (into two bodies), trim (throw one side away), faces."""
    doc, c, f = ctx(document)
    sf, t = f.SplitFeatures, resolve(doc, tool_ref)
    if mode == "body":
        r = sf.SplitBody(t, body(c, body_name))
    elif mode == "trim":
        r = sf.TrimSolid(t, body(c, body_name), remove_positive_side)
    elif mode == "faces":
        r = sf.SplitFaces(t, True, body(c, body_name))
    else:
        raise ValueError("mode must be body, trim or faces.")
    return result(r, c, name)


@tool("change", "Thicken or offset faces")
def thicken(faces: list[str], distance: Value, operation: str = "join", direction: str = "positive",
            name: str | None = None, document: str | None = None) -> dict:
    """Add or remove material over faces by a thickness."""
    doc, c, f = ctx(document)
    r = f.ThickenFeatures.Add(inv.collection(resolve_all(doc, faces), "Face"), length(distance),
                              pick(DIRECTIONS, direction, "direction"), pick(OPERATIONS, operation, "operation"))
    return result(r, c, name)


@tool("destroy", "Delete faces")
def delete_faces(faces: list[str], heal: bool = True, name: str | None = None, document: str | None = None) -> dict:
    """Remove faces and let the neighbours close the gap; useful for cleaning up imported models."""
    doc, c, f = ctx(document)
    return result(f.DeleteFaceFeatures.Add(inv.collection(resolve_all(doc, faces), "Face"), heal), c, name)


@tool("change", "Emboss or engrave")
def emboss(sketch_name: str, depth: Value, engrave: bool = False, direction: str = "positive", wrap_face: str | None = None,
           name: str | None = None, document: str | None = None) -> dict:
    """Raise or cut sketch shapes or text on a surface. wrap_face bends them around a round face."""
    doc, c, f = ctx(document)
    args = [solid_profile(sketch(c, sketch_name)), length(depth), pick(DIRECTIONS, direction, "direction")]
    if wrap_face:
        import pythoncom

        args += [pythoncom.Missing, resolve(doc, wrap_face)]
    ef = f.EmbossFeatures
    return result((ef.AddEngraveFromFace if engrave else ef.AddEmbossFromFace)(*args), c, name)


@tool("read", "List features")
def list_features(document: str | None = None) -> list:
    """Features of a part, or of an assembly, in order, with their type, state and parameters."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    out = []
    for f in doc.ComponentDefinition.Features:
        t = f._oleobj_.GetTypeInfo().GetDocumentation(-1)[0].replace("Feature", "") or "Feature"
        row = {"name": f.Name, "type": t, "state": health(f)}
        try:
            row["parameters"] = {p.Name: p.Expression for p in f.Parameters}
        except (AttributeError, pywintypes.com_error):
            pass
        out.append(row)
    return out


@tool("change", "Suppress or rename a feature")
def edit_feature(feature: str, new_name: str | None = None, suppressed: bool | None = None, document: str | None = None) -> dict:
    """Rename, suppress or unsuppress a feature. To change its sizes, use set_parameters."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    f = item(doc.ComponentDefinition.Features, feature, "feature")
    if new_name:
        rename(f, new_name)
    if suppressed is not None:
        f.Suppressed = suppressed
        doc.Update()
    return {"feature": f.Name, "suppressed": bool(f.Suppressed), "state": health(f)}


@tool("destroy", "Delete from a model")
def delete(refs: list[str], keep_sketches: bool = True, document: str | None = None) -> dict:
    """Delete features, sketches, work features, components or constraints by name. One undo step."""
    from inventor_mcp.tools.documents import problems

    doc = inv.doc(document, (PART, ASSEMBLY))
    c = doc.ComponentDefinition
    for r in refs:
        obj = None
        for f in c.Features:
            if f.Name.lower() == r.lower():
                obj = f
                f.Delete(keep_sketches, True, True)
                break
        if obj is None and doc.DocumentType == ASSEMBLY:
            for col in (c.Constraints, c.Joints):
                for x in col:
                    if x.Name.lower() == r.lower():
                        obj = x
                        x.Delete()
                        break
                if obj is not None:
                    break
        if obj is None:
            resolve(doc, r).Delete()
    doc.Update()
    return {"deleted": refs, "problems": problems(c)}


# --------------------------------------------------------------------------- sheet metal


def sheet(document: str | None) -> tuple[Any, Any, Any]:
    from inventor_mcp.tools.documents import SHEET_METAL

    doc, c, f = ctx(document)
    if doc.SubType.upper() != SHEET_METAL:
        raise InventorError("This is not a sheet metal part. Make one with new_document type='sheet_metal'.")
    return doc, c, f


@tool("change", "Sheet metal face")
def sheet_metal_face(sketch_name: str, thickness: Value | None = None, name: str | None = None, document: str | None = None) -> dict:
    """Make a flat sheet from a sketch. thickness overrides the sheet metal rule for the whole part."""
    doc, c, f = sheet(document)
    if thickness is not None:
        c.UseSheetMetalStyleThickness = False
        c.Thickness.Expression = thickness if isinstance(thickness, str) else f"{thickness} mm"
    d = f.FaceFeatures.CreateFaceFeatureDefinition(solid_profile(sketch(c, sketch_name)))
    return result(f.FaceFeatures.Add(d), c, name)


@tool("change", "Sheet metal flange")
def sheet_metal_flange(edges: list[str], distance: Value, angle_deg: Value = 90, name: str | None = None,
                       document: str | None = None) -> dict:
    """Bend up a flange along straight edges of a sheet."""
    doc, c, f = sheet(document)
    d = f.FlangeFeatures.CreateFlangeDefinition(edges_of(doc, edges), angle(angle_deg), length(distance))
    return result(f.FlangeFeatures.Add(d), c, name)


@tool("change", "Flat pattern")
def flat_pattern(document: str | None = None) -> dict:
    """Unfold a sheet metal part and give the flat size. export_file writes it as a DXF."""
    doc, c, f = sheet(document)
    if not c.HasFlatPattern:
        c.Unfold()
        c.FlatPattern.ExitEdit()
    fp = c.FlatPattern
    return {"length_mm": mm(fp.Length), "width_mm": mm(fp.Width), "thickness_mm": mm(c.Thickness.Value)}
