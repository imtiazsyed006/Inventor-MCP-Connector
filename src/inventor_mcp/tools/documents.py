"""Open, create, save and inspect documents; properties, parameters and materials."""

import datetime as dt
import shutil
from pathlib import Path
from typing import Any

import pywintypes

from inventor_mcp.app import tool
from inventor_mcp.com import ASSEMBLY, DOC_TYPES, DRAWING, PART, InventorError, box, deg, health, inv, mm, pt
from inventor_mcp.config import check_read, check_write
from inventor_mcp.refs import item, occurrence, resolve

KINDS = {"part": "kPartDocumentObject", "assembly": "kAssemblyDocumentObject", "drawing": "kDrawingDocumentObject",
         "presentation": "kPresentationDocumentObject"}
SHEET_METAL = "{9C464203-9BAE-11D3-8BAD-0060B0CE6BB4}"


def summary(d: Any) -> dict:
    return {"name": d.DisplayName, "path": d.FullFileName or None, "type": DOC_TYPES.get(d.DocumentType, "other"),
            "unsaved_changes": bool(d.Dirty)}


def not_open(target: str) -> None:
    """Inventor cannot save over a file that is open, and only says that an argument is wrong."""
    if any(d.FullFileName.lower() == target.lower() for d in inv.app.Documents):
        raise InventorError(f"'{target}' is already open in Inventor. Close it first, or choose another name.")


@tool("read", "List open documents")
def list_documents(include_referenced: bool = False) -> list:
    """Documents open in Inventor. include_referenced also lists parts loaded only because an assembly uses them."""
    docs = inv.app.Documents
    return [summary(d) for d in (docs if include_referenced else docs.VisibleDocuments)]


@tool("app", "Open a document")
def open_document(path: str, visible: bool = True) -> dict:
    """Open an Inventor file, or a STEP, IGES, SAT or other CAD file that Inventor can translate."""
    return summary(inv.app.Documents.Open(check_read(path), visible))


@tool("app", "New document")
def new_document(type: str = "part", path: str | None = None, template: str | None = None,
                 units: str = "metric", visible: bool = True) -> dict:
    """Create a part, sheet_metal, assembly, drawing or presentation, and save it when a path is given.

    units: "metric" or "english" picks the standard template. template: full path of a template instead.
    """
    sheet = type.lower() == "sheet_metal"
    kind = KINDS.get("part" if sheet else type.lower())
    if kind is None:
        raise ValueError("type must be part, sheet_metal, assembly, drawing or presentation.")
    target = check_write(path) if path else None
    app = inv.app
    if target:
        not_open(target)
    if template:
        tpl = check_read(template)
    else:
        system = inv.const("kEnglishSystemOfMeasure" if units == "english" else "kMetricSystemOfMeasure")
        args = [inv.const(kind), system, inv.const("kDefault_DraftingStandard")] + ([SHEET_METAL] if sheet else [])
        tpl = app.FileManager.GetTemplateFile(*args)
    doc = app.Documents.Add(inv.const(kind), tpl, visible)
    if target:
        try:
            doc.SaveAs(target, False)
        except pywintypes.com_error:
            doc.Close(True)  # leave no unsaved document behind
            raise
    return summary(doc)


@tool("app", "Activate a document")
def activate_document(document: str) -> dict:
    """Bring an open document to the front, opening a window for it if it has none."""
    doc = inv.doc(document)
    if doc.Views.Count == 0:
        doc = inv.app.Documents.Open(doc.FullDocumentName, True)
    doc.Activate()
    return summary(doc)


@tool("app", "Save a document")
def save_document(document: str | None = None, include_references: bool = False) -> dict:
    """Save a document in place. include_references also saves changed files it uses."""
    doc = inv.doc(document)
    if not doc.FullFileName:
        raise InventorError("This document has never been saved. Use save_document_as.")
    check_write(doc.FullFileName, overwrite=True)
    if include_references:
        for r in doc.AllReferencedDocuments:
            if r.Dirty:
                check_write(r.FullFileName, overwrite=True)
        doc.Save2(True)
    else:
        doc.Save()
    return summary(doc)


@tool("app", "Save as")
def save_document_as(path: str, document: str | None = None, copy: bool = False, overwrite: bool = False) -> dict:
    """Save under a new name. copy=true writes the copy and leaves the open document on its old name."""
    doc = inv.doc(document)
    target = check_write(path, overwrite)
    not_open(target)
    doc.SaveAs(target, copy)
    return {"saved": target, **summary(doc)}


@tool("app", "Close a document")
def close_document(document: str | None = None, discard_changes: bool = False) -> dict:
    """Close a document. Refuses when there are unsaved changes, unless discard_changes is true."""
    doc = inv.doc(document)
    info = summary(doc)
    if doc.Dirty and not discard_changes:
        raise InventorError(f"'{doc.DisplayName}' has unsaved changes. Save it, or pass discard_changes=true.")
    doc.Close(True)
    return {"closed": info["path"] or info["name"]}


@tool("app", "Back up a document")
def backup_document(folder: str, document: str | None = None) -> dict:
    """Copy a saved document, and the files next to or under it that it uses, into a new dated folder.

    Copies the files as they are on disk; the open documents are not touched.
    """
    doc = inv.doc(document)
    if not doc.FullFileName:
        raise InventorError("Save the document first.")
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = Path(folder) / f"{Path(doc.FullFileName).stem}_{stamp}"
    check_write(str(dest / "x"))
    root, copied, outside = Path(doc.FullFileName).parent, 0, []
    for f in {doc.FullFileName, *(r.FullFileName for r in doc.AllReferencedDocuments)}:
        src = Path(f)
        try:
            rel = src.relative_to(root)
        except ValueError:
            outside.append(f)
            continue
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / rel)
        copied += 1
    return {"folder": str(dest), "files": copied, "not_copied_outside_folder": outside,
            "unsaved_changes_not_included": bool(doc.Dirty)}


@tool("read", "Document details")
def document_info(document: str | None = None) -> dict:
    """What a document contains: bodies, sketches, features or components, size, units and anything broken."""
    doc = inv.doc(document)
    u = doc.UnitsOfMeasure
    out = summary(doc)
    out["display_units"] = {"length": u.GetStringFromType(u.LengthUnits), "angle": u.GetStringFromType(u.AngleUnits),
                            "mass": u.GetStringFromType(u.MassUnits)}
    if doc.DocumentType in (PART, ASSEMBLY):
        c = doc.ComponentDefinition
        out["size_mm"] = box(c.PreciseRangeBox if doc.DocumentType == PART else c.RangeBox)
        out["parameters"] = c.Parameters.Count
        out["work_planes"] = [w.Name for w in list(c.WorkPlanes)[3:]]
        out["sketches"] = [s.Name for s in c.Sketches]
    if doc.DocumentType == PART:
        out.update(bodies=[b.Name for b in c.SurfaceBodies], features=c.Features.Count, material=doc.ActiveMaterial.DisplayName,
                   sheet_metal=doc.SubType.upper() == SHEET_METAL)
        out["problems"] = problems(c)
    elif doc.DocumentType == ASSEMBLY:
        out.update(components=c.Occurrences.Count, constraints=c.Constraints.Count, joints=c.Joints.Count)
        out["problems"] = problems(c)
    elif doc.DocumentType == DRAWING:
        out["sheets"] = [{"name": s.Name, "views": s.DrawingViews.Count} for s in doc.Sheets]
    return out


def problems(c: Any) -> list:
    bad = []
    groups = [c.Features, c.WorkPlanes, c.WorkAxes]
    for name in ("Constraints", "Joints"):
        try:
            groups.append(getattr(c, name))
        except (AttributeError, pywintypes.com_error):
            pass
    for g in groups:
        for it in g:
            h = health(it)
            if h not in ("UpToDate", "Suppressed", "Unknown", "NewlyAdded", "BeyondStopNode"):
                bad.append({"name": it.Name, "state": h})
    return bad


@tool("app", "Update a document")
def update_document(document: str | None = None, rebuild_all: bool = False) -> dict:
    """Recompute what is out of date, or everything with rebuild_all, and report anything broken."""
    doc = inv.doc(document)
    ok = doc.Rebuild2(True) if rebuild_all else doc.Update2(True)
    out = {"ok": bool(ok)}
    if doc.DocumentType in (PART, ASSEMBLY):
        out["problems"] = problems(doc.ComponentDefinition)
    return out


@tool("read", "List referenced files")
def list_references(document: str | None = None) -> dict:
    """Files a document uses, and any that Inventor could not find."""
    doc = inv.doc(document)
    refs = [{"path": f.FullFileName, "missing": bool(f.ReferenceMissing)} for f in doc.File.ReferencedFileDescriptors]
    return {"direct": refs, "all": sorted(r.FullFileName for r in doc.AllReferencedDocuments)}


@tool("change", "Repoint a referenced file")
def replace_reference(old_path: str, new_path: str, document: str | None = None) -> dict:
    """Make a document use another file in place of one it references. The new file must descend from the old one."""
    doc = inv.doc(document)
    new = check_read(new_path)
    for f in doc.File.ReferencedFileDescriptors:
        if f.FullFileName.lower() == str(Path(old_path)).lower():
            f.ReplaceReference(new)
            return {"replaced": old_path, "with": new}
    raise InventorError(f"'{doc.DisplayName}' does not reference '{old_path}'. Use list_references.")


# --------------------------------------------------------------------------- iProperties

SETS = {"summary": "Inventor Summary Information", "document": "Inventor Document Summary Information",
        "design": "Design Tracking Properties", "custom": "Inventor User Defined Properties"}


@tool("read", "Read iProperties")
def get_iproperties(document: str | None = None, include_empty: bool = False) -> dict:
    """iProperties of a document, grouped as summary, document, design and custom."""
    doc = inv.doc(document)
    out: dict[str, dict] = {}
    for key, name in SETS.items():
        vals = {}
        for p in doc.PropertySets.Item(name):
            try:
                v = p.Value
            except pywintypes.com_error:
                continue
            if type(v).__name__ == "CDispatch" or p.Name == "Thumbnail" or (not include_empty and v in ("", None)):
                continue
            vals[p.Name] = v
        out[key] = vals
    return out


@tool("change", "Set iProperties")
def set_iproperties(values: dict[str, Any], document: str | None = None) -> dict:
    """Set iProperties by name, for example {"Part Number": "EC-02", "Description": "End cap"}.

    A name that is not a standard property is created as a custom property.
    """
    doc = inv.doc(document)
    known = {p.Name.lower(): p for s in SETS.values() for p in doc.PropertySets.Item(s)}
    done, created = [], []
    for name, value in values.items():
        p = known.get(name.lower())
        if p is not None:
            p.Value = value
            done.append(p.Name)
        else:
            doc.PropertySets.Item(SETS["custom"]).Add(value, name)
            created.append(name)
    return {"set": done, "created": created}


# --------------------------------------------------------------------------- parameters


def param_info(p: Any) -> dict:
    out = {"name": p.Name, "expression": p.Expression, "units": p.Units}
    v = p.Value
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if p.Units in ("mm", "cm", "m", "in", "ft", "micron"):
            out["value_mm"] = mm(v)
        elif p.Units in ("deg", "rad"):
            out["value_deg"] = deg(v)
        else:
            out["value"] = v
    else:
        out["value"] = v
    if p.Comment:
        out["comment"] = p.Comment
    return out


@tool("read", "List parameters")
def list_parameters(document: str | None = None, kind: str = "all", contains: str | None = None) -> list:
    """Parameters of a part or assembly. kind: all, user or model. contains filters by name."""
    ps = inv.doc(document, (PART, ASSEMBLY)).ComponentDefinition.Parameters
    group = {"user": ps.UserParameters, "model": ps.ModelParameters}.get(kind, ps)
    return [param_info(p) for p in group if not contains or contains.lower() in p.Name.lower()]


@tool("change", "Set parameters")
def set_parameters(values: dict[str, float | int | str], document: str | None = None) -> dict:
    """Change parameters, then update the model. A plain number is in the parameter's own units.

    Text is an expression: {"width": "2 * height", "d3": 12.5}. Reports features that broke as a result.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    ps = doc.ComponentDefinition.Parameters
    changed = []
    for name, value in values.items():
        p = item(ps, name, "parameter")
        if isinstance(value, str) or isinstance(p.Value, (str, bool)):
            p.Expression = value if isinstance(value, str) else str(value)
        else:
            p.Expression = f"{value} {p.Units}"
        changed.append(p)
    doc.Update()
    return {"parameters": [param_info(p) for p in changed], "problems": problems(doc.ComponentDefinition)}


@tool("change", "Add a user parameter")
def add_parameter(name: str, expression: str, units: str = "mm", comment: str | None = None,
                  document: str | None = None) -> dict:
    """Add a user parameter, for example name="width", expression="40 mm". units: mm, in, deg, ul (no unit), text."""
    ups = inv.doc(document, (PART, ASSEMBLY)).ComponentDefinition.Parameters.UserParameters
    p = ups.AddByValue(name, expression, "Text") if units.lower() == "text" else ups.AddByExpression(name, expression, units)
    if comment:
        p.Comment = comment
    return param_info(p)


# --------------------------------------------------------------------------- mass, material, appearance


@tool("read", "Mass properties")
def mass_properties(document: str | None = None, component: str | None = None) -> dict:
    """Mass, volume, area, centre of mass and inertia of a document, or of one component of an assembly."""
    doc = inv.doc(document, (PART, ASSEMBLY))
    owner = occurrence(doc.ComponentDefinition, component) if component else doc.ComponentDefinition
    m = owner.MassProperties
    ixx, iyy, izz, ixy, iyz, ixz = m.XYZMomentsOfInertia()
    out = {"mass_g": round(m.Mass * 1000, 4), "volume_mm3": round(m.Volume * 1000, 3), "area_mm2": round(m.Area * 100, 3),
           "center_of_mass": pt(m.CenterOfMass),
           "inertia_kg_mm2": {k: round(v * 100, 5) for k, v in
                              zip(("xx", "yy", "zz", "xy", "yz", "xz"), (ixx, iyy, izz, ixy, iyz, ixz))}}
    if doc.DocumentType == PART and not component:
        out["material"] = doc.ActiveMaterial.DisplayName
    return out


@tool("read", "Search materials and appearances")
def search_assets(text: str, kind: str = "material", limit: int = 40) -> list:
    """Find materials or appearances in Inventor's libraries. kind: material or appearance."""
    prop = {"material": "MaterialAssets", "appearance": "AppearanceAssets"}[kind]
    out = []
    for lib in inv.app.AssetLibraries:
        for a in getattr(lib, prop):
            if text.lower() in a.DisplayName.lower():
                out.append({"name": a.DisplayName, "library": lib.DisplayName})
                if len(out) >= limit:
                    return out
    return out


def find_asset(doc: Any, name: str, kind: str) -> Any:
    prop = {"material": "MaterialAssets", "appearance": "AppearanceAssets"}[kind]
    for a in getattr(doc, prop):
        if a.DisplayName.lower() == name.lower():
            return a
    for lib in inv.app.AssetLibraries:
        for a in getattr(lib, prop):
            if a.DisplayName.lower() == name.lower():
                return a.CopyTo(doc)
    raise InventorError(f"No {kind} called '{name}'. Use search_assets.")


@tool("change", "Set the material")
def set_material(material: str, document: str | None = None) -> dict:
    """Give a part a material from Inventor's libraries by exact name, such as "Aluminum 6061"."""
    doc = inv.doc(document, PART)
    doc.ActiveMaterial = find_asset(doc, material, "material")
    return {"material": doc.ActiveMaterial.DisplayName,
            "mass_g": round(doc.ComponentDefinition.MassProperties.Mass * 1000, 4)}


@tool("change", "Set colour or appearance")
def set_appearance(target: str = "document", color: list[int] | None = None, appearance: str | None = None,
                   glossiness: float = 0.5, metallic: bool = False, opacity: float = 1.0, name: str | None = None,
                   document: str | None = None) -> dict:
    """Colour a part, body, face, feature or component.

    target: "document" for the whole part, or a reference such as "Body:1", "Face:4" or "Bracket:1".
    Give color as [red, green, blue] 0-255, or appearance as the exact name of a library appearance.
    glossiness and opacity run from 0 to 1.
    """
    doc = inv.doc(document, (PART, ASSEMBLY))
    if (color is None) == (appearance is None):
        raise ValueError("Give either color or appearance.")
    if appearance:
        asset = find_asset(doc, appearance, "appearance")
    else:
        r, g, b = (int(c) for c in color)
        label = name or f"RGB {r},{g},{b} gloss {glossiness:g}{' metal' if metallic else ''}" \
                        f"{'' if opacity >= 1 else f' opacity {opacity:g}'}"
        asset = next((a for a in doc.AppearanceAssets if a.DisplayName == label), None)
        if asset is None:
            import re

            internal = re.sub(r"\W+", "_", f"mcp_{label}")
            asset = doc.Assets.Add(inv.const("kAssetTypeAppearance"), "Generic", internal, label)
        asset.Item("generic_diffuse").Value = inv.to.CreateColor(r, g, b)
        asset.Item("generic_glossiness").Value = float(glossiness)
        asset.Item("generic_is_metal").Value = bool(metallic)
        asset.Item("generic_transparency").Value = 1.0 - float(opacity)
        asset.Item("generic_reflectivity_at_0deg").Value = 0.35 if metallic else 0.04
        asset.Item("generic_reflectivity_at_90deg").Value = 0.7 if metallic else 0.3
    if target.lower() == "document":
        if doc.DocumentType != PART:
            raise InventorError("In an assembly, give a component as the target.")
        doc.ActiveAppearance = asset
    else:
        resolve(doc, target).Appearance = asset
    return {"target": target, "appearance": asset.DisplayName}


@tool("change", "Import CAD into a part")
def import_cad(path: str, document: str | None = None) -> dict:
    """Import a STEP, IGES, SAT, Parasolid or similar file into the part as solid bodies, with its colours."""
    doc = inv.doc(document, PART)
    c = doc.ComponentDefinition
    before = c.SurfaceBodies.Count
    ic = c.ReferenceComponents.ImportedComponents
    d = ic.CreateDefinition(check_read(path))
    try:
        d.ReferenceModel = False
    except (AttributeError, pywintypes.com_error):
        pass
    ic.Add(d)
    return {"bodies_added": c.SurfaceBodies.Count - before, "size_mm": box(c.PreciseRangeBox)}
