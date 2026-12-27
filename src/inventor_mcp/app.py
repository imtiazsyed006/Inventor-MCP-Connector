"""The MCP server object and the decorator every tool uses."""

import functools
import json
from collections.abc import Callable
from typing import Any

import anyio
from mcp.server.fastmcp import FastMCP, Image
from mcp.types import ToolAnnotations

from inventor_mcp import config
from inventor_mcp.com import InventorError, inv, silent, transaction, worker

INSTRUCTIONS = """\
Drives the Autodesk Inventor that is open on this computer.

- Lengths are millimetres and angles degrees, in and out. Any size also accepts text with units or a
  parameter expression, such as "0.5 in" or "width / 2".
- `document` is optional everywhere: leave it out for the active document, or give a file name or full path.
- Geometry is named by a reference string: "XY Plane", "Z Axis", "Center Point", a work feature's name,
  "Face:12", "Edge:7", "Body:2/Face:3", "Sketch1/Line:2". In an assembly put the component first:
  "Bracket:1|Face:12". Face and edge numbers change when the model changes, so call find_faces or
  find_edges again after each feature.
- Every change is one undo step, and is rolled back when it fails.
- A call that takes long returns a job_id: poll it with get_job. If it seems stuck, call list_dialogs.
- For anything without its own tool, look it up with api_search and api_describe, then use run_api_script.
- Check the result of a build with a screenshot.
"""

mcp = FastMCP("inventor", instructions=INSTRUCTIONS)
REGISTRY: dict[str, dict] = {}


def _present(value: Any) -> Any:
    if isinstance(value, (Image, list)) and not (isinstance(value, list) and not any(isinstance(v, Image) for v in value)):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def finish(job) -> Any:
    if job.error:
        raise InventorError(job.error)
    return _present(job.result)


def still_running(job) -> str:
    from inventor_mcp.dialogs import find_dialogs

    out = {**job.summary(), "note": "Still working. Poll with get_job."}
    try:
        dialogs = find_dialogs()
    except Exception:  # noqa: BLE001 - only a hint
        dialogs = []
    if dialogs:
        out["note"] = "Inventor is showing a dialog that may be blocking this call. See answer_dialog."
        out["dialogs"] = dialogs
    return json.dumps(out, ensure_ascii=False)


def tool(kind: str = "read", title: str | None = None) -> Callable:
    """Register a tool that runs on the Inventor thread.

    kind: read    - looks only
          change  - edits the model, inside one undoable transaction
          destroy - the same, but removes something
          app     - acts on the application or on files; no transaction
          free    - does not touch Inventor's API at all; runs off the Inventor thread
    """
    hints = ToolAnnotations(title=title, readOnlyHint=kind in ("read",), destructiveHint=kind == "destroy",
                            openWorldHint=False)

    def wrap(fn: Callable) -> Callable:
        def run(kw: dict) -> Any:
            with silent():
                if kind in ("change", "destroy"):
                    with transaction(inv.doc(kw.get("document")), fn.__name__):
                        return fn(**kw)
                return fn(**kw)

        @functools.wraps(fn)
        async def call(**kw: Any) -> Any:
            if kind == "free":
                return _present(await anyio.to_thread.run_sync(lambda: fn(**kw)))
            body = (lambda: fn(**kw)) if getattr(fn, "_raw", False) else (lambda: run(kw))
            job = worker.submit(fn.__name__, body)
            await anyio.to_thread.run_sync(lambda: job.done.wait(config.WAIT_SECONDS), abandon_on_cancel=True)
            return finish(job) if job.done.is_set() else still_running(job)

        mcp.add_tool(call, name=fn.__name__, annotations=hints, structured_output=False)
        REGISTRY[fn.__name__] = {"fn": fn, "kind": kind, "doc": (fn.__doc__ or "").strip()}
        return fn

    return wrap


def raw(fn: Callable) -> Callable:
    """Mark a tool that must run even when Inventor is not up yet."""
    fn._raw = True
    return fn
