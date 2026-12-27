import base64
import json
from pathlib import Path
import ssl
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import lan_sync  # noqa: E402
import secrets_vault  # noqa: E402
import tools  # noqa: E402


def _signed_request(
    base_url: str,
    path: str,
    method: str,
    token: str,
    payload: dict | None = None,
) -> tuple[int, bytes, dict]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    ts = str(int(time.time()))
    nonce = secrets_vault.secrets.token_hex(8)
    sig = secrets_vault.compute_hmac_signature(token, ts, nonce, method, path, body)
    headers = {
        "X-Jarvis-Timestamp": ts,
        "X-Jarvis-Nonce": nonce,
        "X-Jarvis-Signature": sig,
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=(body if payload is not None else None),
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
        return resp.status, resp.read(), dict(resp.headers)


def test_bidirectional_phone_bridge_clipboard_and_files() -> None:
    orig_prefs = secrets_vault.get_vault_prefs_path()
    orig_bridge = tools._LAN_SYNC_BRIDGE
    orig_clip = tools._read_windows_clipboard()[1]
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            secrets_vault.set_vault_prefs_path(tmp / "prefs.json")
            tok = secrets_vault.get_or_create_sync_token()

            dropped_dir = tmp / "drops"
            dropped_dir.mkdir()

            def _save_drop(name: str, data: bytes) -> Path:
                dest = dropped_dir / Path(name).name
                dest.write_bytes(data)
                return dest

            clip_box = {"text": "Initial Laptop Copy"}
            phone_clip_box = {"text": "Copied From Pixel"}

            srv = lan_sync.LanSyncServer(
                on_command=lambda c: f"Ran {c}",
                on_keep_awake=lambda a, _d, _s: (a == "on", "ok"),
                get_keep_awake=lambda: False,
                get_notes=lambda: "",
                set_notes=lambda t, _m="replace": t,
                get_wake_words=lambda: ["jarvis"],
                set_wake_words=lambda _r: ["jarvis"],
                get_clipboard=lambda: clip_box["text"],
                set_clipboard=lambda t, _p=False: clip_box.__setitem__("text", t) or "Copied",
                save_dropped_file=_save_drop,
                resolve_shared_file=tools.resolve_sharable_file,
                port=0,
                discovery_port=None,
                use_tls=True,
            )
            ok, msg = srv.start()
            assert ok, msg
            tools.set_lan_sync_bridge(srv)
            base_url = f"https://127.0.0.1:{srv.port}"

            # 1. Phone pushes state & notifications (with OTP) + clipboard exchange
            st_code, _, _ = _signed_request(
                base_url,
                "/api/phone/state",
                "POST",
                tok,
                {
                    "device_name": "Pixel 9 Test",
                    "battery_percent": 84,
                    "charging": True,
                    "notifications": [
                        {"app_name": "Messages", "title": "Bank", "text": "Your OTP is 492817", "otp": "492817"}
                    ],
                },
            )
            assert st_code == 200
            info = srv.get_info(include_qr=False)
            assert info["phone_connected"] is True and info["phone_device"] == "Pixel 9 Test"
            assert info["phone_battery"] == 84

            # GET/POST /api/clipboard over TLS+HMAC
            c_code, c_raw, _ = _signed_request(base_url, "/api/clipboard", "GET", tok)
            assert c_code == 200 and json.loads(c_raw)["text"] == "Initial Laptop Copy"
            _signed_request(base_url, "/api/clipboard", "POST", tok, {"text": "Link from Phone", "paste": False})
            assert clip_box["text"] == "Link from Phone"

            # 2. Phone->Laptop quick file drop
            sample_payload = b"%PDF-1.4 sample receipt bytes 12345"
            f_code, f_raw, _ = _signed_request(
                base_url,
                "/api/files",
                "POST",
                tok,
                {"filename": "../../evil_path/Receipt.pdf", "data_base64": base64.b64encode(sample_payload).decode("ascii")},
            )
            assert f_code == 200
            f_json = json.loads(f_raw)
            assert f_json["filename"] == "Receipt.pdf"
            assert (dropped_dir / "Receipt.pdf").read_bytes() == sample_payload

            # 3. Simulated Android reverse bridge long-poll handles ring, notifications, clipboard & file fetch
            stop_poll = threading.Event()
            downloaded_from_laptop: dict[str, bytes] = {}

            def _phone_poll_worker() -> None:
                while not stop_poll.is_set():
                    try:
                        p_code, p_raw, _ = _signed_request(
                            base_url,
                            "/api/phone/poll?device=Pixel+9+Test&wait=4",
                            "GET",
                            tok,
                        )
                        if p_code != 200:
                            continue
                        for cmd in json.loads(p_raw).get("commands", []):
                            cid = cmd["id"]
                            act = cmd["action"]
                            params = cmd.get("params", {})
                            ok_r = True
                            msg_r = "Done"
                            data_r = {}
                            if act == "ring_phone":
                                msg_r = f"Ringing aloud for {params.get('duration_seconds', 12)}s"
                            elif act == "get_status":
                                msg_r = "Pixel 9 Test: 84%"
                            elif act == "read_notifications":
                                msg_r = "1. [Messages] Bank: Your OTP is 492817 (OTP: 492817)"
                            elif act == "reply_notification":
                                msg_r = f"Sent reply to {params.get('target')}: {params.get('message')}"
                            elif act == "set_clipboard":
                                phone_clip_box["text"] = params.get("text", "")
                                msg_r = "Copied to phone clipboard"
                            elif act == "get_clipboard":
                                data_r["text"] = phone_clip_box["text"]
                                msg_r = "Fetched"
                            elif act == "fetch_file":
                                fid = params["id"]
                                _dc, dl_bytes, dl_hdrs = _signed_request(
                                    base_url, f"/api/files?id={fid}", "GET", tok
                                )
                                downloaded_from_laptop[params["filename"]] = dl_bytes
                                msg_r = f"Downloaded {params['filename']} ({len(dl_bytes)} bytes)"
                            _signed_request(
                                base_url,
                                "/api/phone/result",
                                "POST",
                                tok,
                                {"command_id": cid, "ok": ok_r, "message": msg_r, "data": data_r},
                            )
                    except Exception:
                        time.sleep(0.05)

            worker = threading.Thread(target=_phone_poll_worker, daemon=True)
            worker.start()

            try:
                assert "492817" in tools.read_phone_notifications("otp")
                assert "84%" in tools.check_phone_status()
                assert "Ringing" in tools.ring_my_phone("ring", 10)
                assert "Sent reply to Mom: On my way" in tools.reply_phone_notification("Mom", "On my way")

                tools.sync_phone_clipboard("push", "Laptop -> Phone Snippet")
                assert phone_clip_box["text"] == "Laptop -> Phone Snippet"
                phone_clip_box["text"] = "Phone -> Laptop Code 9988"
                pull_res = tools.sync_phone_clipboard("pull")
                assert "Phone -> Laptop Code 9988" in pull_res
                assert tools._read_windows_clipboard()[1] == "Phone -> Laptop Code 9988"

                # Laptop -> Phone file transfer + security block on secrets
                share_src = tmp / "NotesToPhone.txt"
                share_src.write_bytes(b"Hello Android from Laptop TLS File Drop!")
                drop_msg = tools.send_file_to_phone(str(share_src))
                assert "Downloaded NotesToPhone.txt" in drop_msg
                assert downloaded_from_laptop.get("NotesToPhone.txt") == b"Hello Android from Laptop TLS File Drop!"

                secret_env = tmp / ".env"
                secret_env.write_text("GEMINI_API_KEY=secret", encoding="utf-8")
                assert tools.resolve_sharable_file(str(secret_env)) is None
                assert "Couldn't find a sharable" in tools.send_file_to_phone(str(secret_env))

                # Ensure stop() wakes up parked long-poll fast (< 1.5s)
                t0 = time.monotonic()
                stop_poll.set()
                srv.stop()
                dt = time.monotonic() - t0
                assert dt < 2.0, f"Server stop blocked on long-poll: {dt:.2f}s"
            finally:
                stop_poll.set()
                srv.stop()

        print("PASS: test_bidirectional_phone_bridge_clipboard_and_files")
    finally:
        tools.set_lan_sync_bridge(orig_bridge)
        secrets_vault.set_vault_prefs_path(orig_prefs)
        if orig_clip:
            tools._write_windows_clipboard(orig_clip)


def test_section2_tools_hud_and_android_wiring() -> None:
    tool_names = {getattr(fn, "__name__", "") for fn in tools.ALL_TOOLS}
    for req in (
        "check_phone_status",
        "read_phone_notifications",
        "reply_phone_notification",
        "ring_my_phone",
        "sync_phone_clipboard",
        "send_file_to_phone",
    ):
        assert req in tool_names, f"Missing tool: {req}"

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    for tok in ("lan-phone-status", "btn-push-clip-phone", "btn-ring-phone"):
        assert tok in html and tok in js, f"Missing HUD token: {tok}"

    android_root = ROOT / "JarvisAndroid" / "app" / "src" / "main"
    manifest = (android_root / "AndroidManifest.xml").read_text(encoding="utf-8")
    gradle = (ROOT / "JarvisAndroid" / "app" / "build.gradle").read_text(encoding="utf-8")
    layout = (android_root / "res" / "layout" / "activity_main.xml").read_text(encoding="utf-8")
    main_act = (android_root / "java" / "com" / "jarvis" / "mobile" / "MainActivity.java").read_text(encoding="utf-8")
    dev_tools = (android_root / "java" / "com" / "jarvis" / "mobile" / "DeviceTools.java").read_text(encoding="utf-8")
    bg_svc = (android_root / "java" / "com" / "jarvis" / "mobile" / "JarvisBackgroundService.java").read_text(encoding="utf-8")
    qr_act = android_root / "java" / "com" / "jarvis" / "mobile" / "QrScannerActivity.java"

    assert qr_act.is_file()
    assert "com.google.zxing:core" in gradle
    assert "android.permission.CAMERA" in manifest and "QrScannerActivity" in manifest
    for tok in ("btn_drawer_scan_qr", "btn_drawer_sync_clip", "btn_drawer_send_file"):
        assert tok in layout and tok in main_act, f"Missing Android token: {tok}"
    for tok in ("ringPhoneAloud", "uploadFileUriToLaptop", "downloadSharedFileFromLaptop", "pollAndHandlePhoneCommands"):
        assert tok in dev_tools, f"Missing DeviceTools helper: {tok}"
    assert "startPhoneBridgeLoop" in bg_svc
    print("PASS: test_section2_tools_hud_and_android_wiring")


if __name__ == "__main__":
    test_bidirectional_phone_bridge_clipboard_and_files()
    test_section2_tools_hud_and_android_wiring()
    print("ALL SECTION-2 BIDIRECTIONAL BRIDGE & QR SCANNER TESTS PASSED!")
