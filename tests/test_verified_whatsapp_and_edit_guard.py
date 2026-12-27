import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain  # noqa: E402
import tools  # noqa: E402


def test_phone_and_recipient_matching() -> None:
    assert tools._normalize_phone_digits("8073380425") == "918073380425"
    assert tools._normalize_phone_digits("+91 80733 80425") == "918073380425"
    assert tools._normalize_phone_digits("08073380425") == "918073380425"
    assert tools._normalize_phone_digits("+1 415-555-0100") == "14155550100"
    assert tools._normalize_phone_digits("Rahul") is None

    assert tools._match_target_text("8073380425", "+91 80733 80425", "918073380425") is True
    assert tools._match_target_text("8073380425", "College Friends Group", "918073380425") is False
    print("PASS: test_phone_and_recipient_matching")


def test_click_ui_skips_edit_search_box_and_verifies() -> None:
    orig_resolve = tools._resolve_target_window
    orig_uia = tools._uia_inspect_elements
    orig_ocr = tools._ocr_scan_window
    orig_click = tools._click_screen_point
    orig_focus = tools._focus_window

    clicks: list[tuple[int, int]] = []
    fake_rect = (0, 0, 1200, 800)

    try:
        tools._resolve_target_window = lambda app="", wait_up_to=1.5: (999, "WhatsApp", fake_rect)
        tools._focus_window = lambda hwnd: None
        tools._click_screen_point = lambda x, y, button="left", double_click=False: clicks.append((x, y))

        # Case A: Query exists ONLY inside Search [Edit] -> MUST warn and NOT click Edit!
        tools._uia_inspect_elements = lambda hwnd: [
            {
                "type": "Edit",
                "name": "Search or start a new chat",
                "value": "8073380425",
                "cx": 200,
                "cy": 110,
                "left": 80,
                "top": 90,
                "right": 340,
                "bottom": 130,
                "interactive": True,
            },
            {"type": "Text", "name": "College Friends Group", "cx": 600, "cy": 60, "interactive": False},
        ]
        tools._ocr_scan_window = lambda rect: [
            {"text": "8073380425", "cx": 200, "cy": 110},  # Inside Search Edit rect
            {"text": "College Friends Group", "cx": 600, "cy": 60},
        ]

        res_warn = tools.click_ui_element("8073380425")
        assert res_warn.startswith("WARNING:"), f"Expected WARNING, got: {res_warn}"
        assert clicks == [], f"Should NOT click search box when no result matches, clicked: {clicks}"

        ver_fail = tools.verify_active_screen("8073380425")
        assert ver_fail.startswith("NOT_VERIFIED:"), f"Expected NOT_VERIFIED, got: {ver_fail}"

        # Case B: Search Edit has query AND OCR/UIA has actual result row below at (190, 210)
        tools._ocr_scan_window = lambda rect: [
            {"text": "8073380425", "cx": 200, "cy": 110},  # Inside Search Edit -> filtered out
            {"text": "+91 80733 80425", "cx": 190, "cy": 210},  # Real result below
        ]
        res_ok = tools.click_ui_element("8073380425")
        assert clicks == [(190, 210)], f"Expected click on result (190, 210), got {clicks} ({res_ok})"

        ver_ok = tools.verify_active_screen("8073380425")
        assert ver_ok.startswith("VERIFIED:"), f"Expected VERIFIED, got: {ver_ok}"
    finally:
        tools._resolve_target_window = orig_resolve
        tools._uia_inspect_elements = orig_uia
        tools._ocr_scan_window = orig_ocr
        tools._click_screen_point = orig_click
        tools._focus_window = orig_focus

    print("PASS: test_click_ui_skips_edit_search_box_and_verifies")


def test_whatsapp_action_aborts_on_wrong_group_and_sends_when_verified() -> None:
    orig_ensure = tools._ensure_whatsapp_window
    orig_resolve = tools._resolve_target_window
    orig_scan = tools._scan_whatsapp_regions
    orig_click = tools._click_screen_point
    orig_focus = tools._focus_window
    orig_type = tools._send_unicode_text
    orig_combo = tools._send_key_combo
    orig_vk = tools._press_virtual_key
    orig_startfile = getattr(os, "startfile", None)

    sent_actions: list[tuple] = []
    fake_rect = (0, 0, 1200, 800)

    try:
        tools._ensure_whatsapp_window = lambda wait_up_to=4.5: (888, "WhatsApp", fake_rect)
        tools._resolve_target_window = lambda app="", wait_up_to=1.5: (888, "WhatsApp", fake_rect)
        tools._focus_window = lambda hwnd: None
        tools._send_key_combo = lambda keys: (True, "+".join(keys))
        tools._press_virtual_key = lambda vk, repeats=1: sent_actions.append(("vk", vk))
        tools._click_screen_point = lambda x, y, button="left", double_click=False: sent_actions.append(("click", x, y))
        tools._send_unicode_text = lambda text: sent_actions.append(("type", text))
        os.startfile = lambda url: sent_actions.append(("uri", url))  # type: ignore[assignment]

        # Scenario 1: Unverified group stays open -> must ABORT without typing 'hi' or clicking Send!
        tools._scan_whatsapp_regions = lambda hwnd, rect: {
            "elements": [],
            "edit_rects": [],
            "ocr": [],
            "header_text": "College Friends Group",
            "errors": [],
            "send_btn": {"cx": 1150, "cy": 760},
            "composer": {"cx": 750, "cy": 760, "value": "", "name": "Type a message"},
            "sidebar_search": {"cx": 190, "cy": 110, "bottom": 135},
        }
        res_abort = tools.whatsapp_action("8073380425", "hi", send=True)
        assert "aborted" in res_abort.lower(), f"Expected safe abort, got: {res_abort}"
        assert ("type", "hi") not in sent_actions, "CRITICAL: typed 'hi' despite wrong group remaining open!"
        assert ("click", 1150, 760) not in sent_actions, "CRITICAL: clicked Send on wrong group!"

        # Scenario 2: URI switches WhatsApp right-pane header cleanly to '+91 80733 80425'
        sent_actions.clear()
        calls = {"n": 0}

        def scan_switching(hwnd, rect):
            calls["n"] += 1
            if calls["n"] == 1:
                hdr = "College Friends Group"
            else:
                hdr = "+91 80733 80425"
            return {
                "elements": [],
                "edit_rects": [],
                "ocr": [],
                "header_text": hdr,
                "errors": [],
                "send_btn": {"type": "Button", "name": "Send", "cx": 1150, "cy": 760},
                "composer": {"type": "Edit", "cx": 750, "cy": 760, "value": "", "name": "Type a message"},
                "sidebar_search": {"type": "Edit", "cx": 190, "cy": 110, "bottom": 135},
            }

        tools._scan_whatsapp_regions = scan_switching
        res_sent = tools.whatsapp_action("8073380425", "hi", send=True)
        assert "sent: hi" in res_sent.lower(), f"Expected sent confirmation, got: {res_sent}"
        assert ("uri", "whatsapp://send?phone=918073380425") in sent_actions
        assert ("click", 750, 760) in sent_actions  # Focused composer explicitly
        assert ("type", "hi") in sent_actions
        assert ("click", 1150, 760) in sent_actions  # Clicked UIA Send icon explicitly

        assert "whatsapp_action" in {fn.__name__ for fn in tools.ALL_TOOLS}
        assert "verify_active_screen" in {fn.__name__ for fn in tools.ALL_TOOLS}
        assert "whatsapp_action" in brain.BASE_SYSTEM_INSTRUCTION
    finally:
        tools._ensure_whatsapp_window = orig_ensure
        tools._resolve_target_window = orig_resolve
        tools._scan_whatsapp_regions = orig_scan
        tools._click_screen_point = orig_click
        tools._focus_window = orig_focus
        tools._send_unicode_text = orig_type
        tools._send_key_combo = orig_combo
        tools._press_virtual_key = orig_vk
        if orig_startfile is not None:
            os.startfile = orig_startfile

    print("PASS: test_whatsapp_action_aborts_on_wrong_group_and_sends_when_verified")


if __name__ == "__main__":
    test_phone_and_recipient_matching()
    test_click_ui_skips_edit_search_box_and_verifies()
    test_whatsapp_action_aborts_on_wrong_group_and_sends_when_verified()
    print("ALL VERIFIED WHATSAPP & EDIT-GUARD TESTS PASSED!")
