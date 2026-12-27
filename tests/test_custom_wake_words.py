import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brain as brain_mod  # noqa: E402
from hud import HudBridgeApi, JarvisHUD  # noqa: E402
import voice as voice_mod  # noqa: E402
from main import JarvisApplication  # noqa: E402


def test_wake_parsing_matching_and_persistence() -> None:
    orig_prefs = voice_mod.VOICE_PREFS_PATH
    orig_words = voice_mod.get_wake_keywords()
    try:
        with tempfile.TemporaryDirectory() as td:
            voice_mod.VOICE_PREFS_PATH = Path(td) / "jarvis_prefs.json"
            assert voice_mod.parse_wake_keywords("") == ["jarvis"]
            assert voice_mod.parse_wake_keywords("jarvis, Rimaru\nFriday , rimaru") == [
                "jarvis",
                "rimaru",
                "friday",
            ]

            saved = voice_mod.set_wake_keywords("jarvis, rimaru")
            assert saved == ["jarvis", "rimaru"]
            assert voice_mod.load_wake_keywords() == ["jarvis", "rimaru"]

            # Exact built-in + custom matches
            assert voice_mod.extract_wake_command("Jarvis open chrome") == (True, "open chrome")
            assert voice_mod.extract_wake_command("Rimaru open chrome") == (True, "open chrome")
            assert voice_mod.extract_wake_command("hey rimaru what is time") == (True, "what is time")
            assert voice_mod.extract_wake_command("rimaru") == (True, "")

            # Google STT phonetic & 2-word split variations of 'rimaru'
            assert voice_mod.extract_wake_command("Rimuru open youtube") == (True, "open youtube")
            assert voice_mod.extract_wake_command("reemaru play song") == (True, "play song")
            assert voice_mod.extract_wake_command("ri maru open notepad") == (True, "open notepad")
            assert voice_mod.extract_wake_command("Ri Maru") == (True, "")

            # Must not false-trigger on similar unrelated words
            assert voice_mod.extract_wake_command("camera open please") == (False, "")
            assert voice_mod.extract_wake_command("remove this file") == (False, "")
            assert voice_mod.extract_wake_command("tomorrow morning alarm") == (False, "")

            # Reverting to just 'jarvis' stops 'rimaru' immediately
            voice_mod.set_wake_keywords("jarvis")
            assert voice_mod.extract_wake_command("Rimaru open chrome") == (False, "")
            assert voice_mod.extract_wake_command("Jarvis open chrome") == (True, "open chrome")
    finally:
        voice_mod.VOICE_PREFS_PATH = orig_prefs
        voice_mod._apply_wake_keywords(orig_words)

    print("PASS: test_wake_parsing_matching_and_persistence")


def test_ui_hud_and_brain_alias_wiring() -> None:
    index_html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    style_css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
    app_js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")

    assert 'id="wake-words-input"' in index_html
    assert 'id="btn-save-wake-words"' in index_html
    assert ".drawer-text-input" in style_css
    assert "function setWakeWords(" in app_js
    assert "saveWakeWordsBtn" in app_js
    assert "set_wake_words" in app_js

    updated_calls: list[str] = []

    def on_update(raw: str):
        updated_calls.append(raw)
        words = voice_mod.parse_wake_keywords(raw)
        return True, words, f"Wake keywords updated: {', '.join(words)}"

    hud = JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
        wake_words=["jarvis"],
        on_update_wake_words=on_update,
    )
    bridge = HudBridgeApi(hud)
    res = bridge.set_wake_words("jarvis, rimaru")
    assert res["ok"] is True
    assert res["wake_words"] == ["jarvis", "rimaru"]
    assert updated_calls == ["jarvis, rimaru"]
    assert hud.get_snapshot()["wake_words"] == ["jarvis", "rimaru"]

    b = object.__new__(brain_mod.JarvisBrain)
    b._persona_id = "desi_friend"
    b._voice_profile = "teen_girl"
    b._wake_aliases = ["jarvis", "rimaru"]
    b._lock = __import__("threading").RLock()
    b._chat = None
    b._client = None
    inst = b._build_system_instruction()
    assert "rimaru" in inst.lower(), "Custom wake alias missing from brain system instruction"

    # Also verify JarvisApplication._update_wake_words signature exists cleanly
    assert hasattr(JarvisApplication, "_update_wake_words")
    print("PASS: test_ui_hud_and_brain_alias_wiring")


if __name__ == "__main__":
    test_wake_parsing_matching_and_persistence()
    test_ui_hud_and_brain_alias_wiring()
    print("ALL CUSTOM WAKE WORD TESTS PASSED!")
