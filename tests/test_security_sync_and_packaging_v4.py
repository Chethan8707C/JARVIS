import json
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app_paths  # noqa: E402
import hud  # noqa: E402
import lan_sync  # noqa: E402
import secrets_vault  # noqa: E402
import tools  # noqa: E402


def test_dpapi_vault_and_masking() -> None:
    orig_prefs = secrets_vault._CUSTOM_PREFS_PATH
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_prefs = Path(tmpdir) / "vault_prefs.json"
        secrets_vault.set_vault_prefs_path(tmp_prefs)
        try:
            secret = "DEMO_GEMINI_KEY_987654321_XYZ"
            enc = secrets_vault.dpapi_encrypt_text(secret)
            assert enc.startswith("dpapi:"), f"Expected dpapi prefix, got {enc}"
            assert secret not in enc
            assert secrets_vault.dpapi_decrypt_text(enc) == secret

            ok, _msg = secrets_vault.save_gemini_api_key(secret)
            assert ok is True
            raw_json = tmp_prefs.read_text(encoding="utf-8")
            assert secret not in raw_json, "Plaintext API key leaked into prefs JSON!"
            assert "gemini_api_key_enc" in json.loads(raw_json)
            assert secrets_vault.get_gemini_api_key(Path(tmpdir) / "missing.env") == secret

            masked = secrets_vault.mask_secret(secret)
            assert masked.startswith("DEMO") and masked.endswith("_XYZ") and "•" in masked

            tok1 = secrets_vault.get_or_create_sync_token()
            assert len(tok1) == 8 and tok1 == secrets_vault.get_or_create_sync_token()
            tok2 = secrets_vault.regenerate_sync_token()
            assert len(tok2) == 8 and tok2 != tok1
            assert tok2 not in tmp_prefs.read_text(encoding="utf-8"), "Plaintext sync token leaked!"
            print("PASS: test_dpapi_vault_and_masking")
        finally:
            secrets_vault.set_vault_prefs_path(orig_prefs)
            secrets_vault.os.environ.pop("GEMINI_API_KEY", None)


def test_timers_and_notes_helpers() -> None:
    timer_updates: list[list[dict]] = []
    tools.set_timer_list_listener(timer_updates.append)
    try:
        res = tools.set_timer_or_reminder(0.4, "Chai Ready")
        assert "Chai Ready" in res
        active = tools.list_active_timers()
        chai = [t for t in active if t["label"] == "Chai Ready"]
        assert len(chai) == 1 and chai[0]["remaining_seconds"] > 0
        c_msg = tools.cancel_active_timer(chai[0]["id"])
        assert "Cancelled 1 timer" in c_msg
        assert not [t for t in tools.list_active_timers() if t["label"] == "Chai Ready"]
        assert len(timer_updates) >= 2
    finally:
        tools.set_timer_list_listener(None)

    # Test save_notes_text merge without altering real Documents notes permanently
    orig_notes_path_fn = tools._notes_file_path
    with tempfile.TemporaryDirectory() as tmpdir:
        test_notes_file = Path(tmpdir) / "jarvis_notes.txt"
        tools._notes_file_path = lambda: test_notes_file  # type: ignore[assignment]
        try:
            tools.save_notes_text("Buy milk\nCall Mom", mode="replace")
            merged = tools.save_notes_text("Call Mom\nFinish Jarvis", mode="merge")
            lines = [ln.strip() for ln in merged.splitlines() if ln.strip()]
            assert lines == ["Buy milk", "Call Mom", "Finish Jarvis"], f"Unexpected merge: {lines}"
            assert tools.get_notes_text().strip() == "Buy milk\nCall Mom\nFinish Jarvis"
        finally:
            tools._notes_file_path = orig_notes_path_fn  # type: ignore[assignment]
    print("PASS: test_timers_and_notes_helpers")


def test_authenticated_lan_sync() -> None:
    orig_prefs = secrets_vault._CUSTOM_PREFS_PATH
    with tempfile.TemporaryDirectory() as tmpdir:
        secrets_vault.set_vault_prefs_path(Path(tmpdir) / "sync_prefs.json")
        token = secrets_vault.get_or_create_sync_token()

        received_cmds: list[str] = []
        awake_state = [False]
        notes_buf = ["[10 AM] First note"]
        wake_list = ["jarvis", "rimaru"]

        def _cmd(c: str) -> str:
            received_cmds.append(c)
            return f"Ran: {c}"

        def _awake(act: str, dur: int, scr: bool):
            awake_state[0] = (act.lower() != "off")
            return awake_state[0], f"Awake={awake_state[0]}"

        def _set_notes(txt: str, mode: str) -> str:
            if mode == "merge":
                notes_buf[0] = (notes_buf[0] + "\n" + txt).strip()
            else:
                notes_buf[0] = txt
            return notes_buf[0]

        def _set_wake(raw: str) -> list[str]:
            nonlocal wake_list
            wake_list = [w.strip() for w in raw.split(",") if w.strip()]
            return wake_list

        srv = lan_sync.LanSyncServer(
            on_command=_cmd,
            on_keep_awake=_awake,
            get_keep_awake=lambda: awake_state[0],
            get_notes=lambda: notes_buf[0],
            set_notes=_set_notes,
            get_wake_words=lambda: wake_list,
            set_wake_words=_set_wake,
            port=0,
            discovery_port=0,
        )
        ok, msg = srv.start()
        assert ok is True, msg
        base = f"https://127.0.0.1:{srv.port}"
        ssl_ctx = ssl._create_unverified_context()

        def _signed_headers(method: str, path: str, body: bytes = b"", nonce: str = "") -> dict[str, str]:
            ts = str(int(time.time()))
            n = nonce or f"nonce_{method}_{int(time.time() * 1e6)}"
            sig = secrets_vault.compute_hmac_signature(token, ts, n, method, path, body)
            return {
                "X-Jarvis-Timestamp": ts,
                "X-Jarvis-Nonce": n,
                "X-Jarvis-Signature": sig,
            }

        try:
            # 1) Reject unauthenticated and raw-token (unsigned) requests
            try:
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/ping"), timeout=2.0, context=ssl_ctx)
                raise AssertionError("Unauthenticated LAN sync request succeeded unexpectedly!")
            except urllib.error.HTTPError as err:
                assert err.code == 401
            try:
                urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/ping", headers={"X-Jarvis-Token": token}),
                    timeout=2.0,
                    context=ssl_ctx,
                )
                raise AssertionError("Raw unsigned X-Jarvis-Token header should be rejected!")
            except urllib.error.HTTPError as err:
                assert err.code == 401

            # 2) Valid HMAC-signed TLS ping
            req = urllib.request.Request(f"{base}/api/ping", headers=_signed_headers("GET", "/api/ping"))
            ping = json.loads(urllib.request.urlopen(req, timeout=2.0, context=ssl_ctx).read().decode("utf-8"))
            assert ping["ok"] is True and ping["tls"] is True and ping["wake_words"] == ["jarvis", "rimaru"]

            # 3) Remote stay-awake & command via HMAC-signed TLS POST
            ka_body = json.dumps({"action": "on"}).encode("utf-8")
            ka_hdrs = _signed_headers("POST", "/api/keep_awake", ka_body)
            ka_hdrs["Content-Type"] = "application/json"
            req_ka = urllib.request.Request(f"{base}/api/keep_awake", data=ka_body, headers=ka_hdrs, method="POST")
            ka = json.loads(urllib.request.urlopen(req_ka, timeout=2.0, context=ssl_ctx).read().decode("utf-8"))
            assert ka["ok"] is True and ka["keep_awake"] is True and awake_state[0] is True

            cmd_body = json.dumps({"command": "open chrome"}).encode("utf-8")
            cmd_hdrs = _signed_headers("POST", "/api/command", cmd_body)
            cmd_hdrs["Content-Type"] = "application/json"
            req_cmd = urllib.request.Request(f"{base}/api/command", data=cmd_body, headers=cmd_hdrs, method="POST")
            cmd_res = json.loads(urllib.request.urlopen(req_cmd, timeout=2.0, context=ssl_ctx).read().decode("utf-8"))
            assert cmd_res["ok"] is True and received_cmds == ["open chrome"]

            # 4) Sync notes merge
            notes_body = json.dumps({"mode": "merge", "notes_text": "Phone note"}).encode("utf-8")
            notes_hdrs = _signed_headers("POST", "/api/notes", notes_body)
            notes_hdrs["Content-Type"] = "application/json"
            req_notes = urllib.request.Request(f"{base}/api/notes", data=notes_body, headers=notes_hdrs, method="POST")
            notes_res = json.loads(urllib.request.urlopen(req_notes, timeout=2.0, context=ssl_ctx).read().decode("utf-8"))
            assert "First note" in notes_res["notes_text"] and "Phone note" in notes_res["notes_text"]
            print("PASS: test_authenticated_lan_sync")
        finally:
            srv.stop()
            secrets_vault.set_vault_prefs_path(orig_prefs)


def test_hud_ui_packaging_and_android_parity() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    for tok in (
        "api-key-input",
        "btn-toggle-api-mask",
        "btn-save-api-key",
        "btn-lan-sync",
        "lan-sync-info",
        "tab-telemetry",
        "tab-notes",
        "timers-list",
        "notes-editor",
        "btn-save-notes",
    ):
        assert tok in html, f"Missing {tok} in ui/index.html"
        assert tok in js, f"Missing {tok} in ui/app.js"

    h = hud.JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
        api_key_masked="DEMO••••_XYZ",
        timers=[{"id": "t1", "label": "Demo", "remaining_seconds": 30}],
        notes_text="Test Note",
        lan_sync={"enabled": True, "ip": "192.168.1.50", "port": 49272, "token": "ABCD1234"},
    )
    snap = hud.HudBridgeApi(h).get_initial_state()
    assert snap["api_key_masked"] == "DEMO••••_XYZ"
    assert snap["lan_sync"]["port"] == 49272
    assert len(snap["timers"]) == 1

    # Packaging & Android Section 4 artifacts check
    for rel in ("packaging/jarvis.spec", "packaging/jarvis_installer.iss", "packaging/build_installer.ps1", ".gitignore"):
        assert (ROOT / rel).is_file(), f"Missing packaging artifact {rel}"
    assert app_paths.resource_path("ui", "index.html").is_file()

    android_root = ROOT / "JarvisAndroid"
    assert (android_root / "jarvis-release.jks").is_file()
    assert (android_root / "keystore.properties").is_file()
    gradle = (android_root / "app" / "build.gradle").read_text(encoding="utf-8")
    assert "signingConfigs.release" in gradle and "versionCode 18" in gradle
    manifest = (android_root / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'usesCleartextTraffic="false"' in manifest
    sec_java = (android_root / "app" / "src" / "main" / "java" / "com" / "jarvis" / "mobile" / "SecurePrefs.java").read_text(encoding="utf-8")
    assert "AndroidKeyStore" in sec_java and "AES/GCM/NoPadding" in sec_java
    brain_java = (android_root / "app" / "src" / "main" / "java" / "com" / "jarvis" / "mobile" / "JarvisBrain.java").read_text(encoding="utf-8")
    assert '"sync_with_laptop"' in brain_java
    print("PASS: test_hud_ui_packaging_and_android_parity")


if __name__ == "__main__":
    test_dpapi_vault_and_masking()
    test_timers_and_notes_helpers()
    test_authenticated_lan_sync()
    test_hud_ui_packaging_and_android_parity()
    print("ALL SECTION-4 SECURITY, SYNC & PACKAGING TESTS PASSED!")
