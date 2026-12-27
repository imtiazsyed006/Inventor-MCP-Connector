"""End-to-end check against a running Inventor.

    uv run python tests/live_check.py

Starts the server the way an MCP client does, calls every tool on scratch files in a temporary folder, checks the
numbers that can be worked out by hand, and closes what it opened. Exits non-zero when anything fails.
"""

import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.gettempdir()) / f"inventor-mcp-check-{int(time.time())}"


class Check:
    def __init__(self, session):
        self.s, self.used, self.ok, self.bad = session, set(), 0, []

    async def call(self, tool, _fails=None, **kw):
        """Call a tool. With _fails, it must fail with that text."""
        self.used.add(tool)
        t = time.time()
        r = await self.s.call_tool(tool, kw)
        texts = [c.text for c in r.content if c.type == "text"]
        out = "\n".join(texts)
        if not r.isError and out.startswith('{"job_id"') and '"state": "running"' in out:
            job = json.loads(out)["job_id"]
            while True:
                r = await self.s.call_tool("get_job", {"job_id": job, "wait_seconds": 30})
                body = json.loads(r.content[0].text)
                if body["state"] not in ("running", "queued"):
                    out = json.dumps(body.get("result", body.get("error")))
                    break
        took = f"{time.time() - t:5.1f}s"
        if _fails is not None:
            good = r.isError and _fails.lower() in out.lower()
            self.note(good, f"{tool} refuses: {_fails}", out if not good else "", took)
            return None
        if r.isError:
            self.note(False, tool, out, took)
            raise RuntimeError(f"{tool}: {out}")
        self.note(True, tool, "", took)
        if any(c.type == "image" for c in r.content):
            return next(c for c in r.content if c.type == "image")
        return json.loads(out)

    def note(self, good, what, detail="", took=""):
        if good:
            self.ok += 1
        else:
            self.bad.append(f"{what}: {detail}")
        print(f"{'ok  ' if good else 'FAIL'} {took:>6} {what} {detail[:400]}", flush=True)

    def near(self, got, want, what, tol=1e-3):
        self.note(abs(got - want) <= tol * max(1, abs(want)), f"value: {what}", "" if abs(got - want) <= tol * max(1, abs(want))
                  else f"got {got}, expected {want}")

    def true(self, cond, what, detail=""):
        self.note(bool(cond), f"check: {what}", "" if cond else str(detail))


async def group(c, fn):
    print(f"\n== {fn.__name__}", flush=True)
    try:
        await fn(c)
    except Exception as exc:  # noqa: BLE001 - keep going with the next group
        if not isinstance(exc, RuntimeError):
            c.bad.append(f"{fn.__name__} crashed: {exc!r}")
            traceback.print_exc()


async def application(c):
    st = await c.call("status")
    c.true(st["inventor"], "version reported")
    await c.call("launch_inventor")
    await c.call("list_documents", include_referenced=True)
    await c.call("list_dialogs")
    await c.call("search_commands", text="AppIsometric")
    await c.call("run_command", name="AppIsometricViewCmd")
    await c.call("run_command", _fails="No command", name="NoSuchCommand")
    await c.call("answer_dialog", _fails="not open", dialog_id=1)
    await c.call("list_jobs")
    await c.call("get_job", _fails="No job", job_id="job-9999")
    await c.call("cancel_job", _fails="No job", job_id="job-9999")


async def part(c):
    f = str(WORK / "plate.ipt")
    await c.call("new_document", type="part", path=f)
    await c.call("new_document", _fails="outside the folders", type="part", path="C:\\Windows\\nope.ipt")
    await c.call("new_document", _fails="already exists", type="part", path=f)
    await c.call("add_parameter", name="width", expression="80 mm", comment="overall")
    await c.call("create_sketch", plane="XY Plane", name="Base")
    r = await c.call("draw", sketch_name="Base", entities=[{"type": "rectangle", "corners": [[0, 0], [80, 50]]}])
    lines = r["drawn"][0]["refs"]
    c.true(len(lines) == 4, "rectangle has 4 lines", r)
    await c.call("add_dimension", sketch_name="Base", kind="length", refs=[lines[0]], value="width", name="base_len")
    await c.call("add_sketch_constraint", sketch_name="Base", kind="fix", refs=["Base/Point:1"])
    info = await c.call("sketch_info", sketch_name="Base")
    c.true(any(d["parameter"] == "base_len" for d in info["dimensions"]), "dimension is in the sketch", info["dimensions"])
    r = await c.call("extrude", sketch_name="Base", distance=10, name="Plate")
    c.near(r["volume_mm3"], 40000, "plate volume")
    await c.call("extrude", _fails="no sketch called", sketch_name="Nope", distance=1)
    top = (await c.call("find_faces", type="plane", normal=[0, 0, 1]))["items"][0]
    c.near(top["area_mm2"], 4000, "top face area")
    s = await c.call("create_sketch", plane=top["ref"], name="Holes")
    c.near(s["origin"][2], 10, "sketch is on top of the plate")
    await c.call("draw", sketch_name="Holes", entities=[{"type": "point", "at": [10, 10, 10]}, {"type": "point", "at": [70, 10, 10]}])
    r = await c.call("hole", sketch_name="Holes", diameter=6, name="Mounts")
    c.near(r["volume_mm3"], 40000 - 2 * math.pi * 9 * 10, "volume after two holes")
    await c.call("create_sketch", plane="XY Plane", offset=10, name="Tapped")
    await c.call("draw", sketch_name="Tapped", entities=[{"type": "point", "at": [40, 25, 10]}])
    r = await c.call("hole", sketch_name="Tapped", thread="M6x1", name="Tap")
    r = await c.call("circular_pattern", features=["Tap"], axis="Z Axis", count=2, total_angle=10, name="TapPattern")
    await c.call("undo", steps=1)
    feats = [x["name"] for x in await c.call("list_features")]
    c.true("TapPattern" not in feats and "Tap" in feats, "undo took back only the pattern", feats)
    await c.call("redo")
    feats = [x["name"] for x in await c.call("list_features")]
    c.true("TapPattern" in feats, "redo brought it back", feats)
    await c.call("delete", refs=["TapPattern"])
    rim = (await c.call("find_edges", type="line", at_z=10))["items"]
    await c.call("chamfer", edges=[rim[0]["ref"]], distance=1, name="Bevel")
    fc = (await c.call("find_faces", type="plane", normal=[0, 0, 1]))["items"][0]["ref"]
    e2 = (await c.call("find_edges", type="line", face=fc, limit=10))["items"][-1]["ref"]
    await c.call("chamfer", edges=[e2], distance=1, angle_deg=30, face=fc, name="Bevel2")
    vert = (await c.call("find_edges", type="line", direction=[0, 0, 1]))["items"]
    c.true(len(vert) == 4, "four upright edges", len(vert))
    await c.call("fillet", edges=[e["ref"] for e in vert], radius=3, name="Corners")
    r = await c.call("set_parameters", values={"width": 100})
    c.near((await c.call("document_info"))["size_mm"]["size"][0], 100, "plate follows its parameter")
    c.true(not r["problems"], "nothing broke", r)
    await c.call("list_parameters", kind="user")
    await c.call("edit_feature", feature="Bevel2", suppressed=True)
    await c.call("edit_feature", feature="Bevel2", suppressed=False, new_name="Bevel30")
    before = (await c.call("mass_properties"))["volume_mm3"]
    await c.call("shell", _fails="", thickness=500)
    c.near((await c.call("mass_properties"))["volume_mm3"], before, "failed shell left no trace")
    c.true("Shell" not in str([x["name"] for x in await c.call("list_features")]), "failed feature was rolled back")
    m = (await c.call("search_assets", text="Aluminum 6061", kind="material"))[0]["name"]
    await c.call("set_material", material=m)
    mp = await c.call("mass_properties")
    c.near(mp["mass_g"], mp["volume_mm3"] * 2.7e-3, "mass matches aluminium", 0.01)
    await c.call("set_appearance", target="document", color=[8, 98, 48], glossiness=0.8)
    await c.call("set_appearance", target=fc, color=[200, 30, 30], metallic=True)
    a = (await c.call("search_assets", text="Smooth - Red", kind="appearance", limit=3))
    if a:
        await c.call("set_appearance", target="Body:1", appearance=a[0]["name"])
    await c.call("set_iproperties", values={"Part Number": "TEST-1", "Checked for": "MCP"})
    ip = await c.call("get_iproperties")
    c.true(ip["design"]["Part Number"] == "TEST-1" and ip["custom"]["Checked for"] == "MCP", "iProperties kept", ip)
    await c.call("list_bodies")
    fc = (await c.call("find_faces", type="plane", normal=[0, 0, 1]))["items"][0]["ref"]
    c.near((await c.call("measure", a="XY Plane", b=fc))["distance_mm"], 10, "measured thickness")
    c.near((await c.call("measure", a="XY Plane", b="XZ Plane", kind="angle"))["angle_deg"], 90, "right angle")
    await c.call("select", refs=[fc])
    sel = await c.call("get_selection")
    c.true(sel and sel[0]["ref"] == fc, "selection reads back", sel)
    await c.call("update_document", rebuild_all=True)
    await c.call("save_document")


async def measuring(c):
    """Two blocks, 90 mm apart along X, 10 and 20 mm tall, and a rod."""
    await c.call("new_document", type="part", path=str(WORK / "blocks.ipt"))
    for n, x, h in (("a", 0, 10), ("b", 100, 20)):
        await c.call("create_sketch", plane="XY Plane", name=n)
        await c.call("draw", sketch_name=n, entities=[{"type": "rectangle", "center": [x, 0], "width": 10, "height": 10}])
        await c.call("extrude", sketch_name=n, distance=h, operation="new_body")
    await c.call("create_sketch", plane="XY Plane", name="r")
    await c.call("draw", sketch_name="r", entities=[{"type": "circle", "center": [0, 50], "radius": 5}])
    await c.call("extrude", sketch_name="r", distance=30, operation="new_body")
    tops = [(await c.call("find_faces", type="plane", normal=[0, 0, 1], near=[x, 0, 0], limit=1))["items"][0] for x in (0, 100)]
    c.true(tops[0]["ref"].startswith("Body:1") and tops[1]["ref"].startswith("Body:2"), "near picks the right face", tops)
    ab = {"a": tops[0]["ref"], "b": tops[1]["ref"]}
    c.near((await c.call("measure", **ab))["distance_mm"], math.hypot(90, 10), "true face to face distance")
    c.near((await c.call("measure", kind="plane_distance", **ab))["distance_mm"], 10, "height difference")
    c.near((await c.call("measure", a="Body:1", b="Body:2"))["distance_mm"], 90, "body to body")
    c.near((await c.call("measure", a="Body:1", b="Body:3"))["distance_mm"], 40, "block to rod")
    c.near((await c.call("measure", a="Body:2", b="Body:3"))["distance_mm"], math.hypot(95, 45) - 5, "corner to rod")


async def threads(c):
    await c.call("new_document", type="part", path=str(WORK / "threads.ipt"))
    await c.call("create_sketch", plane="XY Plane", name="S")
    await c.call("draw", sketch_name="S", entities=[{"type": "circle", "center": [0, 0], "radius": 15},
                                                      {"type": "circle", "center": [0, 0], "diameter": 9.921}])
    await c.call("extrude", sketch_name="S", distance=8)
    h = (await c.call("find_faces", holes_only=True))["items"][0]["ref"]
    await c.call("thread", face=h, designation="7/16-20 UNF", name="Cosmetic")
    await c.call("delete", refs=["Cosmetic"])
    r = await c.call("modelled_thread", face=h, designation="7/16-20 UNF")
    c.true(r["hand"] == "right" and r["internal"], "right-hand internal thread", r)
    c.near(r["removed_mm3"], 62, "thread volume is plausible", 0.1)
    await c.call("create_sketch", plane="XZ Plane", name="Rod")
    await c.call("draw", sketch_name="Rod", entities=[{"type": "circle", "center": [50, 0, 0], "radius": 5}])
    await c.call("extrude", sketch_name="Rod", distance=20, operation="new_body")
    f = [x for x in (await c.call("find_faces", type="cylinder", radius=5))["items"] if not x["is_hole"]][0]["ref"]
    await c.call("modelled_thread", _fails="should be", face=f, designation="M20x2.5")
    r = await c.call("modelled_thread", face=f, designation="M10x1.5", right_handed=False)
    c.true(r["hand"] == "left" and not r["internal"], "left-hand external thread, sideways", r)
    c.true((await c.call("screenshot", direction="iso", style="edges")).data, "picture returned")
    await c.call("save_document")


async def shapes(c):
    await c.call("new_document", type="part", path=str(WORK / "shapes.ipt"))
    await c.call("create_sketch", plane="XZ Plane", name="Prof")
    await c.call("draw", sketch_name="Prof", entities=[{"type": "line", "closed": True,
                                                          "points": [[10, 0, 0], [20, 0, 0], [20, 0, 30], [10, 0, 30]]}])
    r = await c.call("revolve", sketch_name="Prof", axis="Z Axis", name="Ring")
    c.near(r["volume_mm3"], math.pi * (400 - 100) * 30, "ring volume")
    top = (await c.call("find_faces", type="plane", normal=[0, 0, 1]))["items"][0]["ref"]
    r = await c.call("shell", thickness=2, open_faces=[top], name="Hollow")
    await c.call("delete", refs=["Hollow"])
    await c.call("add_work_plane", method="offset", refs=["XY Plane"], value=30, name="Lid")
    await c.call("add_work_plane", method="angle", refs=["Z Axis", "XZ Plane"], value=30, name="Tilt")
    await c.call("add_work_plane", method="fixed", origin=[0, 0, 5], name="Fixed")
    await c.call("add_work_plane", method="midplane", refs=["XY Plane", "Lid"], name="Middle")
    await c.call("add_work_axis", method="fixed", origin=[15, 0, 0], direction=[0, 0, 1], name="Off")
    await c.call("add_work_axis", method="two_planes", refs=["Tilt", "Lid"], name="Cross")
    await c.call("add_work_point", method="fixed", at=[1, 2, 3], name="P")
    await c.call("set_visibility", refs=["Lid", "Tilt", "Fixed", "Middle", "Off", "Cross", "P"], visible=False)
    await c.call("create_sketch", plane="Lid", name="Cut")
    await c.call("draw", sketch_name="Cut", entities=[{"type": "slot", "points": [[13, 0], [17, 0]], "width": 3}])
    await c.call("extrude", sketch_name="Cut", distance=5, operation="cut", direction="negative", name="Slot")
    r = await c.call("circular_pattern", features=["Slot"], axis="Z Axis", count=6, name="Slots")
    await c.call("split", tool_ref="Middle", mode="body", name="Halves")
    c.true(len(await c.call("list_bodies")) == 2, "split made two bodies")
    await c.call("combine", base="1", tools=["2"], operation="join", name="Whole")
    c.true(len(await c.call("list_bodies")) == 1, "combine joined them")
    await c.call("create_sketch", plane="XY Plane", name="Trace")
    await c.call("project_geometry", sketch_name="Trace", refs=["Edge:1", "X Axis"])
    await c.call("save_document")

    await c.call("new_document", type="part", path=str(WORK / "more.ipt"))
    await c.call("create_sketch", plane="XY Plane", name="A")
    await c.call("draw", sketch_name="A", entities=[{"type": "polygon", "center": [0, 0], "radius": 10, "sides": 6}])
    await c.call("create_sketch", plane="XY Plane", offset=20, name="B")
    await c.call("draw", sketch_name="B", entities=[{"type": "circle", "center": [0, 0], "radius": 5}])
    await c.call("loft", sketches=["A", "B"], name="Blend")
    await c.call("create_sketch", plane="XZ Plane", name="Path")
    await c.call("draw", sketch_name="Path", entities=[{"type": "line", "points": [[0, 0, 20], [0, 0, 40]]},
                                                         {"type": "arc", "points": [[0, 0, 40], [2.929, 0, 47.071], [10, 0, 50]]}])
    await c.call("create_sketch", plane="XY Plane", offset=20, name="Pipe")
    await c.call("draw", sketch_name="Pipe", entities=[{"type": "circle", "center": [0, 0], "radius": 3}])
    await c.call("sweep", profile_sketch="Pipe", path="Path/Line:1", name="Tube")
    await c.call("create_sketch", plane="XZ Plane", name="Wire")
    await c.call("draw", sketch_name="Wire", entities=[{"type": "circle", "center": [40, 0, 0], "radius": 1}])
    await c.call("add_work_axis", method="fixed", origin=[30, 0, 0], direction=[0, 0, 1], name="SpringAxis")
    await c.call("coil", profile_sketch="Wire", axis="SpringAxis", pitch=4, revolutions=5, operation="new_body", name="Spring")
    await c.call("create_sketch", plane="XY Plane", name="Block")
    await c.call("draw", sketch_name="Block", entities=[{"type": "rectangle", "center": [-60, 0], "width": 30, "height": 30},
                                                          {"type": "ellipse", "center": [-60, 0], "major": 6, "minor": 4},
                                                          # not part of the solid
                                                          {"type": "spline", "points": [[-80, 0], [-85, 5], [-80, 10]],
                                                           "construction": True}])
    r = await c.call("extrude", sketch_name="Block", distance=20, operation="new_body", taper=0, _fails="already has it", name="Block")
    r = await c.call("extrude", sketch_name="Block", distance=20, operation="new_body", name="Brick")
    top = (await c.call("find_faces", type="plane", normal=[0, 0, 1], near=[-60, 0, 20], limit=1))["items"][0]["ref"]
    await c.call("create_sketch", plane=top, name="Label")
    await c.call("draw", sketch_name="Label", entities=[{"type": "text", "at": [-72, 12, 20], "text": "V2", "height": 4}])
    await c.call("create_sketch", plane=top, name="Mark")
    await c.call("draw", sketch_name="Mark", entities=[{"type": "circle", "center": [-70, -10, 20], "radius": 2}])
    await c.call("emboss", sketch_name="Mark", depth=1, name="Dot")
    await c.call("rectangular_pattern", features=["Dot"], direction1="X Axis", count1=3, spacing1=6, name="Dots")
    await c.call("mirror", features=["Dot"], plane="XZ Plane", name="DotMirror")
    side = (await c.call("find_faces", type="plane", normal=[-1, 0, 0], body="3"))["items"][0]["ref"]
    await c.call("draft", faces=[side], fixed_plane="XY Plane", angle_deg=5, name="Taper")
    side = (await c.call("find_faces", type="plane", normal=[0, 1, 0], body="3"))["items"][0]["ref"]
    await c.call("thicken", faces=[side], distance=2, name="Pad")
    dome = (await c.call("find_faces", type="cylinder", radius=2, limit=1))["items"]
    c.true(dome, "embossed dots are there")
    await c.call("delete_faces", faces=[top], heal=False)
    await c.call("save_document")


async def sheet_metal(c):
    await c.call("new_document", type="sheet_metal", path=str(WORK / "bracket.ipt"))
    await c.call("create_sketch", plane="XY Plane", name="F")
    await c.call("draw", sketch_name="F", entities=[{"type": "rectangle", "corners": [[0, 0], [60, 40]]}])
    await c.call("sheet_metal_face", sketch_name="F", thickness=2)
    e = (await c.call("find_edges", type="line", direction=[0, 1, 0], near=[60, 20, 2], limit=1))["items"][0]["ref"]
    await c.call("sheet_metal_flange", edges=[e], distance=20)
    r = await c.call("flat_pattern")
    c.near(r["width_mm"], 40, "flat width", 0.001)
    r = await c.call("export_file", path=str(WORK / "flat.dxf"))
    c.true(r["bytes"] > 1000, "flat pattern DXF written", r)
    await c.call("save_document")


async def assembly(c):
    plate = str(WORK / "plate.ipt")
    await c.call("new_document", type="assembly", path=str(WORK / "asm.iam"))
    r = await c.call("place_component", path=plate, grounded=True)
    a = r["placed"][0]["ref"]
    r = await c.call("place_component", path=plate, position=[0, 0, 5], name="Upper")
    b = r["placed"][0]["ref"]
    i = await c.call("check_interference")
    c.true(i["count"] == 1, "overlap is found", i)
    r = await c.call("move_component", component=b, position=[0, 0, 40], rotate=[0, 0, 90])
    c.near(r["rotation_xyz"][2], 90, "turned 90 degrees")
    r = await c.call("move_component", component=b, rotate=[0, 0, -90], position=[0, 0, 0], relative=True)
    c.near(r["rotation_xyz"][2], 0, "turned back")
    c.near(r["position"][2], 40, "still 40 up")
    g = await c.call("clearance_report", below_mm=100)
    c.near(g[0]["gap_mm"], 30, "gap between plates")
    d = await c.call("degrees_of_freedom", component=b)
    c.true(d["translations"] == 3 and d["rotations"] == 3, "free component", d)
    await c.call("add_constraint", kind="flush", a=f"{a}|XY Plane", b=f"{b}|XY Plane", value=20, name="Height")
    fa = (await c.call("find_faces", component=a, type="plane", normal=[-1, 0, 0]))["items"][0]["ref"]
    fb = (await c.call("find_faces", component=b, type="plane", normal=[-1, 0, 0]))["items"][0]["ref"]
    await c.call("add_constraint", kind="flush", a=fa, b=fb)
    lc = await c.call("list_constraints", component=b)
    c.true(len(lc) == 2 and all(x["state"] == "UpToDate" for x in lc), "constraints hold", lc)
    await c.call("delete", refs=["Height"])
    e1 = (await c.call("find_edges", component=a, type="circle", at_z=10, radius=3, limit=1))["items"][0]["ref"]
    p = await c.call("place_component", path=str(WORK / "threads.ipt"), position=[0, 80, 0])
    t = p["placed"][0]["ref"]
    e2 = (await c.call("find_edges", component=t, type="circle", radius=15, limit=1))["items"][0]["ref"]
    await c.call("add_constraint", kind="insert", a=e1, b=e2)
    p = await c.call("place_component", path=str(WORK / "threads.ipt"), position=[0, -80, 0])
    u = p["placed"][0]["ref"]
    e3 = (await c.call("find_edges", component=u, type="circle", radius=15, limit=1))["items"][0]["ref"]
    e4 = (await c.call("find_edges", component=b, type="circle", radius=3, limit=1))["items"][0]["ref"]
    await c.call("add_joint", kind="rotational", a=e3, b=e4, name="Spin")
    await c.call("edit_component", component=u, visible=False, opacity=0.5, bom_structure="purchased")
    await c.call("edit_component", component=u, suppressed=True)
    await c.call("edit_component", component=u, suppressed=False, visible=True)
    await c.call("pattern_components", components=[t], kind="circular", axis="Z Axis", count=3, spacing=120)
    r = await c.call("list_components", depth=2)
    c.true(r["total"] >= 6, "components listed", r["total"])
    bom = await c.call("bill_of_materials", view="parts_only")
    c.true(any(x["part_number"] == "TEST-1" and x["quantity"] == 2 for x in bom), "BOM counts plates", bom)
    await c.call("design_view", action="add", name="Check")
    await c.call("design_view")
    await c.call("select", refs=[fa])
    sel = await c.call("get_selection")
    c.true(sel and sel[0]["ref"] == fa, "selection in an assembly reads back", sel)
    await c.call("mass_properties", component=a)
    await c.call("screenshot", direction=[1, 1, 0.5], zoom_to=b, width=600, height=400)
    await c.call("save_document", include_references=True)
    await c.call("list_references")
    await c.call("save_document_as", path=str(WORK / "plate_copy.ipt"), document="plate.ipt", copy=True)
    await c.call("replace_reference", old_path=plate, new_path=str(WORK / "plate_copy.ipt"))
    r = await c.call("backup_document", folder=str(WORK / "backups"))
    c.true(r["files"] >= 3, "backup copied the parts too", r)


async def drawing(c):
    await c.call("new_document", type="drawing", path=str(WORK / "plate.idw"))
    await c.call("edit_sheet", size="A3", orientation="landscape")
    v = (await c.call("add_base_view", model=str(WORK / "plate.ipt"), position=[120, 150], orientation="front"))["view"]
    p = (await c.call("add_projected_view", parent=v, position=[250, 150]))["view"]
    await c.call("add_projected_view", parent=v, position=[230, 230])
    cs = await c.call("view_curves", name=v)
    lines = [x for x in cs["curves"] if x["type"] == "line" and "start" in x]
    long = max(lines, key=lambda x: abs(x["start"][0] - x["end"][0]))
    r = await c.call("add_drawing_dimension", view_name=v, kind="linear", curves=[long["curve"]], text_position=[120, 105])
    c.true(r["dimension"], "dimension has text", r)
    circ = next(x for x in cs["curves"] if x["type"] == "circle")
    await c.call("add_drawing_dimension", view_name=v, kind="diameter", curves=[circ["curve"]], text_position=[60, 190])
    await c.call("add_center_marks", view_name=v)
    await c.call("retrieve_dimensions", view_name=p)
    await c.call("add_section_view", parent=v, line=[[120, 185], [120, 115]], position=[60, 60], label="A")
    await c.call("add_detail_view", parent=v, center=circ["center"], radius=8, position=[330, 80], scale=3)
    await c.call("add_note", note="Break sharp edges\nAll sizes in mm", position=[20, 280])
    await c.call("add_hole_table", view_name=v, position=[300, 280])
    await c.call("edit_view", name=p, position=[260, 150], new_name="SIDE")
    await c.call("edit_sheet", new=True, size="A4", orientation="portrait", name="Parts")
    av = (await c.call("add_base_view", model=str(WORK / "asm.iam"), position=[100, 150], orientation="iso", scale=0.5))["view"]
    await c.call("add_parts_list", view_name=av, position=[200, 280])
    d = await c.call("drawing_info")
    c.true(len(d["sheets"]) == 2 and d["sheets"][0]["dimensions"] >= 2, "drawing has what was added", d)
    await c.call("screenshot", width=800, height=600)
    r = await c.call("export_file", path=str(WORK / "sheet.pdf"))
    c.true(r["bytes"] > 5000, "PDF written", r)
    for ext, start in (("dwg", b"AC1032"), ("dxf", b"  0")):
        r = await c.call("export_file", path=str(WORK / f"sheet.{ext}"))
        files = [WORK / n for n in r.get("files", [f"sheet.{ext}"]) if n.endswith(ext)]
        c.true(files and all(f.read_bytes().startswith(start) and f.stat().st_size > 5000 for f in files), f"{ext} drawing is valid", r)
    await c.call("save_document")


async def exports(c):
    await c.call("save_document_as", _fails="already open", document="plate.ipt", path=str(WORK / "plate.ipt"), overwrite=True)
    await c.call("activate_document", document="plate.ipt")
    for ext in ("step", "iges", "sat", "stl", "obj", "x_t", "x_b", "jt", "gltf", "glb", "usdz", "pdf"):
        r = await c.call("export_file", path=str(WORK / f"plate.{ext}"))
        c.true(r.get("bytes", 1) > 500, f"{ext} has content", r)
    await c.call("export_file", _fails="already exists", path=str(WORK / "plate.step"))
    await c.call("screenshot", direction="iso", transparent=True, save_as=str(WORK / "plate.png"))
    c.true((WORK / "plate.png").exists(), "picture saved")
    await c.call("new_document", type="part", path=str(WORK / "imported.ipt"))
    r = await c.call("import_cad", path=str(WORK / "plate.step"))
    c.true(r["bodies_added"] == 1, "STEP came back as one body", r)
    a = (await c.call("mass_properties"))["volume_mm3"]
    b = (await c.call("mass_properties", document="plate.ipt"))["volume_mm3"]
    c.near(a, b, "volume survives STEP", 1e-3)
    await c.call("save_document")
    await c.call("open_document", path=str(WORK / "plate.step"), visible=False)


async def api(c):
    await c.call("activate_document", document="plate.ipt")
    r = await c.call("api_search", text="BoundaryPatch")
    c.true("BoundaryPatchFeatures" in r["types"], "API search", r["types"])
    r = await c.call("api_describe", target="HoleFeatures", contains="Tap")
    c.true(any("CreateTapInfo" in m for m in r["members"]), "API describe", r)
    await c.call("api_describe", target="DisplayModeEnum")
    await c.call("api_describe", target="doc.ComponentDefinition.Features")
    code = "n = 0\nfor f in cdef.Features:\n    if f.HealthStatus == const('kUpToDateHealth'):\n        n += 1\nprint(n)\n" \
           "[to_mm(p.Value) for p in cdef.Parameters if p.Name == 'width']"
    r = await c.call("run_api_script", code=code)
    c.near(r["result"][0], 100, "script reads the parameter")
    await c.call("run_api_script", code="w = cdef.WorkPlanes.AddByPlaneAndOffset(cdef.WorkPlanes[3], mm(7))\nw.Name = 'FromScript'")
    for bad, why in (("import os", "not supported"), ("app.VBAProjects", "not available"), ("doc.__class__", "not available"),
                     ("app._oleobj_", "not available"), ("app.ApplicationAddIns.Item(1).Automation", "not available"),
                     ("app.FileManager.DeleteFile('C:\\\\x.txt')", "not available"),
                     ("app.CommandManager.StartExecutable('cmd','')", "not available"),
                     ("doc.SaveAs('C:\\\\Windows\\\\x.ipt', True)", "outside the folders"), ("print.__self__", "not available"),
                     ("open('x')", "not defined")):
        await c.call("run_api_script", _fails=why, code=bad)
    n = len((await c.call("document_info"))["work_planes"])
    await c.call("run_api_script", _fails="Line 2", code="cdef.WorkPlanes.AddByPlaneAndOffset(cdef.WorkPlanes[3], 1)\ndoc.NoSuchThing")
    c.true(len((await c.call("document_info"))["work_planes"]) == n, "failed script was rolled back")


async def ilogic(c):
    await c.call("list_rules")
    code = 'Dim p = ThisDoc.Document.PropertySets.Item("Inventor User Defined Properties")\np.Add(RuleArguments("word"), "FromRule")'
    if os.environ["INVENTOR_MCP_ALLOW_ILOGIC"] == "1":
        await c.call("set_rule", name="Check", code=code)
        c.true("FromRule" not in (await c.call("get_iproperties"))["custom"], "saving a rule does not run it")
        await c.call("run_rule", rule="Check", arguments={"word": "hello"})
        ip = await c.call("get_iproperties")
        c.true(ip["custom"].get("FromRule") == "hello", "rule ran with its argument", ip["custom"])
        c.true((await c.call("list_rules", with_code=True))[0]["name"] == "Check", "rule is listed")
        await c.call("run_rule", rule="Check", _fails="")
        await c.call("set_rule", name="Check", code="this is not code (")
        await c.call("run_rule", rule="Check", _fails="")
        c.true(not await c.call("list_dialogs"), "a broken rule leaves no window open")
        await c.call("delete_rule", name="Check")
        f = str(WORK / "ext.iLogicVb")
        await c.call("write_rule_file", path=f, code='iProperties.Value("Custom", "Ext") = 5')
        await c.call("run_rule", rule=f, external=True)
    else:
        await c.call("set_rule", _fails="iLogic is off", name="Check", code=code)


async def tidy(c):
    docs = [d for d in await c.call("list_documents", include_referenced=True) if d["path"] and str(WORK).lower() in d["path"].lower()]
    order = {"drawing": 0, "assembly": 1, "part": 2}
    for d in sorted(docs, key=lambda d: order.get(d["type"], 3)):
        r = await c.s.call_tool("close_document", {"document": d["path"], "discard_changes": True})
        c.used.add("close_document")
        if r.isError and "not open" not in r.content[0].text:
            c.note(False, "close_document", r.content[0].text)


async def main():
    WORK.mkdir(parents=True)
    env = {**os.environ, "INVENTOR_MCP_ALLOWED_FOLDERS": str(WORK), "INVENTOR_MCP_ALLOW_ILOGIC": "1",
           "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
    os.environ["INVENTOR_MCP_ALLOW_ILOGIC"] = "1"
    server = StdioServerParameters(command=sys.executable, args=["-m", "inventor_mcp"], env=env)
    async with stdio_client(server) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        c = Check(s)
        first = json.loads((await s.call_tool("status", {})).content[0].text)["active_document"]
        only = set(sys.argv[1:])
        steps = [application, part, measuring, threads, shapes, sheet_metal, assembly, drawing, exports, api, ilogic]
        try:
            for fn in steps:
                if not only or fn.__name__ in only:
                    await group(c, fn)
        finally:
            await group(c, tidy)
            if first:
                await s.call_tool("activate_document", {"document": first})
    print(f"\n{c.ok} passed, {len(c.bad)} failed. {len(c.used & tools)} of {len(tools)} tools used.")
    if not only:
        print("Not used:", ", ".join(sorted(tools - c.used)) or "none")
    for b in c.bad:
        print("  FAIL", b[:600])
    shutil.rmtree(WORK, ignore_errors=True)
    return 1 if c.bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
