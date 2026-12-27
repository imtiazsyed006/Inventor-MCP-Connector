"""Application, jobs, dialogs, undo and Inventor commands."""

from inventor_mcp import __version__, config, dialogs
from inventor_mcp.app import raw, tool
from inventor_mcp.com import DOC_TYPES, InventorError, inv, worker


@tool("read", "Inventor status")
def status() -> dict:
    """Inventor version, active document, project, active command and this connector's settings."""
    app = inv.app
    d = app.ActiveDocument
    return {
        "inventor": app.SoftwareVersion.DisplayVersion,
        "connector": __version__,
        "active_document": d.FullDocumentName or d.DisplayName if d is not None else None,
        "active_type": DOC_TYPES.get(d.DocumentType) if d is not None else None,
        "open_documents": app.Documents.VisibleDocuments.Count,
        "active_command": app.CommandManager.ActiveCommand or None,
        "project": app.DesignProjectManager.ActiveDesignProject.FullFileName,
        "allowed_folders": [str(p) for p in config.ALLOWED_FOLDERS],
        "ilogic_enabled": config.ALLOW_ILOGIC,
    }


@tool("app", "Start Inventor")
@raw
def launch_inventor() -> dict:
    """Start Inventor when it is not running, or attach to the running one."""
    app = inv.launch()
    return {"inventor": app.SoftwareVersion.DisplayVersion, "ready": bool(app.Ready)}


@tool("free", "Get a job")
def get_job(job_id: str, wait_seconds: float = 30) -> dict:
    """Progress or result of a call that was still running. Waits up to wait_seconds (at most 50)."""
    job = worker.jobs.get(job_id)
    if job is None:
        raise InventorError(f"No job '{job_id}'. Known: {', '.join(worker.jobs) or 'none'}.")
    job.done.wait(max(0.0, min(wait_seconds, 50.0)))
    out = job.summary()
    if job.state == "done":
        from mcp.server.fastmcp import Image

        res = job.result
        out["result"] = "(an image; take the screenshot again)" if isinstance(res, Image) else res
    elif job.state == "running":
        found = dialogs.find_dialogs()
        if found:
            out["dialogs"] = found
    return out


@tool("free", "List jobs")
def list_jobs() -> list:
    """Recent calls with their state and duration."""
    return [j.summary() for j in list(worker.jobs.values())[-25:]]


@tool("free", "Cancel a queued job")
def cancel_job(job_id: str) -> dict:
    """Cancel a job that has not started. Inventor cannot interrupt a running call."""
    job = worker.jobs.get(job_id)
    if job is None:
        raise InventorError(f"No job '{job_id}'.")
    if job.started:
        raise InventorError("That job has already started, and Inventor cannot interrupt it.")
    job.cancelled = True
    return job.summary()


@tool("free", "List Inventor dialogs")
def list_dialogs() -> list:
    """Dialogs Inventor is showing now, with their text and buttons. Works while another call is blocked."""
    return dialogs.find_dialogs()


@tool("free", "Answer an Inventor dialog")
def answer_dialog(dialog_id: int, button: str | None = None) -> dict:
    """Press a button on an Inventor dialog by its caption, or close the dialog when no button is given.

    Read the dialog with list_dialogs first. A dialog the person opened themselves is theirs to answer.
    """
    return dialogs.answer(dialog_id, button)


@tool("app", "Undo")
def undo(steps: int = 1, document: str | None = None) -> dict:
    """Undo the last steps in a document. Each connector call that edits a model is one step."""
    doc = inv.doc(document)
    if inv.app.ActiveDocument.FullDocumentName != doc.FullDocumentName:
        doc.Activate()
    tm = inv.app.TransactionManager
    done = []
    for _ in range(max(1, steps)):
        committed = tm.CommittedTransactions
        if committed.Count == 0:
            break
        name = committed.Item(committed.Count).DisplayName
        tm.UndoTransaction()
        done.append(name)
    return {"undone": done}


@tool("app", "Redo")
def redo(steps: int = 1) -> dict:
    """Redo steps that were just undone."""
    tm = inv.app.TransactionManager
    n = 0
    for _ in range(max(1, steps)):
        if tm.UndoneTransactions.Count == 0:
            break
        tm.RedoTransaction()
        n += 1
    return {"redone": n}


_commands: list[tuple[str, str]] = []


@tool("read", "Search Inventor commands")
def search_commands(text: str, limit: int = 40) -> list:
    """Find Inventor ribbon commands by name, for use with run_command."""
    if not _commands:  # reading some thousands of names takes a while, so do it once
        _commands.extend((c.InternalName, c.DisplayName or "") for c in inv.app.CommandManager.ControlDefinitions)
    low = text.lower()
    return [{"name": n, "label": d} for n, d in _commands if low in n.lower() or low in d.lower()][:limit]


@tool("app", "Run an Inventor command")
def run_command(name: str) -> dict:
    """Start an Inventor ribbon command by its internal name, as if its button had been pressed.

    Many commands open a dialog that waits for the person. Prefer the dedicated tools.
    """
    if any(w in name.lower() for w in ("vba", "macro", "ilogic")) and not config.ALLOW_ILOGIC:
        raise InventorError("Code commands are off. Turn on 'Allow iLogic' in the connector's settings.")
    c = None
    try:
        c = inv.app.CommandManager.ControlDefinitions.Item(name)
    except Exception:  # noqa: BLE001 - replaced by a clearer message
        pass
    if c is None:
        raise InventorError(f"No command '{name}'. Use search_commands.")
    if not c.Enabled:
        raise InventorError(f"'{c.DisplayName}' is not available in the current document or environment.")
    c.Execute2(False)
    return {"started": c.InternalName, "label": c.DisplayName}
