"""Find and answer Inventor's modal dialogs. Uses plain window messages, so it works while the API is blocked."""

import ctypes
import re
from ctypes import wintypes

import win32con
import win32gui
import win32process

CAPTIONS = {"ok", "cancel", "yes", "no", "close", "abort", "retry", "ignore", "continue", "apply", "done", "yes to all", "no to all"}


def _main_windows() -> dict[int, int]:
    """Inventor process id -> main window."""
    out: dict[int, int] = {}

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and re.match(r"Autodesk Inventor", win32gui.GetWindowText(hwnd)) \
                and not win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            out[win32process.GetWindowThreadProcessId(hwnd)[1]] = hwnd
        return True

    win32gui.EnumWindows(visit, None)
    return out


def _text(hwnd: int) -> str:
    """Window text, also from edit boxes in another process, without hanging on a busy window."""
    buf = ctypes.create_unicode_buffer(4096)
    ok = ctypes.windll.user32.SendMessageTimeoutW(wintypes.HWND(hwnd), win32con.WM_GETTEXT, 4096, buf, win32con.SMTO_ABORTIFHUNG,
                                                  300, None)
    return (buf.value if ok else win32gui.GetWindowText(hwnd)).strip()


def _children(hwnd: int) -> list[tuple[int, str, str]]:
    """(window, kind, text) of the visible controls. Win32 and Windows Forms controls differ only in class name."""
    kids: list[tuple[int, str, str]] = []

    def visit(h, _):
        if win32gui.IsWindowVisible(h):
            cls = win32gui.GetClassName(h).upper()
            kind = next((k for k in ("BUTTON", "STATIC", "RICHEDIT", "EDIT") if k in cls), "OTHER")
            text = _text(h)
            if kind == "OTHER" and text.replace("&", "").lower() in CAPTIONS:
                kind = "BUTTON"  # Autodesk's own button controls
            kids.append((h, kind, text))
        return True

    try:
        win32gui.EnumChildWindows(hwnd, visit, None)
    except win32gui.error:
        pass
    return kids


def find_dialogs() -> list[dict]:
    pids = _main_windows()
    found: list[dict] = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.IsWindowEnabled(hwnd):
            return True
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        title = win32gui.GetWindowText(hwnd)
        if pid not in pids or hwnd == pids[pid] or not title:
            return True
        cls = win32gui.GetClassName(hwnd)
        disabled = not win32gui.IsWindowEnabled(pids[pid])
        # Real dialogs, Windows Forms ones (iLogic errors and forms), and anything that has locked the main window.
        if cls != "#32770" and not cls.startswith("WindowsForms") and not disabled:
            return True
        kids = _children(hwnd)
        buttons = [t.replace("&", "") for _, k, t in kids if k == "BUTTON" and t]
        text = "\n".join(dict.fromkeys(t for _, k, t in kids if k != "BUTTON" and t))
        found.append({"dialog_id": hwnd, "title": title, "text": text[:3000], "buttons": buttons, "locks_inventor": disabled})
        return True

    win32gui.EnumWindows(visit, None)
    return found


def answer(dialog_id: int, button: str | None) -> dict:
    match = next((d for d in find_dialogs() if d["dialog_id"] == dialog_id), None)
    if match is None:
        raise ValueError("That dialog is not open any more. Call list_dialogs again.")
    if button is None:
        win32gui.PostMessage(dialog_id, win32con.WM_CLOSE, 0, 0)
        return {"closed": match["title"]}
    want = button.replace("&", "").strip().lower()
    for h, kind, t in _children(dialog_id):
        if kind == "BUTTON" and t.replace("&", "").strip().lower() == want:
            if "BUTTON" in win32gui.GetClassName(h).upper():
                win32gui.PostMessage(h, win32con.BM_CLICK, 0, 0)
            else:
                for msg in (win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP):
                    win32gui.PostMessage(h, msg, win32con.MK_LBUTTON, 5 | 5 << 16)
            return {"pressed": t.replace("&", ""), "dialog": match["title"]}
    raise ValueError(f"No button '{button}'. This dialog has: {', '.join(match['buttons']) or 'no readable buttons'}.")
