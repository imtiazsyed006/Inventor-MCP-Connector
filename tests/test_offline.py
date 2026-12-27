"""Checks that need Windows but not Inventor."""

import pytest

pytest.importorskip("win32com", reason="Windows only")

from inventor_mcp import config  # noqa: E402
from inventor_mcp.tools import assembly, features  # noqa: E402


@pytest.mark.parametrize(("text", "major", "pitch"), [
    ("M10x1.5", 10, 1.5), ("M10", 10, 1.5), ("m6 x 1", 6, 1), ("7/16-20 UNF", 11.1125, 1.27), ("5/16-24 UNF", 7.9375, 25.4 / 24),
    ("1 1/8-7 UNC", 28.575, 25.4 / 7), ("#8-32 UNC", 4.1656, 0.79375), ("1/4-20", 6.35, 1.27)])
def test_parse_thread(text, major, pitch):
    assert features.parse_thread(text) == pytest.approx((major, pitch))


def test_parse_thread_rejects_nonsense():
    with pytest.raises(ValueError):
        features.parse_thread("big one")


@pytest.mark.parametrize("angles", [(10, 20, 30), (0, 0, 90), (-45, 60, 170), (90, 0, 0)])
def test_rotation_round_trip(angles):
    r = assembly.rotation(*angles)
    cells = [*r[0], 0, *r[1], 0, *r[2], 0, 0, 0, 0, 1]
    assert assembly.euler(cells) == pytest.approx(angles, abs=1e-6)


def test_writes_stay_in_allowed_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_FOLDERS", [tmp_path / "ok"])
    assert config.check_write(str(tmp_path / "ok" / "sub" / "a.ipt"))
    for bad in (tmp_path / "other.ipt", tmp_path / "ok" / ".." / "other.ipt", tmp_path / "ok2" / "a.ipt"):
        with pytest.raises(config.PathNotAllowed):
            config.check_write(str(bad))
    with pytest.raises(config.PathNotAllowed):
        config.check_write("relative.ipt")


def test_overwrite_must_be_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_FOLDERS", [tmp_path])
    f = tmp_path / "a.ipt"
    f.write_text("x")
    with pytest.raises(config.PathNotAllowed):
        config.check_write(str(f))
    assert config.check_write(str(f), overwrite=True)


def test_every_tool_is_documented_and_registered():
    import inventor_mcp.tools  # noqa: F401
    from inventor_mcp.app import REGISTRY, mcp

    names = {t.name for t in mcp._tool_manager.list_tools()}
    assert names == set(REGISTRY) and len(names) > 100
    assert all(r["doc"] for r in REGISTRY.values())
