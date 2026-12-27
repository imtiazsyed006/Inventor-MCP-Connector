"""Entry point: a stdio MCP server."""

import argparse
import logging
import sys
from pathlib import Path


def main() -> None:
    if sys.platform != "win32":
        sys.exit("inventor-mcp drives Autodesk Inventor, which runs on Windows only.")
    ap = argparse.ArgumentParser(prog="inventor-mcp", description="MCP server for Autodesk Inventor (stdio).")
    ap.add_argument("folders", nargs="*", help="folders the server may write to (default: your Documents folder)")
    ap.add_argument("--allow-ilogic", action="store_true", help="let the client write and run iLogic rules, which can run any code")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

    from inventor_mcp import config

    folders = [Path(f) for f in args.folders if f.strip() and "${" not in f]
    if folders:
        config.ALLOWED_FOLDERS = folders
    config.ALLOW_ILOGIC = config.ALLOW_ILOGIC or args.allow_ilogic

    import inventor_mcp.tools  # noqa: F401 - registers the tools
    from inventor_mcp.app import mcp

    mcp.run("stdio")
