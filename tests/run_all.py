"""Unified runner for the promoted J.A.R.V.I.S. regression test suites."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import time

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent

ORDERED_SUITES = [
    "test_speed_and_voice_v1.py",
    "test_smart_automation_and_memory_v2.py",
    "test_instant_response.py",
    "test_custom_wake_words.py",
    "test_verified_whatsapp_and_edit_guard.py",
    "test_app_launch_verification.py",
    "test_security_sync_and_packaging_v4.py",
    "test_nextgen_voice_wake_v5.py",
    "test_cross_device_sync_and_notif_v6.py",
    "test_productivity_shortcuts_routines_v7.py",
    "test_hud_polish_docs_and_dist_v8.py",
    "test_vision_and_safe_guard_v9.py",
    "test_bidirectional_phone_bridge_v10.py",
    "test_ollama_and_auto_memory_v11.py",
    "test_ui_mini_overlay_and_android_routines_v12.py",
    "test_modular_split_and_selftest_v13.py",
    "test_openjarvis_upgrades_v14.py",
    "test_local_first_and_offline_stt_v15.py",
]


def discover_suites(filter_text: str = "") -> list[Path]:
    known = {name: i for i, name in enumerate(ORDERED_SUITES)}
    all_tests = sorted(
        TESTS_DIR.glob("test_*.py"),
        key=lambda p: (known.get(p.name, 999), p.name),
    )
    if filter_text.strip():
        needle = filter_text.strip().lower()
        all_tests = [p for p in all_tests if needle in p.name.lower()]
    return all_tests


def main() -> int:
    parser = argparse.ArgumentParser(description="Run J.A.R.V.I.S. regression test suites.")
    parser.add_argument(
        "-k",
        "--filter",
        default="",
        help="Optional case-insensitive filename substring filter.",
    )
    args = parser.parse_args()

    suites = discover_suites(args.filter)
    if not suites:
        print("No matching test suites found.")
        return 1

    print(f"Running {len(suites)} J.A.R.V.I.S. test suite(s) from {TESTS_DIR}...\n")
    failures: list[tuple[str, int]] = []
    t_total = time.monotonic()

    for suite in suites:
        t0 = time.monotonic()
        res = subprocess.run(
            [sys.executable, str(suite)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        dt = time.monotonic() - t0
        if res.returncode == 0:
            print(f"[PASS] {suite.name:48s} ({dt:5.2f}s)")
        else:
            failures.append((suite.name, res.returncode))
            print(f"[FAIL] {suite.name:48s} ({dt:5.2f}s, exit={res.returncode})")
            if res.stdout:
                print("--- STDOUT ---\n" + res.stdout[-2000:])
            if res.stderr:
                print("--- STDERR ---\n" + res.stderr[-2000:])

    total_dt = time.monotonic() - t_total
    passed = len(suites) - len(failures)
    print(f"\nSummary: {passed}/{len(suites)} suite(s) passed in {total_dt:.2f}s.")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
