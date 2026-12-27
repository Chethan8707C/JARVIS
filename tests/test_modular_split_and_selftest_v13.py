"""Tests for Section 5: tools package modular split, facade forwarding, --self-test, spec & docs."""

from __future__ import annotations

import subprocess
import sys
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools  # noqa: E402


def test_tools_package_layout_and_size() -> None:
    assert not (ROOT / "tools.py").exists(), "Monolithic tools.py should be replaced by tools/ package"
    tools_dir = ROOT / "tools"
    assert (tools_dir / "__init__.py").is_file()

    expected_submodules = (
        "win_input",
        "safety_vision",
        "system_power",
        "apps",
        "media",
        "ui_automation",
        "productivity",
        "research",
    )
    for mod_name in expected_submodules:
        mod_path = tools_dir / f"{mod_name}.py"
        assert mod_path.is_file(), f"Missing submodule {mod_path}"
        line_count = len(mod_path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 1200, f"Submodule {mod_name}.py unexpectedly huge ({line_count} lines)"
        assert hasattr(tools, mod_name), f"tools package missing submodule attr {mod_name}"

    assert len(tools.ALL_TOOLS) == 62, f"Expected 62 tools in ALL_TOOLS, got {len(tools.ALL_TOOLS)}"
    names = [fn.__name__ for fn in tools.ALL_TOOLS]
    assert len(names) == len(set(names)), "Duplicate tool function names in ALL_TOOLS"
    assert all(callable(fn) for fn in tools.ALL_TOOLS)
    print("[PASS] tools/ package layout, submodule bounds & ALL_TOOLS inventory verified.")


def test_facade_forwarding_and_monkeypatch_symmetry() -> None:
    # 1. Reassigning a function on tools forwards to owning submodule and affects sibling callers.
    calls: list[str] = []

    def fake_open_app(app_name: str = "") -> str:
        calls.append(app_name)
        return f"FAKE_OPEN:{app_name}"

    orig_open = tools.open_application
    try:
        tools.open_application = fake_open_app  # type: ignore[assignment]
        assert tools.apps.open_application is fake_open_app
        res = tools.execute_routine_steps(
            {"name": "TestMod", "steps": [{"action": "open_app", "arg": "Notepad"}]}
        )
        assert calls == ["Notepad"], f"Cross-module call did not observe facade patch: {calls}"
        assert "FAKE_OPEN:Notepad" in res
    finally:
        tools.open_application = orig_open
    assert tools.apps.open_application is orig_open

    # 2. unittest.mock.patch preserves live mutable global updates inside submodules.
    orig_cb = tools._TIMER_ALERT_CALLBACK
    sentinel_cb = lambda msg: None  # noqa: E731
    tools.set_timer_alert_listener(sentinel_cb)
    try:
        assert tools._TIMER_ALERT_CALLBACK is sentinel_cb
        with unittest.mock.patch("tools._TIMER_ALERT_CALLBACK", None):
            assert tools.system_power._TIMER_ALERT_CALLBACK is None
            assert tools._TIMER_ALERT_CALLBACK is None
        assert tools.system_power._TIMER_ALERT_CALLBACK is sentinel_cb
        assert tools._TIMER_ALERT_CALLBACK is sentinel_cb
    finally:
        tools.set_timer_alert_listener(orig_cb)

    print("[PASS] tools facade live read/write & unittest.mock.patch symmetry verified.")


def test_packaging_readme_and_promoted_tests() -> None:
    spec_text = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")
    for hidden in (
        '"tools"',
        '"tools.win_input"',
        '"tools.safety_vision"',
        '"tools.system_power"',
        '"tools.apps"',
        '"tools.media"',
        '"tools.ui_automation"',
        '"tools.productivity"',
        '"tools.research"',
        '"query_router"',
        '"security_guard"',
        '"trace_store"',
        '"mcp_bridge"',
        '"ollama_bridge"',
    ):
        assert hidden in spec_text, f"jarvis.spec missing hiddenimport {hidden}"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for marker in ("tools/", "ollama_bridge.py", "tests/", "--self-test", "Compact Mini Overlay"):
        assert marker in readme, f"README.md missing Section 5 marker: {marker}"

    tests_dir = ROOT / "tests"
    assert (tests_dir / "run_all.py").is_file()
    test_files = sorted(tests_dir.glob("test_*.py"))
    assert len(test_files) >= 16, f"Expected >= 16 promoted test suites, found {len(test_files)}"
    for tf in test_files:
        txt = tf.read_text(encoding="utf-8")
        assert 'r"c:\\VS_Code' not in txt, f"Non-portable ROOT remains in {tf.name}"

    print("[PASS] packaging/jarvis.spec, README.md, and promoted tests/ directory verified.")


def test_cli_self_test_flag() -> None:
    res = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "--self-test"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, f"main.py --self-test failed ({res.returncode}): {res.stdout}\n{res.stderr}"
    assert "[SELF-TEST PASS]" in res.stdout, f"Unexpected --self-test output: {res.stdout}"

    dist_exe = ROOT / "dist" / "JARVIS" / "JARVIS.exe"
    if dist_exe.is_file():
        exe_res = subprocess.run(
            [str(dist_exe), "--self-test"],
            cwd=str(dist_exe.parent),
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert exe_res.returncode == 0, (
            f"JARVIS.exe --self-test failed ({exe_res.returncode}): {exe_res.stdout}\n{exe_res.stderr}"
        )
        assert "[SELF-TEST PASS]" in exe_res.stdout, f"Unexpected exe --self-test output: {exe_res.stdout}"
    print("[PASS] Headless CLI main.py --self-test & dist/JARVIS/JARVIS.exe --self-test passed cleanly.")


def main() -> None:
    test_tools_package_layout_and_size()
    test_facade_forwarding_and_monkeypatch_symmetry()
    test_packaging_readme_and_promoted_tests()
    test_cli_self_test_flag()
    print("\nALL SECTION 5 MODULAR SPLIT & SELF-TEST CHECKS PASSED!")


if __name__ == "__main__":
    main()
