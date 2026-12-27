"""Pictures and file export."""

import time
import uuid
from pathlib import Path
from typing import Any

import pywintypes
from mcp.server.fastmcp import Image

from inventor_mcp.app import tool
from inventor_mcp.com import DRAWING, PART, InventorError, inv, pick, point, unit
from inventor_mcp.config import SCRATCH, check_write
from inventor_mcp.refs import resolve

DIRS = {  # direction from the model to the eye, and up
    "front": ([0, 0, 1], [0, 1, 0]), "back": ([0, 0, -1], [0, 1, 0]), "right": ([1, 0, 0], [0, 1, 0]),
    "left": ([-1, 0, 0], [0, 1, 0]), "top": ([0, 1, 0], [0, 0, -1]), "bottom": ([0, -1, 0], [0, 0, 1]),
    "iso": ([1, 1, 1], [0, 1, 0]), "iso_left": ([-1, 1, 1], [0, 1, 0]), "iso_back": ([-1, 1, -1], [0, 1, 0]),
    "iso_below": ([1, -1, 1], [0, 1, 0]), "iso_z_up": ([1, -1, 1], [0, 0, 1]),
}
MODES = {"shaded": "kShadedRendering", "edges": "kShadedWithEdgesRendering", "hidden_edges": "kShadedWithHiddenEdgesRendering",
         "wireframe": "kWireframeRendering", "realistic": "kRealisticRendering", "monochrome": "kMonochromeRendering",
         "illustration": "kIllustrationRendering", "technical": "kTechnicalIllustrationRendering"}


def show(doc: Any) -> Any:
    if doc.Views.Count == 0:
        doc = inv.app.Documents.Open(doc.FullDocumentName, True)
    if inv.app.ActiveDocument.FullDocumentName != doc.FullDocumentName:
        doc.Activate()
    return doc.Views.Item(1) if doc.FullDocumentName != inv.app.ActiveDocument.FullDocumentName else inv.app.ActiveView


def aim(v: Any, doc: Any, direction: str | list[float] | None, zoom_to: str | None, zoom: float, up: list[float] | None,
        target: list[float] | None, width_mm: float | None) -> None:
    cam = v.Camera
    if direction is not None:
        if isinstance(direction, str):
            if direction.lower() not in DIRS:
                raise ValueError(f"direction must be one of {', '.join(DIRS)}, or [x, y, z] pointing from model to eye.")
            d, u = DIRS[direction.lower()]
        else:
            d, u = direction, [0, 1, 0] if abs(direction[0]) + abs(direction[2]) > 1e-9 else [0, 0, -1]
        rb = doc.ComponentDefinition.RangeBox
        mid = [(getattr(rb.MinPoint, k) + getattr(rb.MaxPoint, k)) * 5 for k in "XYZ"]
        n = unit(d)
        cam.Target = point(mid)
        cam.Eye = point([mid[0] + n.X * 1000, mid[1] + n.Y * 1000, mid[2] + n.Z * 1000])
        cam.UpVector = unit(up or u)
        cam.Fit()
    if target or zoom_to or width_mm:
        n = [getattr(cam.Eye, k) - getattr(cam.Target, k) for k in "XYZ"]
        w, h = cam.GetExtents()
        if zoom_to:
            obj = resolve(doc, zoom_to)
            rb = obj.Evaluator.RangeBox if hasattr(obj, "Evaluator") and hasattr(obj, "SurfaceType") else obj.RangeBox
            target = [(getattr(rb.MinPoint, k) + getattr(rb.MaxPoint, k)) * 5 for k in "XYZ"]
            diag = sum((getattr(rb.MaxPoint, k) - getattr(rb.MinPoint, k)) ** 2 for k in "XYZ") ** 0.5
            width_mm = width_mm or max(diag * 10 * 1.3, 1)
        if target:
            cam.Target = point(target)
            cam.Eye = point([t + a * 10 for t, a in zip(target, n)])
        if width_mm:
            cam.SetExtents(width_mm / 10.0, width_mm / 10.0 * h / w)
    if zoom != 1:
        w, h = cam.GetExtents()
        cam.SetExtents(w / zoom, h / zoom)
    cam.ApplyWithoutTransition()
    v.Update()


@tool("app", "Screenshot")
def screenshot(direction: str | list[float] | None = None, zoom_to: str | None = None, zoom: float = 1.0, width: int = 1200,
               height: int = 900, style: str | None = None, up: list[float] | None = None, target: list[float] | None = None,
               view_width_mm: float | None = None, transparent: bool = False, save_as: str | None = None,
               overwrite: bool = False, document: str | None = None) -> Image:
    """Take a picture of a document and return it. Also moves the camera in Inventor's window.

    direction: front, back, left, right, top, bottom, iso, iso_left, iso_back, iso_below, iso_z_up, or [x, y, z] from the
    model towards the eye; leave it out to keep the current view. zoom_to frames a face, body or component.
    target and view_width_mm frame a spot instead. style: shaded, edges, hidden_edges, wireframe, realistic,
    monochrome, illustration, technical. save_as also keeps the PNG in a file.
    """
    doc = inv.doc(document)
    v = show(doc)
    if doc.DocumentType == DRAWING:
        v.Fit()
    else:
        if style:
            v.DisplayMode = pick(MODES, style, "style")
        aim(v, doc, direction, zoom_to, zoom, up, target, view_width_mm)
    width, height = min(max(width, 64), 4096), min(max(height, 64), 4096)
    out = check_write(save_as, overwrite) if save_as else check_write(str(SCRATCH / f"{uuid.uuid4().hex}.png"))
    if save_as and Path(out).suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp"):
        raise ValueError("save_as must end in .png, .jpg or .bmp.")
    if transparent:
        o = inv.to.CreateNameValueMap()
        o.Add("TransparentBackground", True)
        v.SaveAsBitmapWithOptions(out, width, height, o)
    else:
        v.SaveAsBitmap(out, width, height)
    for _ in range(50):
        if Path(out).exists() and Path(out).stat().st_size:
            break
        time.sleep(0.1)
    data = Path(out).read_bytes()
    if not save_as:
        Path(out).unlink(missing_ok=True)
    fmt = {".jpg": "jpeg", ".jpeg": "jpeg"}.get(Path(out).suffix.lower(), "png")
    if len(data) > 900_000 or Path(out).suffix.lower() == ".bmp":
        data, fmt = shrink(data), "jpeg"
    return Image(data=data, format=fmt)


def shrink(data: bytes) -> bytes:
    """Keep the returned picture small enough for the client; a saved file is not touched."""
    import io

    from PIL import Image as Pil

    im = Pil.open(io.BytesIO(data))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        back = Pil.new("RGBA", im.size, "white")
        im = Pil.alpha_composite(back, im)
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


ADDINS = {
    ".stp": "{90AF7F40-0C01-11D5-8E83-0010B541CD80}", ".step": "{90AF7F40-0C01-11D5-8E83-0010B541CD80}",
    ".igs": "{90AF7F44-0C01-11D5-8E83-0010B541CD80}", ".iges": "{90AF7F44-0C01-11D5-8E83-0010B541CD80}",
    ".sat": "{89162634-02B6-11D5-8E80-0010B541CD80}", ".pdf": "{0AC6FD96-2F4D-42CE-8BE0-8AEA580399E4}",
    ".stl": "{533E9A98-FC3B-11D4-8E7E-0010B541CD80}",
}
RESOLUTION = {"high": 0, "medium": 1, "low": 2}


def translator(ext: str) -> Any:
    addins = inv.app.ApplicationAddIns
    if ext in ADDINS:
        return addins.ItemById(ADDINS[ext])
    want = {".obj": "OBJ Export", ".gltf": "glTF", ".glb": "glTF", ".usdz": "USDz", ".ifc": "IFC",
            ".x_t": "Parasolid Text", ".x_b": "Parasolid Binary", ".jt": "JT",
            ".dwf": "DWF", ".dwfx": "DWFx", ".dwg": "DWG", ".dxf": "DXF", ".smt": "SMT"}.get(ext)
    for a in addins:
        if want and a.DisplayName.lower().startswith("translator") and want.lower() in a.DisplayName.lower():
            return a
    raise InventorError(f"Inventor has no exporter for '{ext}'. Common ones: .step .iges .sat .stl .obj .gltf .x_t .pdf .dwg .dxf")


@tool("app", "Export a file")
def export_file(path: str, resolution: str = "high", options: dict[str, Any] | None = None, overwrite: bool = False,
                document: str | None = None) -> dict:
    """Export to the format of the file extension.

    Parts and assemblies: .step .iges .sat .stl .obj .gltf .usdz .x_t .jt .pdf. Drawings: .pdf .dwg .dxf.
    A sheet metal part to .dxf or .dwg writes its flat pattern. resolution (high, medium, low) is for .stl and .obj.
    options are passed to Inventor's translator by name.
    """
    doc = inv.doc(document)
    out = check_write(path, overwrite)
    ext = Path(out).suffix.lower()
    if doc.DocumentType == PART and ext in (".dxf", ".dwg"):
        c = doc.ComponentDefinition
        if not getattr(c, "HasFlatPattern", False):
            raise InventorError("Only a sheet metal part with a flat pattern exports to DXF. For another part, "
                                "export a drawing of it. Make a flat pattern with flat_pattern.")
        c.FlatPattern.DataIO.WriteDataToFile(
            "FLAT PATTERN %s?AcadVersion=2010&OuterProfileLayer=IV_OUTER_PROFILE" % ext[1:].upper(), out)
    else:
        a = translator(ext)
        if not a.Activated:
            a.Activate()
        ctx, opts, medium = inv.to.CreateTranslationContext(), inv.to.CreateNameValueMap(), inv.to.CreateDataMedium()
        ctx.Type = inv.const("kFileBrowseIOMechanism")
        medium.FileName = out
        a.HasSaveCopyAsOptions(doc, ctx, opts)
        wanted: dict[str, Any] = {}
        if ext in (".stl", ".obj"):
            wanted["Resolution"] = pick_value(RESOLUTION, resolution)
        if ext in (".stp", ".step"):
            wanted["ApplicationProtocolType"] = 3  # AP214, which carries colours
        if ext == ".pdf" and doc.DocumentType == DRAWING:
            wanted.update(All_Color_AS_Black=0, Sheet_Range=inv.const("kPrintAllSheets"))
        if ext in (".dwg", ".dxf"):
            wanted["Export_Acad_IniFile"] = acad_settings(ext)
        names = {opts.Name(i) for i in range(1, opts.Count + 1)}
        for k, val in {**wanted, **(options or {})}.items():
            if k in names or k in (options or {}):
                put(opts, k, val)
        a.SaveCopyAs(doc, ctx, opts, medium)
    p = Path(out)
    if not p.exists():
        near = [q.name for q in p.parent.glob(p.stem + "*") if time.time() - q.stat().st_mtime < 60]
        if not near:
            raise InventorError("Inventor reported success but wrote no file.")
        return {"files": near, "folder": str(p.parent)}
    return {"file": out, "bytes": p.stat().st_size}


ACAD_SETTINGS = """[EXPORT SELECT OPTIONS]
AUTOCAD VERSION=AutoCAD 2018
CREATE AUTOCAD MECHANICAL=No
USE TRANSMITTAL=No
USE CUSTOMIZE=No
CREATE LAYER GROUP=No
PARTS ONLY=No
[EXPORT PROPERTIES]
SELECTED PROPERTIES=
[EXPORT DESTINATION]
SPACE=Model
SCALING=Geometry
MAPPING=MapsBest
MODEL GEOMETRY ONLY=No
EXPLODE DIMENSIONS=No
SYMBOLS ARE BLOCKED=Yes
AUTOCAD TEMPLATE=
DESTINATION DXF={dxf}
"""


def acad_settings(ext: str) -> str:
    """Write the settings file for DWG and DXF. Inventor names a default one that exists only after an export by hand."""
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / f"export{ext[1:]}.ini"
    path.write_text(ACAD_SETTINGS.format(dxf="Yes" if ext == ".dxf" else "No"))
    return str(path)


def pick_value(options: dict[str, int], value: str) -> int:
    if value.lower() not in options:
        raise ValueError(f"Choose one of: {', '.join(options)}.")
    return options[value.lower()]


def put(m: Any, key: str, value: Any) -> None:
    """NameValueMap.Value(key) = value"""
    import pythoncom

    try:
        m._oleobj_.Invoke(m._oleobj_.GetIDsOfNames("Value"), 0, pythoncom.DISPATCH_PROPERTYPUT, 0, key, value)
    except pywintypes.com_error:
        m.Add(key, value)
