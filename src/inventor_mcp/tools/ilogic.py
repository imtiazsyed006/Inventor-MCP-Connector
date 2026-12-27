"""iLogic rules. Rules are programs, so all but listing needs the "Allow iLogic" setting."""

from pathlib import Path
from typing import Any

from inventor_mcp import config
from inventor_mcp.app import tool
from inventor_mcp.com import InventorError, inv

ILOGIC = "{3BDD8D79-2179-4B11-8A5A-257B1C0263AC}"


def engine() -> Any:
    a = inv.app.ApplicationAddIns.ItemById(ILOGIC)
    if not a.Activated:
        a.Activate()
    auto = a.Automation
    auto.CallingFromOutside = True  # errors come back to us instead of only to the screen
    return auto


class quiet:
    """Keep iLogic from stopping on an error window while a call runs."""

    def __init__(self, eng: Any):
        self.eng = eng

    def __enter__(self) -> None:
        self.was = self.eng.SilentOperation
        self.eng.SilentOperation = True

    def __exit__(self, *exc: Any) -> bool:
        self.eng.SilentOperation = self.was
        return False


def allowed() -> None:
    if not config.ALLOW_ILOGIC:
        raise InventorError("iLogic is off, because a rule can run any code on this computer. The person can turn on "
                            "'Allow iLogic' in the connector's settings (INVENTOR_MCP_ALLOW_ILOGIC=1).")


@tool("read", "List iLogic rules")
def list_rules(document: str | None = None, with_code: bool = False) -> list:
    """iLogic rules stored in a document."""
    rules = engine().Rules(inv.doc(document))
    if rules is None:
        return []
    return [{"name": r.Name, "active": bool(r.IsActive), **({"code": r.Text} if with_code else {})} for r in rules]


@tool("app", "Run an iLogic rule")
def run_rule(rule: str, external: bool = False, arguments: dict[str, Any] | None = None, document: str | None = None) -> dict:
    """Run an iLogic rule from the document, or an external rule file by name or full path.

    A long rule keeps running as a job; poll get_job. arguments reach the rule as RuleArguments.
    """
    allowed()
    doc, eng = inv.doc(document), engine()
    names = None
    if arguments:
        names = inv.to.CreateNameValueMap()
        for k, v in arguments.items():
            names.Add(k, v)
    with quiet(eng):
        if external:
            code = eng.RunExternalRuleWithArguments(doc, rule, names) if names else eng.RunExternalRule(doc, rule)
        else:
            code = eng.RunRuleWithArguments(doc, rule, names) if names else eng.RunRule(doc, rule)
    if code:
        raise InventorError(f"The rule '{rule}' failed (code {code}).")
    return {"ran": rule}


@tool("change", "Write an iLogic rule")
def set_rule(name: str, code: str, document: str | None = None) -> dict:
    """Create or replace an iLogic rule in a document. Does not run it."""
    allowed()
    doc, eng = inv.doc(document), engine()
    with quiet(eng):
        old = eng.GetRule(doc, name)
        if old is not None:
            old.Text = code
            return {"updated": name}
        # Inventor runs a rule as it is added, so add an empty one and fill it in.
        eng.AddRule(doc, name, "' ")
        eng.GetRule(doc, name).Text = code
    return {"created": name}


@tool("app", "Write an external rule file")
def write_rule_file(path: str, code: str, overwrite: bool = False) -> dict:
    """Save iLogic code as an external rule (.iLogicVb or .vb) in an allowed folder."""
    allowed()
    if Path(path).suffix.lower() not in (".ilogicvb", ".vb", ".txt"):
        raise ValueError("Rule files end in .iLogicVb, .vb or .txt.")
    out = config.check_write(path, overwrite)
    Path(out).write_text(code, encoding="utf-8")
    return {"file": out}


@tool("destroy", "Delete an iLogic rule")
def delete_rule(name: str, document: str | None = None) -> dict:
    """Remove an iLogic rule from a document."""
    allowed()
    engine().DeleteRule(inv.doc(document), name)
    return {"deleted": name}
