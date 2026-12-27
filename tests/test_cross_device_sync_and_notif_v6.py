import hashlib
import json
import socket
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import hud  # noqa: E402
import lan_sync  # noqa: E402
import memory_store  # noqa: E402
import secrets_vault  # noqa: E402
import tools  # noqa: E402


def _signed_headers(token: str, method: str, path: str, body: bytes = b"", nonce: str = "") -> dict[str, str]:
    ts = str(int(time.time()))
    n = nonce or f"n_{int(time.time() * 1e6)}_{hashlib.sha256(path.encode()).hexdigest()[:6]}"
    sig = secrets_vault.compute_hmac_signature(token, ts, n, method, path, body)
    return {
        "X-Jarvis-Timestamp": ts,
        "X-Jarvis-Nonce": n,
        "X-Jarvis-Signature": sig,
    }


def test_tls_hmac_replay_and_qr_pairing() -> None:
    orig_prefs = secrets_vault._CUSTOM_PREFS_PATH
    with tempfile.TemporaryDirectory() as tmpdir:
        prefs_path = Path(tmpdir) / "s2_prefs.json"
        secrets_vault.set_vault_prefs_path(prefs_path)
        token = secrets_vault.get_or_create_sync_token()
        cert1, key1, fp1 = secrets_vault.get_or_create_lan_tls_material()
        cert2, key2, fp2 = secrets_vault.get_or_create_lan_tls_material()
        assert cert1 == cert2 and key1 == key2 and fp1 == fp2 and len(fp1) == 64
        assert "BEGIN PRIVATE KEY" not in prefs_path.read_text(encoding="utf-8")

        pair_events: list[dict] = []
        srv = lan_sync.LanSyncServer(
            on_command=lambda c: f"Ran {c}",
            on_keep_awake=lambda a, d, s: (True, "Awake"),
            get_keep_awake=lambda: False,
            get_notes=lambda: "",
            set_notes=lambda t, m: t,
            get_wake_words=lambda: ["jarvis"],
            set_wake_words=lambda w: ["jarvis"],
            on_pair_request=pair_events.append,
            port=0,
            discovery_port=0,
            use_tls=True,
        )
        ok, msg = srv.start()
        assert ok, msg
        base = f"https://127.0.0.1:{srv.port}"
        ssl_ctx = ssl._create_unverified_context()

        try:
            # 1) Verify presented TLS cert SHA-256 fingerprint matches vault fingerprint
            with socket.create_connection(("127.0.0.1", srv.port), timeout=2.0) as tcp:
                with ssl_ctx.wrap_socket(tcp, server_hostname="localhost") as tls_sock:
                    der = tls_sock.getpeercert(binary_form=True)
                    assert hashlib.sha256(der).hexdigest() == fp1

            # 2) Replay protection + tamper detection
            fixed_nonce = "replay_nonce_123456"
            h_ok = _signed_headers(token, "GET", "/api/ping", b"", nonce=fixed_nonce)
            res = json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}/api/ping", headers=h_ok), context=ssl_ctx).read())
            assert res["ok"] is True

            # Reusing same nonce must return 401
            try:
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/ping", headers=h_ok), context=ssl_ctx)
                raise AssertionError("Replayed nonce accepted!")
            except urllib.error.HTTPError as e:
                assert e.code == 401

            # Tampered body against valid signature must return 401
            body_real = json.dumps({"command": "open notepad"}).encode("utf-8")
            body_tamper = json.dumps({"command": "shutdown"}).encode("utf-8")
            h_tamp = _signed_headers(token, "POST", "/api/command", body_real)
            h_tamp["Content-Type"] = "application/json"
            try:
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/command", data=body_tamper, headers=h_tamp, method="POST"), context=ssl_ctx)
                raise AssertionError("Tampered payload accepted!")
            except urllib.error.HTTPError as e:
                assert e.code == 401

            # 3) UDP Discovery Probe (must return cert_sha256 + port, NEVER pairing token)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as usock:
                usock.settimeout(2.0)
                usock.sendto(b"JARVIS_DISCOVER_V1:probexyz", ("127.0.0.1", srv.discovery_port))
                raw_pkt, _ = usock.recvfrom(2048)
                disc = json.loads(raw_pkt.decode("utf-8"))
                assert disc["service"] == "jarvis_sync"
                assert disc["port"] == srv.port and disc["cert_sha256"] == fp1
                assert disc["nonce"] == "probexyz"
                assert "token" not in disc

            # 4) QR pairing URI + PNG QR generation
            info = srv.get_info(include_qr=True)
            assert info["qr_data_uri"].startswith("data:image/png;base64,")
            parsed_q = urllib.parse.parse_qs(urllib.parse.urlsplit(info["pair_uri"]).query)
            assert parsed_q["fp"][0] == fp1 and parsed_q["token"][0] == token

            # 5) 1-Click Auto-Pair Request -> HUD Approval -> Token delivery over TLS
            pair_req_body = json.dumps({"device_name": "Pixel-8", "nonce": "pairnonce_9999"}).encode("utf-8")
            pr = json.loads(
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"{base}/api/pair/request",
                        data=pair_req_body,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    ),
                    context=ssl_ctx,
                ).read()
            )
            assert pr["ok"] is True and len(pr["verify_code"]) == 6 and len(pair_events) == 1
            st_pending = json.loads(
                urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/pair/status?request_id={pr['request_id']}&nonce=pairnonce_9999"),
                    context=ssl_ctx,
                ).read()
            )
            assert st_pending["approved"] is False and "token" not in st_pending

            ok_app, _ = srv.approve_pair_request(pr["request_id"])
            assert ok_app is True
            st_ok = json.loads(
                urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/pair/status?request_id={pr['request_id']}&nonce=pairnonce_9999"),
                    context=ssl_ctx,
                ).read()
            )
            assert st_ok["approved"] is True and st_ok["token"] == token and st_ok["cert_sha256"] == fp1
            print("PASS: test_tls_hmac_replay_and_qr_pairing")
        finally:
            srv.stop()
            secrets_vault.set_vault_prefs_path(orig_prefs)


def test_bidirectional_memory_timers_and_tts_relay() -> None:
    orig_prefs = secrets_vault._CUSTOM_PREFS_PATH
    orig_mem = memory_store.get_memory_path()
    with tempfile.TemporaryDirectory() as tmpdir:
        secrets_vault.set_vault_prefs_path(Path(tmpdir) / "sync2.json")
        memory_store.set_memory_path(Path(tmpdir) / "mem2.json")
        token = secrets_vault.get_or_create_sync_token()
        memory_store.remember_item("contact", "Mom", "8073380425")
        tts_calls: list[tuple[str, str, str]] = []

        def fake_tts(text: str, voice_profile: str, emotion: str) -> bytes:
            tts_calls.append((text, voice_profile, emotion))
            return b"ID3-MOCK-MP3-AUDIO-BYTES"

        srv = lan_sync.LanSyncServer(
            on_command=lambda c: c,
            on_keep_awake=lambda a, d, s: (False, "Off"),
            get_keep_awake=lambda: False,
            get_notes=lambda: "",
            set_notes=lambda t, m: t,
            get_wake_words=lambda: ["jarvis"],
            set_wake_words=lambda w: ["jarvis"],
            get_memory=memory_store.list_memory_entries,
            merge_memory=memory_store.merge_memory_entries,
            get_timers=tools.list_active_timers,
            set_timer=tools.set_timer_or_reminder,
            cancel_timer=tools.cancel_active_timer,
            synthesize_tts_mp3=fake_tts,
            port=0,
            discovery_port=0,
            use_tls=True,
        )
        ok, msg = srv.start()
        assert ok, msg
        base = f"https://127.0.0.1:{srv.port}"
        ssl_ctx = ssl._create_unverified_context()

        try:
            # 1) Memory sync merges phone items + preserves laptop items
            mem_body = json.dumps({
                "entries": [
                    {"kind": "contact", "label": "Rohit", "value": "+919876543210"},
                    {"kind": "fact", "label": "Favorite drink is masala chai", "value": ""},
                ]
            }).encode("utf-8")
            hdrs = _signed_headers(token, "POST", "/api/memory", mem_body)
            hdrs["Content-Type"] = "application/json"
            mem_res = json.loads(
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/memory", data=mem_body, headers=hdrs, method="POST"), context=ssl_ctx).read()
            )
            labels = {e["label"] for e in mem_res["entries"]}
            assert "Mom" in labels and "Rohit" in labels and "Favorite drink is masala chai" in labels

            # 2) Timer sync create + list + cancel
            t_set = json.dumps({"action": "set", "minutes": 0.5, "label": "Phone Sync Timer"}).encode("utf-8")
            th = _signed_headers(token, "POST", "/api/timers", t_set)
            th["Content-Type"] = "application/json"
            t_res = json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}/api/timers", data=t_set, headers=th, method="POST"), context=ssl_ctx).read())
            matching = [t for t in t_res["timers"] if t["label"] == "Phone Sync Timer"]
            assert len(matching) == 1
            t_cancel = json.dumps({"action": "cancel", "timer_id": matching[0]["id"]}).encode("utf-8")
            ch = _signed_headers(token, "POST", "/api/timers", t_cancel)
            ch["Content-Type"] = "application/json"
            c_res = json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}/api/timers", data=t_cancel, headers=ch, method="POST"), context=ssl_ctx).read())
            assert not [t for t in c_res["timers"] if t["label"] == "Phone Sync Timer"]

            # 3) Neural TTS audio relay endpoint
            tts_body = json.dumps({"text": "Hey macha!", "voice_profile": "teen_girl", "emotion": "happy"}).encode("utf-8")
            ttsh = _signed_headers(token, "POST", "/api/tts", tts_body)
            ttsh["Content-Type"] = "application/json"
            mp3_bytes = urllib.request.urlopen(urllib.request.Request(f"{base}/api/tts", data=tts_body, headers=ttsh, method="POST"), context=ssl_ctx).read()
            assert mp3_bytes == b"ID3-MOCK-MP3-AUDIO-BYTES"
            assert tts_calls == [("Hey macha!", "teen_girl", "happy")]
            print("PASS: test_bidirectional_memory_timers_and_tts_relay")
        finally:
            srv.stop()
            memory_store.set_memory_path(orig_mem)
            secrets_vault.set_vault_prefs_path(orig_prefs)


def test_hud_and_android_section2_wiring() -> None:
    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    assert "lan-sync-qr" in html and "lan-pair-requests" in html
    assert "approve_pair_request" in js and "deny_pair_request" in js

    h = hud.JarvisHUD(
        on_text_command=lambda _: None,
        on_trigger_listen=lambda: False,
        on_toggle_mic=lambda: (True, True),
        on_approve_pair=lambda req_id: (True, {"enabled": True, "pending_pairs": []}, "Approved"),
        on_deny_pair=lambda req_id: (True, {"enabled": True, "pending_pairs": []}, "Denied"),
    )
    assert h._handle_approve_pair_request("abc")["ok"] is True

    android_src = ROOT / "JarvisAndroid" / "app" / "src" / "main"
    manifest = (android_src / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'usesCleartextTraffic="false"' in manifest
    assert 'android:scheme="jarvis"' in manifest and 'android:host="pair"' in manifest
    assert "BIND_NOTIFICATION_LISTENER_SERVICE" in manifest and "CHANGE_WIFI_MULTICAST_STATE" in manifest

    notif_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisNotificationService.java").read_text(encoding="utf-8")
    assert "NotificationListenerService" in notif_java and "RemoteInput" in notif_java
    ntts_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisNeuralTts.java").read_text(encoding="utf-8")
    assert "synthesizeViaEdgeWss" in ntts_java and "synthesizeViaLaptop" in ntts_java and "generateSecMsGecV2" in ntts_java
    tools_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "DeviceTools.java").read_text(encoding="utf-8")
    assert "discoverLaptopsOnLan" in tools_java and "HmacSHA256" in tools_java and "mergeMemoryEntriesJson" in tools_java
    brain_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "JarvisBrain.java").read_text(encoding="utf-8")
    for tname in ("read_notifications", "reply_notification", "clear_notifications", "open_notification_access"):
        assert tname in brain_java, f"Missing tool declaration {tname}"
    main_java = (android_src / "java" / "com" / "jarvis" / "mobile" / "MainActivity.java").read_text(encoding="utf-8")
    assert "startAutoDiscoverAndPair" in main_java and "handlePairDeepLink" in main_java and "JarvisNeuralTts" in main_java
    print("PASS: test_hud_and_android_section2_wiring")


if __name__ == "__main__":
    test_tls_hmac_replay_and_qr_pairing()
    test_bidirectional_memory_timers_and_tts_relay()
    test_hud_and_android_section2_wiring()
    print("ALL SECTION-2 CROSS-DEVICE SYNC, NOTIFICATIONS & NEURAL VOICE TESTS PASSED!")
