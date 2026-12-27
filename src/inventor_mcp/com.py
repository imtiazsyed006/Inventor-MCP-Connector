"""Connection to Inventor: one COM thread, jobs, transactions and unit helpers.

Inventor's API is single threaded. Every call therefore runs on one worker
thread that owns the COM connection, in the order it was asked for. Lengths are
centimetres and angles radians inside the API; tools speak millimetres and
degrees and convert here.
"""

import itertools
import math
import queue
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

import pythoncom
import pywintypes
from win32com.client import dynamic

PROG_ID = "Inventor.Application"

PART, ASSEMBLY, DRAWING, PRESENTATION = 12290, 12291, 12292, 12293
DOC_TYPES = {PART: "part", ASSEMBLY: "assembly", DRAWING: "drawing", PRESENTATION: "presentation"}

_RETRY = {-2147418111, -2147417846}  # call rejected / server busy
_GONE = {-2147023174, -2147023170, -2147417848, -2147220995}  # server died or disconnected


class InventorError(RuntimeError):
    """An error worth showing to the caller as is."""


def explain(exc: BaseException) -> str:
    if isinstance(exc, pywintypes.com_error):
        info = exc.excepinfo
        detail = (info[2] or "").strip() if info else ""
        code = info[5] if info and info[5] else exc.hresult
        if exc.hresult in _RETRY:
            return "Inventor is busy (a dialog or command is open). Use list_dialogs to see it, or try again."
        if exc.hresult in _GONE:
            return "Lost the connection to Inventor. It was closed or crashed; the next call reconnects."
        text = detail or (exc.strerror or "").strip() or "Unspecified error"
        return f"Inventor refused the call: {text} (0x{code & 0xFFFFFFFF:08X})"
    if isinstance(exc, AttributeError) and "<unknown>." in str(exc):
        return f"Inventor has no member '{str(exc).split('.')[-1]}' on that object. Use api_describe to see what it has."
    return f"{exc}" if isinstance(exc, (InventorError, ValueError, FileNotFoundError)) else f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- jobs


class Job:
    _ids = itertools.count(1)

    def __init__(self, name: str, fn: Callable[[], Any]):
        self.id = f"job-{next(Job._ids)}"
        self.name, self.fn = name, fn
        self.created = time.time()
        self.started: float | None = None
        self.finished: float | None = None
        self.result: Any = None
        self.error: str | None = None
        self.trace: str | None = None
        self.cancelled = False
        self.done = threading.Event()

    @property
    def state(self) -> str:
        if self.cancelled:
            return "cancelled"
        if self.finished:
            return "failed" if self.error else "done"
        return "running" if self.started else "queued"

    def summary(self) -> dict:
        end = self.finished or time.time()
        out = {"job_id": self.id, "tool": self.name, "state": self.state,
               "seconds": round(end - (self.started or self.created), 1)}
        if self.error:
            out["error"] = self.error
        return out


class Worker:
    def __init__(self) -> None:
        self.queue: queue.Queue[Job] = queue.Queue()
        self.jobs: dict[str, Job] = {}
        self.current: Job | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def submit(self, name: str, fn: Callable[[], Any]) -> Job:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="inventor-com", daemon=True)
                self._thread.start()
            job = Job(name, fn)
            self.jobs[job.id] = job
            for old in [k for k, j in self.jobs.items() if j.finished][:-50]:
                del self.jobs[old]
        self.queue.put(job)
        return job

    def _loop(self) -> None:
        pythoncom.CoInitialize()
        while True:
            job = self.queue.get()
            if job.cancelled:
                job.finished = time.time()
                job.done.set()
                continue
            self.current, job.started = job, time.time()
            try:
                job.result = job.fn()
            except BaseException as exc:  # noqa: BLE001 - reported to the caller
                job.error, job.trace = explain(exc), traceback.format_exc()
                if isinstance(exc, pywintypes.com_error) and exc.hresult in _GONE:
                    inv.reset()
            finally:
                job.finished, self.current = time.time(), None
                job.done.set()


worker = Worker()


# --------------------------------------------------------------------------- Inventor


class Inventor:
    """Holds the application object. Use only on the worker thread."""

    def __init__(self) -> None:
        self._app: Any = None
        self._const: dict[str, int] | None = None

    def reset(self) -> None:
        self._app = None

    @property
    def app(self) -> Any:
        if self._app is not None:
            for _ in range(40):
                try:
                    _ = self._app.Ready
                    return self._app
                except pywintypes.com_error as exc:
                    if exc.hresult not in _RETRY:
                        self._app = None
                        break
                    time.sleep(0.25)
            else:
                raise InventorError("Inventor is busy. Use list_dialogs to see whether a dialog is waiting.")
        try:
            unk = pythoncom.GetActiveObject(PROG_ID)
        except pywintypes.com_error:
            raise InventorError("Inventor is not running. Start it, or call launch_inventor.") from None
        self._app = dynamic.Dispatch(unk.QueryInterface(pythoncom.IID_IDispatch))
        return self._app

    def launch(self) -> Any:
        try:
            return self.app
        except InventorError:
            unk = pythoncom.CoCreateInstance(PROG_ID, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch)
            self._app = dynamic.Dispatch(unk)
            self._app.Visible = True
            for _ in range(240):
                try:
                    if self._app.Ready:
                        break
                except pywintypes.com_error:
                    pass
                time.sleep(0.5)
            return self._app

    # -- shortcuts
    @property
    def tg(self) -> Any:
        return self.app.TransientGeometry

    @property
    def to(self) -> Any:
        return self.app.TransientObjects

    @property
    def typelib(self) -> Any:
        return self.app._oleobj_.GetTypeInfo().GetContainingTypeLib()[0]

    @property
    def constants(self) -> dict[str, int]:
        """Every enum member of the installed Inventor version, by name."""
        if self._const is None:
            out: dict[str, int] = {}
            tl = self.typelib
            for i in range(tl.GetTypeInfoCount()):
                if tl.GetTypeInfoType(i) == pythoncom.TKIND_ENUM:
                    ti = tl.GetTypeInfo(i)
                    for j in range(ti.GetTypeAttr().cVars):
                        vd = ti.GetVarDesc(j)
                        out[ti.GetNames(vd[0])[0]] = vd[1]
            self._const = out
        return self._const

    def const(self, name: str) -> int:
        try:
            return self.constants[name]
        except KeyError:
            raise InventorError(f"Inventor has no constant '{name}'.") from None

    def doc(self, name: str | None = None, kind: int | tuple[int, ...] | None = None) -> Any:
        """The named open document (full path, file name or display name), or the active one."""
        app = self.app
        found = None
        if name:
            low = name.lower()
            docs = list(app.Documents)
            for test in (lambda d: d.FullDocumentName.lower() == low or d.FullFileName.lower() == low,
                         lambda d: d.FullFileName.lower().replace("/", "\\").rsplit("\\", 1)[-1] == low,
                         lambda d: d.DisplayName.lower() == low):
                hits = [d for d in docs if test(d)]
                if len(hits) > 1:
                    raise InventorError(f"'{name}' matches {len(hits)} open documents. Use the full path.")
                if hits:
                    found = hits[0]
                    break
            if found is None:
                raise InventorError(f"'{name}' is not open. Use list_documents or open_document.")
        else:
            found = app.ActiveDocument
            if found is None:
                raise InventorError("No document is open in Inventor.")
        if kind is not None:
            kinds = (kind,) if isinstance(kind, int) else kind
            if found.DocumentType not in kinds:
                want = " or ".join(DOC_TYPES[k] for k in kinds)
                raise InventorError(f"This needs a {want} document, but '{found.DisplayName}' is a "
                                    f"{DOC_TYPES.get(found.DocumentType, 'different kind of document')}.")
        return found

    def collection(self, items: list, kind: str = "Object") -> Any:
        col = getattr(self.to, f"Create{kind}Collection")()
        for it in items:
            col.Add(it)
        return col

    def matrix(self, cells: list[float]) -> Any:
        m = self.tg.CreateMatrix()
        m.PutMatrixData([float(c) for c in cells])
        return m


inv = Inventor()


def gap(a: Any, b: Any) -> float:
    """Smallest distance between two entities, in cm."""
    r = inv.app.MeasureTools.GetMinimumDistance(a, b)
    return r[0] if isinstance(r, tuple) else r


def rename(obj: Any, name: str) -> None:
    """Names are shared by features, sketches and work features, so a clash is common; say so plainly."""
    try:
        obj.Name = name
    except pywintypes.com_error:
        raise InventorError(f"Inventor will not use the name '{name}': something else in the model already has it, "
                            "or it holds a character that is not allowed.") from None


class transaction:
    """One undo step in Inventor; rolled back when the tool fails."""

    def __init__(self, doc: Any, name: str):
        self.doc, self.name, self.t = doc, name, None

    def __enter__(self) -> "transaction":
        try:
            self.t = inv.app.TransactionManager.StartTransaction(self.doc, f"Claude: {self.name}")
        except pywintypes.com_error:
            self.t = None
        return self

    def __exit__(self, et, ev, tb) -> bool:
        if self.t is not None:
            try:
                self.t.Abort() if et else self.t.End()
            except pywintypes.com_error:
                pass
        return False


class silent:
    """Suppress Inventor's prompts for the length of a call, then restore the user's setting."""

    def __enter__(self):
        self.app = inv.app
        self.was = self.app.SilentOperation
        self.app.SilentOperation = True

    def __exit__(self, *exc):
        try:
            self.app.SilentOperation = self.was
        except pywintypes.com_error:
            pass
        return False


# --------------------------------------------------------------------------- units

Value = float | int | str


def length(v: Value) -> float | str:
    """Millimetres to centimetres. Text such as '25 mm' or 'width/2' goes to Inventor unchanged."""
    return v if isinstance(v, str) else float(v) / 10.0


def angle(v: Value) -> float | str:
    return v if isinstance(v, str) else math.radians(float(v))


def mm(v: float) -> float:
    return round(v * 10.0, 6) + 0.0


def deg(v: float) -> float:
    return round(math.degrees(v), 6) + 0.0


def vec(p: Any) -> list[float]:
    """A direction."""
    return [round(p.X, 6) + 0.0, round(p.Y, 6) + 0.0, round(p.Z, 6) + 0.0]


def pt(p: Any) -> list[float]:
    """A position in mm (2D or 3D)."""
    out = [mm(p.X), mm(p.Y)]
    try:
        out.append(mm(p.Z))
    except (AttributeError, pywintypes.com_error):
        pass
    return out


def box(b: Any) -> dict:
    lo, hi = pt(b.MinPoint), pt(b.MaxPoint)
    return {"min": lo, "max": hi, "size": [round(h - l, 6) for l, h in zip(lo, hi)]}


def point(p: list[float]) -> Any:
    x, y, z = (list(p) + [0, 0, 0])[:3]
    return inv.tg.CreatePoint(x / 10.0, y / 10.0, z / 10.0)


def unit(v: list[float]) -> Any:
    x, y, z = (list(v) + [0, 0, 0])[:3]
    if not (x or y or z):
        raise ValueError("A direction needs at least one non-zero component.")
    return inv.tg.CreateUnitVector(float(x), float(y), float(z))


def health(obj: Any) -> str:
    code = obj.HealthStatus
    for name in ("kUpToDateHealth", "kOutOfDateHealth", "kDriverLostHealth", "kInErrorHealth", "kCannotComputeHealth",
                 "kSuppressedHealth", "kBeyondStopNodeHealth", "kInconsistentHealth", "kRedundantHealth",
                 "kDeletedHealth", "kNewlyAddedHealth", "kInvalidLimitsHealth", "kJointDOFLockedHealth"):
        if inv.constants.get(name) == code:
            return name[1:-6]
    return "Unknown"


def pick(options: dict[str, str], value: str, what: str) -> int:
    """Turn a friendly option name into an Inventor constant."""
    try:
        return inv.const(options[value.lower()])
    except KeyError:
        raise ValueError(f"{what} must be one of: {', '.join(options)}.") from None


OPERATIONS = {"join": "kJoinOperation", "cut": "kCutOperation", "intersect": "kIntersectOperation",
              "new_body": "kNewBodyOperation", "surface": "kSurfaceOperation"}
DIRECTIONS = {"positive": "kPositiveExtentDirection", "negative": "kNegativeExtentDirection",
              "symmetric": "kSymmetricExtentDirection"}
