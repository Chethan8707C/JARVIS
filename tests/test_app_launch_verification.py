import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools  # noqa: E402


def test_known_folder_and_filters() -> None:
    resolved_cmd = tools._resolve_known_folder_app_id(
        "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\cmd.exe"
    )
    assert resolved_cmd and Path(resolved_cmd).is_file(), f"KnownFolder failed: {resolved_cmd}"

    # Fake StartApps list verifying ignore_words and no partial reverse hijack ('wordpad' -> 'word')
    orig_cache = tools._START_APPS_CACHE
    try:
        tools._START_APPS_CACHE = [
            {"Name": "Word", "AppID": "Microsoft.Office.WINWORD.EXE.15"},
            {"Name": "Git FAQs", "AppID": "https://gitforwindows.org/faq"},
            {"Name": "Git Documentation", "AppID": "C:\\Git\\doc.exe"},
            {"Name": "WhatsApp", "AppID": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"},
        ]
        assert tools._find_start_app("WordPad") is None
        wa = tools._find_start_app("WhatsApp")
        assert wa == ("WhatsApp", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App")
    finally:
        tools._START_APPS_CACHE = orig_cache

    print("PASS: test_known_folder_and_filters")


def test_honest_failure_on_missing_or_failed_launch() -> None:
    res_missing = tools.open_application("nonexistent_fake_app_999")
    assert "could not locate" in res_missing.lower(), f"Expected honest missing msg, got: {res_missing}"
    assert "launched" not in res_missing.lower() and not res_missing.lower().startswith("opened")

    # Simulate broken executable exiting immediately with code 1 and no window
    orig_find_first = tools._find_first_existing
    orig_start_app = tools._find_start_app
    orig_shortcut = tools._find_start_menu_shortcut
    orig_existing = tools._find_window_by_process_or_title

    class BadProc:
        def poll(self):
            return 1

    orig_popen = subprocess.Popen
    try:
        tools._find_window_by_process_or_title = lambda *a, **kw: None
        tools._find_first_existing = lambda cands: r"C:\Windows\System32\cmd.exe"
        tools._find_start_app = lambda *a, **kw: None
        tools._find_start_menu_shortcut = lambda *a, **kw: None
        subprocess.Popen = lambda *a, **kw: BadProc()  # type: ignore[assignment]

        res_bad = tools.open_application("BrokenAppDemo")
        assert "did not actually open" in res_bad.lower(), f"Expected honest error, got: {res_bad}"
    finally:
        tools._find_first_existing = orig_find_first
        tools._find_start_app = orig_start_app
        tools._find_start_menu_shortcut = orig_shortcut
        tools._find_window_by_process_or_title = orig_existing
        subprocess.Popen = orig_popen

    print("PASS: test_honest_failure_on_missing_or_failed_launch")


def test_real_calculator_uwp_launch_and_verify() -> None:
    was_running = tools._is_process_running(("CalculatorApp.exe",))
    if not was_running:
        res = tools.open_application("Calculator")
        assert res.startswith("Opened "), f"Real Calculator launch failed to verify: {res}"
        time.sleep(0.4)
        assert tools._is_process_running(("CalculatorApp.exe",)) or tools._snapshot_visible_hwnds()
        tools.close_application("calculator")
    else:
        res = tools.open_application("Calculator")
        assert res.startswith("Opened ")
    print("PASS: test_real_calculator_uwp_launch_and_verify")


if __name__ == "__main__":
    test_known_folder_and_filters()
    test_honest_failure_on_missing_or_failed_launch()
    test_real_calculator_uwp_launch_and_verify()
    print("ALL APP LAUNCH VERIFICATION TESTS PASSED!")
