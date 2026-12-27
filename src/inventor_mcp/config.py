"""Settings. The command line (see server.py) adds to these environment variables."""

import os
import tempfile
from pathlib import Path


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _folders() -> list[Path]:
    raw = os.environ.get("INVENTOR_MCP_ALLOWED_FOLDERS", "")
    # An unfilled installer field arrives as the literal "${user_config...}".
    parts = [p.strip().strip('"') for p in raw.split(os.pathsep)]
    parts = [p for p in parts if p and "${" not in p]
    return [Path(p) for p in parts] or [Path.home() / "Documents"]


ALLOWED_FOLDERS: list[Path] = _folders()
ALLOW_ILOGIC: bool = _flag("INVENTOR_MCP_ALLOW_ILOGIC")

# Calls that run longer than this return a job id, so the client never times out.
try:
    WAIT_SECONDS: float = float(os.environ.get("INVENTOR_MCP_WAIT_SECONDS", "40"))
except ValueError:
    WAIT_SECONDS = 40.0

SCRATCH: Path = Path(tempfile.gettempdir()) / "inventor-mcp"


class PathNotAllowed(ValueError):
    pass


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def check_write(path: str, overwrite: bool = False, make_parent: bool = True) -> str:
    """Return an absolute path that may be written, or raise.

    Writing is limited to the allowed folders, and an existing file is only
    replaced when the caller asked for that.
    """
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise PathNotAllowed(f"Give a full path, not '{path}'.")
    p = p.resolve()
    roots = [r.expanduser().resolve() for r in ALLOWED_FOLDERS] + [SCRATCH.resolve()]
    if not any(_inside(p, r) for r in roots):
        raise PathNotAllowed(
            f"'{p}' is outside the folders this connector may write to: "
            + ", ".join(str(r) for r in roots[:-1])
            + ". Add the folder in the connector's settings (INVENTOR_MCP_ALLOWED_FOLDERS)."
        )
    if p.exists() and not overwrite:
        raise PathNotAllowed(f"'{p}' already exists. Pass overwrite=true to replace it.")
    if make_parent:
        p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


def check_read(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_absolute():
        raise ValueError(f"Give a full path, not '{path}'.")
    if not p.exists():
        raise FileNotFoundError(f"'{p}' does not exist.")
    return str(p.resolve())
