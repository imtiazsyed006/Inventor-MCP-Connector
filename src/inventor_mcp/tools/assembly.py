"""Components, constraints, joints, interference and bill of materials."""

import math
from typing import Any

import pywintypes

from inventor_mcp.app import tool
from inventor_mcp.com import ASSEMBLY, DOC_TYPES, InventorError, Value, angle, box, deg, gap, health, inv, length, mm, pick, pt, rename, vec
from inventor_mcp.config import check_read
from inventor_mcp.refs import item, occurrence, resolve

BOM_KINDS = {"default": "kDefaultBOMStructure", "normal": "kNormalBOMStructure", "phantom": "kPhantomBOMStructure",
             "reference": "kReferenceBOMStructure", "purchased": "kPurchasedBOMStructure",
             "inseparable": "kInseparableBOMStructure"}


def rotation(rx: float, ry: float, rz: float) -> list[list[float]]:
    """Turn about X, then Y, then Z (all fixed axes)."""
    a, b, c = (math.radians(v) for v in (rx, ry, rz))
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    return [[cc * cb, cc * sb * sa - sc * ca, cc * sb * ca + sc * sa],
            [sc * cb, sc * sb * sa + cc * ca, sc * sb * ca - cc * sa],
            [-sb, cb * sa, cb * ca]]


def placement(position: list[float] | None, rotate: list[float] | None, matrix: list[float] | None) -> Any:
    if matrix is not None:
        if len(matrix) != 16:
            raise ValueError("matrix needs 16 numbers, row by row, with the position in mm.")
        cells = [float(v) for v in matrix]
        for i in (3, 7, 11):
            cells[i] /= 10.0
        return inv.matrix(cells)
    r, p = rotation(*(rotate or [0, 0, 0])), position or [0, 0, 0]
    return inv.matrix([*r[0], p[0] / 10, *r[1], p[1] / 10, *r[2], p[2] / 10, 0, 0, 0, 1])


def euler(m: list[float]) -> list[float]:
    sb = -m[8]
    if abs(sb) > 1 - 1e-9:
        return [deg(math.atan2(-m[6], m[5])), deg(math.copysign(math.pi / 2, sb)), 0.0]
    return [deg(math.atan2(m[9], m[10])), deg(math.asin(sb)), deg(math.atan2(m[4], m[0]))]


def occ_info(o: Any, path: str = "", detail: bool = True) -> dict:
    out: dict[str, Any] = {"ref": path or o.Name}
    if o.Suppressed:
        return {**out, "suppressed": True}
    out["type"] = DOC_TYPES.get(o.DefinitionDocumentType, "other")
    try:
        out["file"] = o.ReferencedDocumentDescriptor.FullDocumentName
    except (AttributeError, pywintypes.com_error):
        pass
    if detail:
        m = o.Transformation.GetMatrixData()
        out.update(position=[mm(m[3]), mm(m[7]), mm(m[11])], rotation_xyz=euler(m), grounded=bool(o.Grounded),
                   visible=bool(o.Visible))
        try:
            out["box_mm"] = box(o.RangeBox)
        except pywintypes.com_error:
            pass
    return out


@tool("read", "List components")
def list_components(document: str | None = None, depth: int = 1, contains: str | None = None, detail: bool = True,
                    limit: int = 300) -> dict:
    """Components of an assembly with file, position (mm), rotation (degrees about X, Y, Z) and size.

    depth goes into sub-assemblies; nested ones are written "Sub:1|Bolt:2". contains filters by name.
    """
    doc = inv.doc(document, ASSEMBLY)
    rows: list[dict] = []
    total = 0

    def walk(occs: Any, prefix: str, level: int) -> None:
        nonlocal total
        for o in occs:
            path = prefix + o.Name
            if not contains or contains.lower() in o.Name.lower():
                total += 1
                if len(rows) < limit:
                    rows.append(occ_info(o, path, detail))
            if level < depth and not o.Suppressed and o.DefinitionDocumentType == ASSEMBLY:
                walk(o.SubOccurrences, path + "|", level + 1)

    walk(doc.ComponentDefinition.Occurrences, "", 1)
    return {"total": total, "components": rows}


@tool("change", "Place a component")
def place_component(path: str, position: list[float] | None = None, rotate: list[float] | None = None,
                    matrix: list[float] | None = None, count: int = 1, grounded: bool = False, name: str | None = None,
                    document: str | None = None) -> dict:
    """Put a part or assembly file into the assembly.

    position in mm, rotate in degrees about the fixed X, then Y, then Z axis; or a full 4x4 matrix, row by row.
    """
    doc = inv.doc(document, ASSEMBLY)
    file, m, made = check_read(path), placement(position, rotate, matrix), []
    for i in range(max(1, count)):
        o = doc.ComponentDefinition.Occurrences.Add(file, m)
        o.Grounded = grounded
        if name:
            rename(o, name if count == 1 else f"{name}:{i + 1}")
        made.append(occ_info(o))
    return {"placed": made}


@tool("change", "Move a component")
def move_component(component: str, position: list[float] | None = None, rotate: list[float] | None = None,
                   matrix: list[float] | None = None, relative: bool = False, ignore_constraints: bool = False,
                   document: str | None = None) -> dict:
    """Move or turn a component, to an absolute place or by an amount when relative is true.

    Leaving out position or rotate keeps that part. Constraints may pull it back unless ignore_constraints.
    """
    doc = inv.doc(document, ASSEMBLY)
    o = occurrence(doc.ComponentDefinition, component)
    old = o.Transformation
    if matrix is not None:
        new = placement(None, None, matrix)
        if relative:
            new = old.Copy()
            new.PreMultiplyBy(placement(None, None, matrix))
    else:
        d = list(old.GetMatrixData())
        r = [d[0:3], d[4:7], d[8:11]]
        p = [d[3], d[7], d[11]]
        if rotate is not None:
            q = rotation(*rotate)
            r = [[sum(q[i][k] * r[k][j] for k in range(3)) for j in range(3)] for i in range(3)] if relative else q
        if position is not None:
            p = [a / 10.0 + (b if relative else 0) for a, b in zip(position, p)]
        new = inv.matrix([*r[0], p[0], *r[1], p[1], *r[2], p[2], 0, 0, 0, 1])
    grounded = o.Grounded
    if grounded:
        o.Grounded = False
    if ignore_constraints:
        o.SetTransformWithoutConstraints(new)
    else:
        o.Transformation = new
    if grounded:
        o.Grounded = True
    return occ_info(o, component)


@tool("change", "Change a component")
def edit_component(component: str, new_name: str | None = None, grounded: bool | None = None, visible: bool | None = None,
                   suppressed: bool | None = None, enabled: bool | None = None, flexible: bool | None = None,
                   opacity: float | None = None, bom_structure: str | None = None, replace_with: str | None = None,
                   replace_all: bool = False, document: str | None = None) -> dict:
    """Rename, ground, hide, suppress or replace a component, or set its opacity (0-1) and BOM structure.

    bom_structure: default or reference for this copy; normal, phantom, purchased or inseparable change the file it
    comes from, so every copy. replace_all swaps every copy.
    """
    doc = inv.doc(document, ASSEMBLY)
    o = occurrence(doc.ComponentDefinition, component)
    if suppressed is False and o.Suppressed:
        o.Unsuppress()
    if replace_with:
        o.Replace(check_read(replace_with), replace_all)
    for attr, v in (("Grounded", grounded), ("Visible", visible), ("Enabled", enabled), ("Flexible", flexible),
                    ("OverrideOpacity", opacity)):
        if v is not None:
            setattr(o, attr, v)
    if bom_structure:
        kind = pick(BOM_KINDS, bom_structure, "bom_structure")
        # Inventor lets one copy be default or reference; the rest belong to the part or assembly file itself.
        (o if bom_structure.lower() in ("default", "reference") else o.Definition).BOMStructure = kind
    if new_name:
        rename(o, new_name)
    if suppressed:
        name = o.Name
        o.Suppress()
        return {"ref": name, "suppressed": True}
    return occ_info(o)


@tool("change", "Add a constraint")
def add_constraint(kind: str, a: str, b: str, value: Value = 0, opposed: bool = True, inside: bool = False,
                   lock_rotation: bool = False, name: str | None = None, document: str | None = None) -> dict:
    """Constrain two components.

    kind: mate (faces against each other, or axes in line), flush (faces level), insert (circular edges: bolt in
    hole), angle, tangent. a and b look like "Bolt:1|Edge:4", "Plate:1|XY Plane", or an assembly plane.
    value is the offset in mm, or the angle in degrees. opposed: insert axes face each other.
    """
    doc = inv.doc(document, ASSEMBLY)
    x, y, cs, k = resolve(doc, a), resolve(doc, b), doc.ComponentDefinition.Constraints, kind.lower()
    if k == "mate":
        r = cs.AddMateConstraint(x, y, length(value))
    elif k == "flush":
        r = cs.AddFlushConstraint(x, y, length(value))
    elif k == "insert":
        r = cs.AddInsertConstraint2(x, y, opposed, length(value), lock_rotation)
    elif k == "angle":
        r = cs.AddAngleConstraint(x, y, angle(value))
    elif k == "tangent":
        r = cs.AddTangentConstraint(x, y, inside, length(value))
    else:
        raise ValueError("kind must be mate, flush, insert, angle or tangent.")
    h = health(r)
    if h not in ("UpToDate", "NewlyAdded"):
        raise InventorError(f"The constraint conflicts with the others ({h}). Nothing was changed.")
    if name:
        rename(r, name)
    return {"constraint": r.Name, "state": h}


JOINTS = {"rigid": "kRigidJointType", "rotational": "kRotationalJointType", "slider": "kSlideJointType",
          "cylindrical": "kCylindricalJointType", "planar": "kPlanarJointType", "ball": "kBallJointType"}


@tool("change", "Add a joint")
def add_joint(kind: str, a: str, b: str, gap: Value = 0, flip: bool = False, name: str | None = None,
              document: str | None = None) -> dict:
    """Join two components at the centres of faces or round edges.

    kind: rigid, rotational, slider, cylindrical, planar, ball. flip turns the first component over.
    """
    doc = inv.doc(document, ASSEMBLY)
    c = doc.ComponentDefinition
    x, y = (c.CreateGeometryIntent(resolve(doc, r)) for r in (a, b))
    d = c.Joints.CreateAssemblyJointDefinition(pick(JOINTS, kind, "kind"), x, y)
    d.FlipOriginDirection = flip
    if gap not in (0, "0"):
        d.Gap = length(gap)
    j = c.Joints.Add(d)
    h = health(j)
    if h not in ("UpToDate", "NewlyAdded"):
        raise InventorError(f"The joint could not be solved ({h}). Nothing was changed.")
    if name:
        rename(j, name)
    return {"joint": j.Name, "state": h}


@tool("read", "List constraints and joints")
def list_constraints(document: str | None = None, component: str | None = None) -> list:
    """Constraints and joints with the components they tie together and whether they hold."""
    c = inv.doc(document, ASSEMBLY).ComponentDefinition
    out = []
    for group in (c.Constraints, c.Joints):
        for r in group:
            names = []
            for k in ("OccurrenceOne", "OccurrenceTwo"):
                try:
                    o = getattr(r, k)
                    names.append(o.Name if o is not None else "(assembly)")
                except (AttributeError, pywintypes.com_error):
                    names.append("(assembly)")
            if component and component.lower() not in (n.lower() for n in names):
                continue
            out.append({"name": r.Name, "type": r._oleobj_.GetTypeInfo().GetDocumentation(-1)[0].replace("Constraint", ""),
                        "between": names, "state": health(r), "suppressed": bool(r.Suppressed)})
    return out


@tool("change", "Pattern components")
def pattern_components(components: list[str], kind: str, axis: str, count: int, spacing: Value, axis2: str | None = None,
                       count2: int = 1, spacing2: Value = 0, reverse: bool = False, document: str | None = None) -> dict:
    """Repeat components. kind: circular (spacing is the angle between copies) or rectangular (spacing in mm)."""
    doc = inv.doc(document, ASSEMBLY)
    c = doc.ComponentDefinition
    col, ax = inv.collection([occurrence(c, n) for n in components]), resolve(doc, axis)
    if kind == "circular":
        p = c.OccurrencePatterns.AddCircularPattern(col, ax, not reverse, angle(spacing), count)
    elif kind == "rectangular":
        extra = [resolve(doc, axis2), True, length(spacing2), count2] if axis2 else []
        p = c.OccurrencePatterns.AddRectangularPattern(col, ax, not reverse, length(spacing), count, *extra)
    else:
        raise ValueError("kind must be circular or rectangular.")
    return {"pattern": p.Name, "components": c.Occurrences.Count}


@tool("read", "Check interference")
def check_interference(set1: list[str] | None = None, set2: list[str] | None = None, ignore_below_mm3: float = 0.0,
                       limit: int = 100, document: str | None = None) -> dict:
    """Find components that overlap: within set1, or between set1 and set2. Leave both out to check everything.

    Parts whose thread or press fit is modelled as plain cylinders overlap on purpose.
    """
    doc = inv.doc(document, ASSEMBLY)
    c = doc.ComponentDefinition

    def group(names: list[str] | None) -> Any:
        return inv.collection([occurrence(c, n) for n in names] if names else
                              [o for o in c.Occurrences if not o.Suppressed])

    s1, s2 = group(set1), group(set2) if set2 else None
    if s1.Count + (s2.Count if s2 else 0) < 2:
        raise InventorError("Checking interference needs at least two components.")
    res = c.AnalyzeInterference(s1, s2) if s2 else c.AnalyzeInterference(s1)
    rows = [{"a": r.OccurrenceOne.Name, "b": r.OccurrenceTwo.Name, "volume_mm3": round(r.Volume * 1000, 4), "at": pt(r.Centroid)}
            for r in res]
    rows = sorted((r for r in rows if r["volume_mm3"] >= ignore_below_mm3), key=lambda r: -r["volume_mm3"])
    return {"count": len(rows), "interferences": rows[:limit]}


@tool("read", "Smallest gaps")
def clearance_report(components: list[str] | None = None, below_mm: float = 5.0, document: str | None = None) -> list:
    """Pairs of components closer together than below_mm, smallest gap first. Zero means touching or overlapping."""
    doc = inv.doc(document, ASSEMBLY)
    c = doc.ComponentDefinition
    occs = [occurrence(c, n) for n in components] if components else [o for o in c.Occurrences if not o.Suppressed]
    boxes = [(o.RangeBox.MinPoint, o.RangeBox.MaxPoint) for o in occs]
    boxes = [((a.X, a.Y, a.Z), (b.X, b.Y, b.Z)) for a, b in boxes]
    out, lim = [], below_mm / 10.0
    for i in range(len(occs)):
        for j in range(i + 1, len(occs)):
            apart = [max(boxes[i][0][k] - boxes[j][1][k], boxes[j][0][k] - boxes[i][1][k], 0) for k in range(3)]
            if math.sqrt(sum(a * a for a in apart)) > lim:
                continue
            try:
                d = gap(occs[i], occs[j])
            except pywintypes.com_error:
                continue
            if d <= lim:
                out.append({"a": occs[i].Name, "b": occs[j].Name, "gap_mm": mm(d)})
    return sorted(out, key=lambda r: r["gap_mm"])


@tool("read", "Degrees of freedom")
def degrees_of_freedom(component: str, document: str | None = None) -> dict:
    """How a component can still move: free translations and rotations with their directions."""
    o = occurrence(inv.doc(document, ASSEMBLY).ComponentDefinition, component)
    nt, vt, nr, vr, _ = o.GetDegreesOfFreedom()
    return {"translations": nt, "translation_directions": [vec(v) for v in vt] if vt else [],
            "rotations": nr, "rotation_axes": [vec(v) for v in vr] if vr else []}


@tool("change", "Bill of materials")
def bill_of_materials(view: str = "parts_only", document: str | None = None) -> list:
    """The bill of materials with quantities. view: parts_only (flat) or structured (first level).

    Turns that BOM view on in the assembly if it was off.
    """
    doc = inv.doc(document, ASSEMBLY)
    bom = doc.ComponentDefinition.BOM
    if view == "parts_only":
        bom.PartsOnlyViewEnabled, want = True, inv.const("kPartsOnlyBOMViewType")
    elif view == "structured":
        bom.StructuredViewEnabled, want = True, inv.const("kStructuredBOMViewType")
    else:
        raise ValueError("view must be parts_only or structured.")
    v = next(x for x in bom.BOMViews if x.ViewType == want)
    out = []
    for r in v.BOMRows:
        d = r.ComponentDefinitions.Item(1).Document
        p = d.PropertySets.Item("Design Tracking Properties")
        row = {"item": r.ItemNumber, "quantity": r.ItemQuantity, "part_number": p.Item("Part Number").Value,
               "description": p.Item("Description").Value, "file": d.FullFileName}
        if d.DocumentType == 12290:
            row["material"] = d.ActiveMaterial.DisplayName
        out.append(row)
    return out


@tool("app", "Design views")
def design_view(action: str = "list", name: str | None = None, document: str | None = None) -> dict:
    """List, activate or save design views (which components are shown, and their colours). action: list, activate, add."""
    doc = inv.doc(document)
    reps = doc.ComponentDefinition.RepresentationsManager.DesignViewRepresentations
    if action == "add":
        reps.Add(name)
    elif action == "activate":
        item(reps, name or "", "design view").Activate()
    return {"views": [r.Name for r in reps]}
