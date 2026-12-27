"""Drawings: sheets, views, dimensions, notes and tables."""

from typing import Any

from inventor_mcp.app import tool
from inventor_mcp.com import DRAWING, InventorError, inv, mm, pick, pt, rename
from inventor_mcp.config import check_read
from inventor_mcp.refs import CURVES, item

ORIENT = {"front": "kFrontViewOrientation", "back": "kBackViewOrientation", "top": "kTopViewOrientation",
          "bottom": "kBottomViewOrientation", "left": "kLeftViewOrientation", "right": "kRightViewOrientation",
          "iso": "kIsoTopRightViewOrientation", "iso_top_left": "kIsoTopLeftViewOrientation",
          "iso_bottom_right": "kIsoBottomRightViewOrientation", "iso_bottom_left": "kIsoBottomLeftViewOrientation",
          "flat_pattern": "kDefaultViewOrientation"}
STYLES = {"hidden": "kHiddenLineDrawingViewStyle", "no_hidden": "kHiddenLineRemovedDrawingViewStyle",
          "shaded": "kShadedDrawingViewStyle", "from_base": "kFromBaseDrawingViewStyle"}
SIZES = {s.lower(): f"k{s}DrawingSheetSize" for s in ("A0", "A1", "A2", "A3", "A4", "A", "B", "C", "D", "E", "F")}


def page(document: str | None, sheet: str | int | None) -> tuple[Any, Any]:
    doc = inv.doc(document, DRAWING)
    return doc, doc.ActiveSheet if sheet is None else item(doc.Sheets, sheet, "sheet")


def view(sh: Any, name: str | int) -> Any:
    return item(sh.DrawingViews, name, "view")


def xy(p: list[float]) -> Any:
    return inv.tg.CreatePoint2d(p[0] / 10.0, p[1] / 10.0)


def view_info(v: Any) -> dict:
    return {"view": v.Name, "scale": round(v.Scale, 6), "center": pt(v.Center), "width": mm(v.Width), "height": mm(v.Height)}


def text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<Br/>")


@tool("read", "Drawing contents")
def drawing_info(document: str | None = None) -> dict:
    """Sheets of a drawing with size, views and annotation counts. Positions are mm from the lower left corner."""
    doc = inv.doc(document, DRAWING)
    return {"sheets": [{"name": s.Name, "active": s.Name == doc.ActiveSheet.Name, "width": mm(s.Width), "height": mm(s.Height),
                        "views": [view_info(v) for v in s.DrawingViews], "dimensions": s.DrawingDimensions.Count,
                        "parts_lists": s.PartsLists.Count, "notes": s.DrawingNotes.Count} for s in doc.Sheets]}


@tool("change", "Sheet")
def edit_sheet(size: str | None = None, orientation: str | None = None, name: str | None = None, new: bool = False,
               sheet: str | None = None, document: str | None = None) -> dict:
    """Resize or rename a sheet, or add one with new=true. size: A0 to A4, or A to F. orientation: landscape, portrait."""
    doc, sh = page(document, sheet)
    way = {"landscape": "kLandscapePageOrientation", "portrait": "kPortraitPageOrientation"}
    if new:
        sh = doc.Sheets.Add(pick(SIZES, size or "A3", "size"), pick(way, orientation or "landscape", "orientation"))
    else:
        if size:
            sh.Size = pick(SIZES, size, "size")
        if orientation:
            sh.Orientation = pick(way, orientation, "orientation")
    if name:
        rename(sh, name)
    return {"sheet": sh.Name, "width": mm(sh.Width), "height": mm(sh.Height)}


@tool("change", "Base view")
def add_base_view(model: str, position: list[float], orientation: str = "front", scale: float = 1.0, style: str = "no_hidden",
                  sheet: str | None = None, document: str | None = None) -> dict:
    """Place a view of a part or assembly file. orientation: front, top, right, iso ... or flat_pattern.

    style: no_hidden, hidden (show hidden lines), shaded. scale 0.5 means 1:2.
    """
    doc, sh = page(document, sheet)
    try:
        m = inv.doc(model)
    except InventorError:
        m = inv.app.Documents.Open(check_read(model), False)
    args = [m, xy(position), scale, pick(ORIENT, orientation, "orientation"), pick(STYLES, style, "style")]
    if orientation == "flat_pattern":
        opts = inv.to.CreateNameValueMap()
        opts.Add("SheetMetalFoldedModel", False)
        return view_info(sh.DrawingViews.AddBaseView(*args, "", None, opts))
    return view_info(sh.DrawingViews.AddBaseView(*args))


@tool("change", "Projected view")
def add_projected_view(parent: str, position: list[float], style: str = "from_base", scale: float | None = None,
                       sheet: str | None = None, document: str | None = None) -> dict:
    """Project a view from another. Its place decides what it shows: right, above, below, or diagonal for isometric."""
    doc, sh = page(document, sheet)
    args = [view(sh, parent), xy(position), pick(STYLES, style, "style")] + ([scale] if scale else [])
    return view_info(sh.DrawingViews.AddProjectedView(*args))


@tool("change", "Section view")
def add_section_view(parent: str, line: list[list[float]], position: list[float], label: str | None = None,
                     style: str = "no_hidden", scale: float | None = None, sheet: str | None = None,
                     document: str | None = None) -> dict:
    """Cut a section through a view. line is two or more points in sheet mm, running right across the view."""
    doc, sh = page(document, sheet)
    v = view(sh, parent)
    sk = v.Sketches.Add()
    sk.Edit()
    try:
        ps = [sk.SheetToSketchSpace(xy(p)) for p in line]
        last = sk.SketchLines.AddByTwoPoints(ps[0], ps[1])
        for p in ps[2:]:
            last = sk.SketchLines.AddByTwoPoints(last.EndSketchPoint, p)
    finally:
        sk.ExitEdit()
    s = sh.DrawingViews.AddSectionView(v, sk, xy(position), pick(STYLES, style, "style"), scale or v.Scale, True, label or "")
    return view_info(s)


@tool("change", "Detail view")
def add_detail_view(parent: str, center: list[float], radius: float, position: list[float], scale: float,
                    style: str = "from_base", sheet: str | None = None, document: str | None = None) -> dict:
    """Enlarge a round area of a view. center and radius are in sheet mm."""
    doc, sh = page(document, sheet)
    v = sh.DrawingViews.AddDetailView(view(sh, parent), xy(position), pick(STYLES, style, "style"), True, xy(center),
                                      radius / 10.0, None, scale)
    return view_info(v)


@tool("change", "Change a view")
def edit_view(name: str, position: list[float] | None = None, scale: float | None = None, new_name: str | None = None,
              show_label: bool | None = None, delete: bool = False, sheet: str | None = None, document: str | None = None) -> dict:
    """Move, rescale, rename, label or delete a drawing view."""
    doc, sh = page(document, sheet)
    v = view(sh, name)
    if delete:
        v.Delete()
        return {"deleted": name}
    if scale:
        v.Scale = scale
    if position:
        v.Center = xy(position)
    if new_name:
        rename(v, new_name)
    if show_label is not None:
        v.ShowLabel = show_label
    return view_info(v)


def curve_geometry(cv: Any) -> dict:
    out: dict[str, Any] = {"type": CURVES.get(cv.CurveType, "other")}
    for key, attr in (("center", "CenterPoint"), ("start", "StartPoint"), ("end", "EndPoint"), ("middle", "MidPoint")):
        p = getattr(cv, attr)
        if p is not None:
            out[key] = pt(p)
    return out


@tool("read", "Curves of a drawing view")
def view_curves(name: str, type: str | None = None, limit: int = 150, sheet: str | None = None, document: str | None = None) -> dict:
    """Numbered curves of a view, for add_drawing_dimension, with their positions on the sheet in mm."""
    doc, sh = page(document, sheet)
    rows, total = [], 0
    for i, cv in enumerate(view(sh, name).DrawingCurves, 1):
        info = curve_geometry(cv)
        if type and info["type"] != type:
            continue
        total += 1
        if len(rows) < limit:
            rows.append({"curve": i, **info})
    return {"total": total, "curves": rows}


@tool("change", "Dimension a drawing")
def add_drawing_dimension(view_name: str, kind: str, curves: list[int], text_position: list[float], sheet: str | None = None,
                          document: str | None = None) -> dict:
    """Add a dimension. kind: linear (one line, or two curves), horizontal, vertical, diameter, radius, angle (two lines).

    curves are numbers from view_curves. text_position is in sheet mm.
    """
    doc, sh = page(document, sheet)
    all_ = list(view(sh, view_name).DrawingCurves)
    intents = [sh.CreateGeometryIntent(all_[i - 1]) for i in curves]
    gd, at = sh.DrawingDimensions.GeneralDimensions, xy(text_position)
    if kind in ("linear", "horizontal", "vertical"):
        t = inv.const({"linear": "kAlignedDimensionType", "horizontal": "kHorizontalDimensionType",
                       "vertical": "kVerticalDimensionType"}[kind])
        d = gd.AddLinear(at, intents[0], intents[1] if len(intents) > 1 else None, t)
    elif kind == "diameter":
        d = gd.AddDiameter(at, intents[0])
    elif kind == "radius":
        d = gd.AddRadius(at, intents[0])
    elif kind == "angle":
        d = gd.AddAngular(at, intents[0], intents[1])
    else:
        raise ValueError("kind must be linear, horizontal, vertical, diameter, radius or angle.")
    return {"dimension": d.Text.Text}


@tool("change", "Bring in model dimensions")
def retrieve_dimensions(view_name: str, sheet: str | None = None, document: str | None = None) -> dict:
    """Show the model's own sketch and feature dimensions on a view."""
    doc, sh = page(document, sheet)
    got = sh.DrawingDimensions.GeneralDimensions.Retrieve(view(sh, view_name))
    return {"dimensions_added": got.Count if got is not None else 0}


@tool("change", "Centre marks and centre lines")
def add_center_marks(view_name: str, sheet: str | None = None, document: str | None = None) -> dict:
    """Add automatic centre marks and centre lines for holes, round parts and fillets to a view."""
    doc, sh = page(document, sheet)
    v = view(sh, view_name)
    st = v.GetAutomatedCenterlineSettings(None)
    st.ApplyToHoles = st.ApplyToCylinders = st.ApplyToRevolutions = True
    st.ProjectionNormalAxis = st.ProjectionParallelAxis = True
    v.SetAutomatedCenterlineSettings(st)
    return {"center_marks": sh.Centermarks.Count, "center_lines": sh.Centerlines.Count}


@tool("change", "Note")
def add_note(note: str, position: list[float], sheet: str | None = None, document: str | None = None) -> dict:
    """Put a text note on a sheet."""
    doc, sh = page(document, sheet)
    sh.DrawingNotes.GeneralNotes.AddFitted(xy(position), text(note))
    return {"note": note}


@tool("change", "Parts list")
def add_parts_list(view_name: str, position: list[float], sheet: str | None = None, document: str | None = None) -> dict:
    """Add a parts list for the model in a view. position is its top right corner."""
    doc, sh = page(document, sheet)
    pl = sh.PartsLists.Add(view(sh, view_name), xy(position))
    return {"rows": pl.PartsListRows.Count}


@tool("change", "Hole table")
def add_hole_table(view_name: str, position: list[float], origin: list[float] | None = None, sheet: str | None = None,
                   document: str | None = None) -> dict:
    """Add a table of the holes in a view. Without an origin mark, hole positions are taken from the view's lower left."""
    doc, sh = page(document, sheet)
    v = view(sh, view_name)
    if not v.HasOriginIndicator:
        corner = origin or [mm(v.Left), mm(v.Top - v.Height)]
        best = min(v.DrawingCurves, key=lambda cv: min(((p.X * 10 - corner[0]) ** 2 + (p.Y * 10 - corner[1]) ** 2)
                                                        for p in (cv.StartPoint, cv.EndPoint, cv.CenterPoint) if p is not None))
        ends = [("kStartPointIntent", best.StartPoint), ("kEndPointIntent", best.EndPoint), ("kCenterPointIntent", best.CenterPoint)]
        which = min((e for e in ends if e[1] is not None),
                    key=lambda e: (e[1].X * 10 - corner[0]) ** 2 + (e[1].Y * 10 - corner[1]) ** 2)[0]
        v.CreateOriginIndicator(sh.CreateGeometryIntent(best, inv.const(which)))
    t = sh.HoleTables.Add(v, xy(position))
    return {"holes": t.HoleTableRows.Count}
