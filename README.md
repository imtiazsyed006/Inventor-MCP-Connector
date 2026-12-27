# inventor-mcp

Lets Claude, or any other [MCP](https://modelcontextprotocol.io) client, work in the **Autodesk Inventor** that is open on your PC:
model parts, build assemblies, make drawings, measure, check for collisions, take pictures and export.

It talks to Inventor's own API directly. There is no MATLAB, macro or add-in in between.

> Community project. Not made, endorsed or supported by Autodesk. Autodesk and Inventor are trademarks of Autodesk, Inc.

## What it can do

112 tools, all listed in [docs/TOOLS.md](docs/TOOLS.md):

| Area | Examples |
|---|---|
| Parts | sketches, dimensions, extrude, revolve, sweep, loft, coil, holes, fillets, shells, patterns, mirror, split, combine, emboss |
| Threads | cosmetic threads, and **real cut helical threads** for printing or machining, with the hand measured after cutting |
| Sheet metal | faces, flanges, flat pattern, DXF |
| Assemblies | place, move, constrain, joints, patterns, interference, smallest gaps, degrees of freedom, bill of materials |
| Drawings | views, sections, details, dimensions, centre marks, hole tables, parts lists, PDF |
| Documents | parameters, iProperties, materials, colours, mass properties, dated backups |
| Pictures and files | screenshots Claude can see; STEP, IGES, SAT, STL, OBJ, glTF, USDZ, Parasolid, JT, PDF, DWG, DXF |
| Everything else | search Inventor's API, describe any object, and run short sandboxed scripts against it |

How it behaves:

- **Undoable.** Each change is one step in Inventor's undo list, and a change that fails is rolled back.
- **No time limit.** A long call becomes a job that Claude can check on.
- **Not stuck on dialogs.** It can read and answer an Inventor error window while the API is blocked.
- **Millimetres and degrees** everywhere, or text such as `"0.5 in"` and `"width / 2"`.

## Install

You need Windows, Autodesk Inventor and [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`).
Developed and tested with Inventor Professional 2027.2; other versions are untested.

**Claude Desktop:** download `inventor-mcp.mcpb` from the releases page and open it, or drag it onto
Settings → Extensions. Choose the folders Claude may write to. The first start takes a little longer while the Python packages download.

**Any other MCP client:** clone this repository and add

```json
{
  "mcpServers": {
    "inventor": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\inventor-mcp", "--no-dev", "inventor-mcp", "D:\\CAD", "D:\\Exports"]
    }
  }
}
```

The paths at the end are the folders it may write to. Without any, that is your Documents folder.

Then open Inventor and try: *"What is open in Inventor?"* or *"Make a 60 x 40 x 5 mm plate with four M4 holes, 5 mm from the edges,
and show me."*

## Safety

- **Writing** is limited to the folders you choose, and an existing file is only replaced when that is asked for.
  Reading is not limited: any CAD file you can open, it can open.
- **API scripts** run in a small interpreter that reaches Inventor objects only: no imports, files, macros, add-ins or other programs.
  It is a guard against mistakes, not a hardened security boundary.
- **iLogic is off** by default, because a rule can run any code on your computer. Turn it on with *Allow iLogic*, or `--allow-ilogic`.
- It works in your live session. Keep backups of work you care about; `backup_document` makes a dated copy.

## Good to know

- Face and edge numbers, such as `Face:12`, change when the model changes. Look them up again after each feature.
- Inventor does one thing at a time. While you are in the middle of a command or a dialog, calls may wait or fail.
- `measure` gives the true distance between real faces. Use `plane_distance` for a thickness or an offset.
- `run_command` starts ribbon commands, many of which open a dialog meant for a person.

## Develop

```
uv sync
uv run ruff check .
uv run pytest                          # no Inventor needed
uv run python tests/live_check.py      # needs Inventor open; uses scratch files in your temp folder
uv run python scripts/make_docs.py     # after adding or changing a tool
npx @anthropic-ai/mcpb pack . inventor-mcp.mcpb
```

A tool is one function with a docstring in `src/inventor_mcp/tools/`, marked `@tool("read" | "change" | "destroy" | "app")`.
`change` and `destroy` give it a transaction. Convert with `length()`, `angle()` and `mm()`: the API itself uses centimetres and radians.

## Licence

[MIT](LICENSE)
