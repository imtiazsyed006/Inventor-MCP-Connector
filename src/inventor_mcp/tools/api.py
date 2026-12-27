"""The whole Inventor API: search it, describe objects, and run short safe scripts against it."""

import ast
import operator
import re
from typing import Any

import pythoncom
import pywintypes
from win32com.client import dynamic

from inventor_mcp import config
from inventor_mcp.app import tool
from inventor_mcp.com import InventorError, deg, inv, mm
from inventor_mcp.refs import resolve

BASIC = {2: "short", 3: "long", 4: "single", 5: "double", 8: "str", 9: "object", 11: "bool", 12: "variant", 13: "unknown",
         17: "byte", 24: "void"}
KIND = {1: "method", 2: "get", 4: "set", 8: "set"}


def type_name(td: Any, ti: Any) -> str:
    if isinstance(td, tuple):
        if td[0] == 26:
            return type_name(td[1], ti)
        if td[0] == 27:
            return f"array of {type_name(td[1], ti)}"
        if td[0] == 29:
            try:
                return ti.GetRefTypeInfo(td[1]).GetDocumentation(-1)[0]
            except pywintypes.com_error:
                return "?"
    return BASIC.get(td, str(td))


def members(ti: Any, contains: str | None = None) -> list[str]:
    seen: dict[str, dict] = {}
    for i in range(ti.GetTypeAttr().cFuncs):
        f = ti.GetFuncDesc(i)
        if 0x60000000 <= f.memid < 0x60020000:
            continue
        names = ti.GetNames(f.memid)
        if names[0].startswith("_") or (contains and contains.lower() not in names[0].lower()):
            continue
        row = seen.setdefault(names[0], {"kinds": [], "sig": ""})
        row["kinds"].append(KIND.get(f.invkind, "?"))
        if f.invkind in (1, 2):
            args = []
            for k, a in enumerate(f.args):
                flags = a[1]
                args.append(("out " if flags & 2 else "") + (names[k + 1] if k + 1 < len(names) else "value")
                            + ": " + type_name(a[0], ti) + (" = optional" if flags & 16 else ""))
            row["sig"] = (f"({', '.join(args)})" if args or f.invkind == 1 else "") + f" -> {type_name(f.rettype[0], ti)}"
    out = []
    for n, r in seen.items():
        tag = "" if "method" in r["kinds"] else (" [read/write]" if "set" in r["kinds"] and "get" in r["kinds"] else " [read]")
        out.append(f"{n}{r['sig']}{tag}")
    return out


_index: list[tuple[str, int, int]] = []
_members: dict[str, list[str]] = {}


def index() -> list[tuple[str, int, int]]:
    if not _index:
        tl = inv.typelib
        _index.extend((tl.GetDocumentation(i)[0], tl.GetTypeInfoType(i), i) for i in range(tl.GetTypeInfoCount()))
    return _index


@tool("read", "Search the Inventor API")
def api_search(text: str, limit: int = 40) -> dict:
    """Search Inventor's own API definition for object types, members and constants, such as "Boundary" or "kSection"."""
    low = text.lower()
    if not _members:  # some 60,000 names; read once
        tl = inv.typelib
        for name, kind, i in index():
            if kind == pythoncom.TKIND_ENUM or name.startswith(("_", "IRx")):
                continue
            ti = tl.GetTypeInfo(i)
            names = dict.fromkeys(ti.GetNames(ti.GetFuncDesc(j).memid)[0] for j in range(ti.GetTypeAttr().cFuncs))
            _members[name] = [n for n in names if not n.startswith("_")]
    types = [t for t in _members if low in t.lower()]
    found = [f"{t}.{n}" for t, ns in _members.items() for n in ns if low in n.lower()][:limit]
    consts = [k for k in inv.constants if low in k.lower()]
    return {"types": sorted(types)[:limit], "members": found, "constants": sorted(consts)[:limit]}


@tool("read", "Describe an API object")
def api_describe(target: str, contains: str | None = None, document: str | None = None) -> dict:
    """List the members of an API type ("HoleFeatures"), an enum ("DisplayModeEnum"), or a live object.

    A live object is an expression such as "doc.ComponentDefinition.Features" or "ref('Face:3').Geometry".
    contains filters by member name.
    """
    tl = inv.typelib
    for name, kind, i in index():
        if name.lower() == target.lower():
            ti = tl.GetTypeInfo(i)
            if kind == pythoncom.TKIND_ENUM:
                return {"enum": name, "values": {ti.GetNames(ti.GetVarDesc(j)[0])[0]: ti.GetVarDesc(j)[1]
                                                 for j in range(ti.GetTypeAttr().cVars)}}
            return {"type": name, "members": members(ti, contains)}
    value = Script(document).evaluate(target)
    if not is_com(value):
        return {"value": plain(value)}
    ti = value._oleobj_.GetTypeInfo()
    return {"type": ti.GetDocumentation(-1)[0], "members": members(ti, contains)}


# --------------------------------------------------------------------------- safe scripts


def is_com(v: Any) -> bool:
    return isinstance(v, dynamic.CDispatch)


def plain(v: Any, depth: int = 0) -> Any:
    """Something that can be sent back as JSON."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, dict):
        return {str(k): plain(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [plain(x, depth + 1) for x in list(v)[:500]]
    if is_com(v):
        try:
            t = v._oleobj_.GetTypeInfo().GetDocumentation(-1)[0]
        except pywintypes.com_error:
            t = "object"
        out = {"object": t}
        for k in ("Name", "DisplayName", "Count"):
            try:
                x = getattr(v, k)
                if isinstance(x, (str, int)):
                    out[k.lower()] = x
            except (AttributeError, pywintypes.com_error):
                pass
        if t in ("Point", "Vector", "UnitVector"):
            out["xyz"] = [v.X, v.Y, v.Z]
        return out
    return str(v)


# Members that would lead out of Inventor: other programs, macros, add-in code and file deletion.
BLOCKED = {"vbe", "vbaprojects", "vbaproject", "automation", "startexecutable", "addmacrocontroldefinition", "getinterfaceobject",
           "getinterfaceobject32", "deletefile", "languagetools", "quit", "licensechallenge", "licenseresponse", "login",
           "webviews", "webbrowserdialogs", "postprivateevent", "ilogicoptions", "importapplicationoptions",
           "getprivatestorage", "getprivatestream", "testmanager", "adpdeviceid", "adpsessionid", "loginuserid",
           "closeall", "addins", "setmissingaddinbehavior"}
OPENERS = {"open", "openwithoptions", "createdefinition", "itembyname", "add", "replace", "replace2"}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Mod: operator.mod,
       ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_,
       ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
       ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
STR_METHODS = {"lower", "upper", "startswith", "endswith", "split", "strip", "replace", "join", "find"}
LIST_METHODS = {"append", "extend", "index", "count", "sort"}
MAX_STEPS = 200_000


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


def looks_like_path(s: str) -> bool:
    return bool(re.match(r"^([A-Za-z]:[\\/]|\\\\|//)", s))


class Script:
    """A small interpreter for a Python subset. It can reach Inventor objects and nothing else."""

    def __init__(self, document: str | None = None):
        self.out: list[Any] = []
        self.steps = 0
        doc = inv.doc(document) if (document or inv.app.ActiveDocument is not None) else None
        self.env: dict[str, Any] = {
            "app": inv.app, "doc": doc, "tg": inv.tg, "to": inv.to, "True": True, "False": False, "None": None,
            "const": inv.const, "ref": lambda r: resolve(doc, r), "print": lambda *a: self.out.append(plain(a[0] if len(a) == 1 else a)),
            "mm": lambda v: v / 10.0, "to_mm": mm, "deg": lambda v: v * 0.017453292519943295, "to_deg": deg,
            "collection": lambda items, kind="Object": inv.collection(list(items), kind),
            "len": lambda x: x.Count if is_com(x) else len(x), "range": self._range, "round": round, "abs": abs, "min": min,
            "max": max, "sum": sum, "sorted": sorted, "str": str, "int": int, "float": float, "list": list, "enumerate": enumerate,
            "zip": zip,
            "type_of": lambda o: o._oleobj_.GetTypeInfo().GetDocumentation(-1)[0] if is_com(o) else type(o).__name__,
        }
        self.reserved = set(self.env)
        if doc is not None:
            try:
                self.env["cdef"] = doc.ComponentDefinition
            except (AttributeError, pywintypes.com_error):
                pass

    @staticmethod
    def _range(*a: int) -> range:
        r = range(*a)
        if len(r) > MAX_STEPS:
            raise ValueError("That range is too long.")
        return r

    def run(self, code: str) -> dict:
        tree = ast.parse(code)
        last = None
        for i, node in enumerate(tree.body):
            try:
                if i == len(tree.body) - 1 and isinstance(node, ast.Expr):
                    last = self.ev(node.value)
                else:
                    self.st(node)
            except (_Break, _Continue):
                raise ValueError("break or continue outside a loop.") from None
            except Exception as exc:
                exc.args = (*exc.args,)
                raise InventorError(f"Line {node.lineno}: {_say(exc)}") from exc
        out: dict[str, Any] = {}
        if self.out:
            out["printed"] = self.out
        if last is not None or not self.out:
            out["result"] = plain(last)
        return out

    def evaluate(self, expr: str) -> Any:
        return self.ev(ast.parse(expr.strip(), mode="eval").body)

    def tick(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise InventorError("The script ran too many steps and was stopped.")

    # -- statements
    def st(self, n: ast.stmt) -> None:
        self.tick()
        if isinstance(n, ast.Expr):
            self.ev(n.value)
        elif isinstance(n, ast.Assign):
            v = self.ev(n.value)
            for t in n.targets:
                self.assign(t, v)
        elif isinstance(n, ast.AugAssign):
            self.assign(n.target, OPS[type(n.op)](self.ev(n.target), self.ev(n.value)))
        elif isinstance(n, ast.If):
            for s in n.body if self.ev(n.test) else n.orelse:
                self.st(s)
        elif isinstance(n, ast.For):
            for v in self.ev(n.iter):
                self.assign(n.target, v)
                try:
                    for s in n.body:
                        self.st(s)
                except _Break:
                    break
                except _Continue:
                    continue
        elif isinstance(n, ast.Break):
            raise _Break
        elif isinstance(n, ast.Continue):
            raise _Continue
        elif isinstance(n, ast.Try) and not n.finalbody:
            try:
                for s in n.body:
                    self.st(s)
            except (_Break, _Continue):
                raise
            except Exception:  # noqa: BLE001 - the script chose to carry on
                for h in n.handlers:
                    for s in h.body:
                        self.st(s)
                    break
        elif not isinstance(n, ast.Pass):
            raise ValueError(f"'{type(n).__name__}' is not supported here. Use assignments, if, for, try and calls.")

    def assign(self, t: ast.expr, v: Any) -> None:
        if isinstance(t, ast.Name):
            if t.id in self.reserved:
                raise ValueError(f"'{t.id}' is a built-in name here.")
            self.env[t.id] = v
        elif isinstance(t, ast.Attribute):
            obj = self.ev(t.value)
            self.guard(obj, t.attr)
            if t.attr.lower() in ("fullfilename", "filename") and isinstance(v, str):
                config.check_write(v)
            setattr(obj, t.attr, v)
        elif isinstance(t, ast.Subscript):
            obj, k = self.ev(t.value), self.ev(t.slice)
            if is_com(obj):
                raise ValueError("Use obj.Item(i).Property = value.")
            obj[k] = v
        elif isinstance(t, (ast.Tuple, ast.List)):
            vals = list(v)
            if len(vals) != len(t.elts):
                raise ValueError("Wrong number of values to unpack.")
            for a, b in zip(t.elts, vals):
                self.assign(a, b)
        else:
            raise ValueError("Cannot assign to that.")

    # -- expressions
    def guard(self, obj: Any, attr: str) -> None:
        if attr.startswith("_") or attr.lower() in BLOCKED:
            raise InventorError(f"'{attr}' is not available in scripts, because it reaches outside Inventor's model.")
        if is_com(obj):
            return
        ok = STR_METHODS if isinstance(obj, str) else LIST_METHODS if isinstance(obj, list) else ()
        if attr not in ok:
            raise InventorError(f"A {type(obj).__name__} has no usable member '{attr}' here.")

    def ev(self, n: ast.expr) -> Any:  # noqa: C901 - one branch per kind of expression
        self.tick()
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            if n.id not in self.env:
                raise ValueError(f"'{n.id}' is not defined. Available: {', '.join(sorted(self.env))}.")
            return self.env[n.id]
        if isinstance(n, ast.Attribute):
            obj = self.ev(n.value)
            self.guard(obj, n.attr)
            return getattr(obj, n.attr)
        if isinstance(n, ast.Subscript):
            obj = self.ev(n.value)
            if isinstance(n.slice, ast.Slice):
                s = n.slice
                return obj[slice(*(self.ev(x) if x else None for x in (s.lower, s.upper, s.step)))]
            k = self.ev(n.slice)
            return obj.Item(k) if is_com(obj) else obj[k]
        if isinstance(n, ast.Call):
            return self.call(n)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = self.ev(n.left), self.ev(n.right)
            if isinstance(n.op, ast.Mult) and any(isinstance(x, (str, list, tuple)) for x in (a, b)) and \
                    any(isinstance(x, int) and x > 10_000 for x in (a, b)):
                raise ValueError("That would be too large.")
            return OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp):
            return OPS[type(n.op)](self.ev(n.operand))
        if isinstance(n, ast.BoolOp):
            v: Any = None
            for x in n.values:
                v = self.ev(x)
                if bool(v) != isinstance(n.op, ast.And):
                    return v
            return v
        if isinstance(n, ast.Compare):
            a = self.ev(n.left)
            for op, r in zip(n.ops, n.comparators):
                b = self.ev(r)
                if isinstance(op, (ast.Is, ast.IsNot)):
                    hit = (a is None and b is None) if None in (a, b) else a == b
                    hit = hit if isinstance(op, ast.Is) else not hit
                else:
                    hit = OPS[type(op)](a, b)
                if not hit:
                    return False
                a = b
            return True
        if isinstance(n, ast.IfExp):
            return self.ev(n.body if self.ev(n.test) else n.orelse)
        if isinstance(n, (ast.List, ast.Tuple)):
            vals = [self.ev(x) for x in n.elts]
            return vals if isinstance(n, ast.List) else tuple(vals)
        if isinstance(n, ast.Dict):
            return {self.ev(k): self.ev(v) for k, v in zip(n.keys, n.values) if k is not None}
        if isinstance(n, ast.JoinedStr):
            return "".join(str(self.ev(v.value)) if isinstance(v, ast.FormattedValue) else str(v.value) for v in n.values)
        if isinstance(n, (ast.ListComp, ast.GeneratorExp)):
            out: list[Any] = []
            self.comprehend(n.generators, 0, lambda: out.append(self.ev(n.elt)))
            return out
        if isinstance(n, ast.DictComp):
            d: dict[Any, Any] = {}

            def add() -> None:
                d[self.ev(n.key)] = self.ev(n.value)

            self.comprehend(n.generators, 0, add)
            return d
        raise ValueError(f"'{type(n).__name__}' is not supported here.")

    def comprehend(self, gens: list, i: int, emit: Any) -> None:
        if i == len(gens):
            emit()
            return
        for v in self.ev(gens[i].iter):
            self.assign(gens[i].target, v)
            if all(self.ev(t) for t in gens[i].ifs):
                self.comprehend(gens, i + 1, emit)

    def call(self, n: ast.Call) -> Any:
        fn = self.ev(n.func)
        args = [self.ev(a) for a in n.args]
        kw = {k.arg: self.ev(k.value) for k in n.keywords if k.arg}
        name = n.func.attr.lower() if isinstance(n.func, ast.Attribute) else ""
        if name == "execute" or name == "execute2":
            raise InventorError("Use the run_command tool to start commands.")
        if isinstance(n.func, ast.Attribute):
            for a in args:
                if isinstance(a, str) and looks_like_path(a):
                    if name in OPENERS:
                        config.check_read(a)
                    else:
                        config.check_write(a)
        if not callable(fn):  # a property written like a method
            return fn if not args else fn.Item(*args)
        return fn(*args, **kw)


def _say(exc: BaseException) -> str:
    from inventor_mcp.com import explain

    return explain(exc)


@tool("change", "Run an Inventor API script")
def run_api_script(code: str, document: str | None = None) -> dict:
    """Run a short script against the Inventor API, for anything without its own tool. One undo step; rolled back on error.

    A safe subset of Python: assignments, if, for, try, comprehensions and calls. No imports, files or other programs.
    Names: app, doc, cdef (doc.ComponentDefinition), tg (TransientGeometry), to (TransientObjects), const("kName"),
    ref("Face:3"), collection([...], "Edge"), print, len, range and usual helpers.
    The API uses centimetres and radians: write mm(25) and deg(45); read with to_mm(x) and to_deg(x).
    col[1] means col.Item(1). The last expression is returned. Example:
        for f in cdef.Features:
            if f.Name.startswith("Hole"): print(f.Name, f.HealthStatus)
    """
    return Script(document).run(code)
