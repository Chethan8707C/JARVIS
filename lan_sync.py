"""Token-authenticated TLS + HMAC Local Wi-Fi Sync server with UDP/mDNS discovery and QR pairing."""

from __future__ import annotations

import base64
from collections import OrderedDict
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import struct
import tempfile
import threading
import time
from typing import Any, Callable
import urllib.parse

from secrets_vault import (
    compute_hmac_signature,
    get_or_create_lan_tls_material,
    get_or_create_sync_token,
)

DEFAULT_SYNC_PORT = 49272
DEFAULT_DISCOVERY_PORT = 49273
MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
_HMAC_MAX_SKEW_SEC = 300
_NONCE_TTL_SEC = 600
_PAIR_TTL_SEC = 120


def get_local_lan_ip() -> str:
    """Determine this laptop's primary LAN IPv4 address cleanly without external traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def build_pairing_qr_data_uri(pair_uri: str) -> str:
    """Render a compact PNG data URI QR code for the given pairing URI."""
    try:
        import qrcode  # type: ignore[import-untyped]
        from qrcode.constants import ERROR_CORRECT_M  # type: ignore[import-untyped]

        qr = qrcode.QRCode(
            version=None,
            error_correction=ERROR_CORRECT_M,
            box_size=5,
            border=2,
        )
        qr.add_data(pair_uri)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#00f0ff", back_color="#050a14")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return ""


def _encode_dns_name(name: str) -> bytes:
    parts = [p for p in name.rstrip(".").split(".") if p]
    out = bytearray()
    for p in parts:
        enc = p.encode("utf-8")[:63]
        out.append(len(enc))
        out.extend(enc)
    out.append(0)
    return bytes(out)


def _build_mdns_response(service_type: str, instance_name: str, host_fqdn: str, ip: str, port: int, cert_fp: str) -> bytes:
    """Construct a minimal mDNS A/PTR/SRV/TXT answer packet for _jarvis._tcp.local."""
    ptr_name = f"{instance_name}.{service_type}"
    txt_items = [
        f"fp={cert_fp[:16]}".encode("utf-8"),
        b"tls=1",
    ]
    txt_rdata = b"".join(bytes([len(t)]) + t for t in txt_items)
    srv_rdata = struct.pack(">HHH", 0, 0, port) + _encode_dns_name(host_fqdn)
    ip_bytes = socket.inet_aton(ip if ip and not ip.startswith("127.") else "127.0.0.1")

    def _rr(rr_name: str, rtype: int, rclass: int, ttl: int, rdata: bytes) -> bytes:
        return (
            _encode_dns_name(rr_name)
            + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata))
            + rdata
        )

    header = struct.pack(">HHHHHH", 0, 0x8400, 0, 4, 0, 0)
    answers = (
        _rr(service_type, 12, 1, 120, _encode_dns_name(ptr_name))
        + _rr(ptr_name, 33, 0x8001, 120, srv_rdata)
        + _rr(ptr_name, 16, 0x8001, 120, txt_rdata)
        + _rr(host_fqdn, 1, 0x8001, 120, ip_bytes)
    )
    return header + answers


class LanSyncServer:
    """Background HTTPS/TLS + HMAC-SHA256 JSON sync endpoint with UDP/mDNS discovery and QR pairing."""

    def __init__(
        self,
        on_command: Callable[[str], str],
        on_keep_awake: Callable[[str, int, bool], tuple[bool, str]],
        get_keep_awake: Callable[[], bool],
        get_notes: Callable[[], str],
        set_notes: Callable[[str, str], str],
        get_wake_words: Callable[[], list[str]],
        set_wake_words: Callable[[str], list[str]],
        get_memory: Callable[[], list[dict[str, str]]] | None = None,
        merge_memory: Callable[[list[dict[str, Any]]], list[dict[str, str]]] | None = None,
        get_timers: Callable[[], list[dict[str, Any]]] | None = None,
        set_timer: Callable[[float, str], str] | None = None,
        cancel_timer: Callable[[str], str] | None = None,
        synthesize_tts_mp3: Callable[[str, str, str], bytes] | None = None,
        get_clipboard: Callable[[], str] | None = None,
        set_clipboard: Callable[[str, bool], str] | None = None,
        save_dropped_file: Callable[[str, bytes], Path] | None = None,
        resolve_shared_file: Callable[[str], Path | None] | None = None,
        on_phone_state: Callable[[dict[str, Any]], None] | None = None,
        on_pair_request: Callable[[dict[str, Any]], None] | None = None,
        on_event: Callable[[str], None] | None = None,
        port: int = DEFAULT_SYNC_PORT,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        use_tls: bool = True,
    ) -> None:
        self._on_command = on_command
        self._on_keep_awake = on_keep_awake
        self._get_keep_awake = get_keep_awake
        self._get_notes = get_notes
        self._set_notes = set_notes
        self._get_wake_words = get_wake_words
        self._set_wake_words = set_wake_words
        self._get_memory = get_memory
        self._merge_memory = merge_memory
        self._get_timers = get_timers
        self._set_timer = set_timer
        self._cancel_timer = cancel_timer
        self._synthesize_tts_mp3 = synthesize_tts_mp3
        self._get_clipboard = get_clipboard
        self._set_clipboard = set_clipboard
        self._save_dropped_file = save_dropped_file
        self._resolve_shared_file = resolve_shared_file
        self._on_phone_state = on_phone_state
        self._on_pair_request = on_pair_request
        self._on_event = on_event
        self._port = port
        self._discovery_port = discovery_port
        self._use_tls = bool(use_tls)

        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._tls_tmp_dir: Path | None = None
        self._cert_sha256: str = ""

        self._disc_sock: socket.socket | None = None
        self._disc_thread: threading.Thread | None = None
        self._mdns_sock: socket.socket | None = None
        self._mdns_thread: threading.Thread | None = None
        self._stop_discovery = threading.Event()

        self._seen_nonces: OrderedDict[str, float] = OrderedDict()
        self._pending_pairs: dict[str, dict[str, Any]] = {}

        # Bidirectional Phone Bridge state
        self._phone_cond = threading.Condition()
        self._stopping_phone = False
        self._phone_state: dict[str, Any] = {
            "device_name": "",
            "battery_percent": -1,
            "charging": False,
            "notifications": [],
            "last_seen_ts": 0.0,
        }
        self._phone_cmd_queue: list[dict[str, Any]] = []
        self._phone_cmd_results: dict[str, dict[str, Any]] = {}
        self._shared_clipboard: str = ""
        self._staged_files: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._file_inbox: list[dict[str, Any]] = []

    @property
    def port(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        return self._port

    @property
    def discovery_port(self) -> int:
        if self._disc_sock is not None:
            try:
                return int(self._disc_sock.getsockname()[1])
            except OSError:
                pass
        return self._discovery_port

    @property
    def cert_sha256(self) -> str:
        if self._cert_sha256:
            return self._cert_sha256
        try:
            _c, _k, fp = get_or_create_lan_tls_material()
            self._cert_sha256 = fp
        except Exception:  # noqa: BLE001
            pass
        return self._cert_sha256

    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None

    def get_pending_pair_requests(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            stale = [k for k, v in self._pending_pairs.items() if float(v.get("expires_at", 0)) < now]
            for k in stale:
                self._pending_pairs.pop(k, None)
            return [
                {
                    "request_id": req_id,
                    "device_name": str(info.get("device_name", "Android Phone")),
                    "verify_code": str(info.get("verify_code", "")),
                    "approved": bool(info.get("approved", False)),
                }
                for req_id, info in self._pending_pairs.items()
                if not info.get("picked_up", False)
            ]

    def approve_pair_request(self, request_id: str) -> tuple[bool, str]:
        with self._lock:
            entry = self._pending_pairs.get(request_id)
            if not entry or float(entry.get("expires_at", 0)) < time.time():
                return False, "Pairing request expired."
            entry["approved"] = True
            entry["denied"] = False
            dev = str(entry.get("device_name", "Phone"))
        if self._on_event:
            self._on_event(f"Approved Wi-Fi pairing for '{dev}'.")
        return True, f"Approved pairing for '{dev}'."

    def deny_pair_request(self, request_id: str) -> tuple[bool, str]:
        with self._lock:
            entry = self._pending_pairs.pop(request_id, None)
        if not entry:
            return False, "Pairing request already closed."
        return True, f"Denied pairing from '{entry.get('device_name', 'Phone')}'."

    def get_info(self, include_qr: bool = True) -> dict[str, Any]:
        ip = get_local_lan_ip()
        host = socket.gethostname()
        tok = get_or_create_sync_token()
        fp = self.cert_sha256 if self._use_tls else ""
        pair_uri = (
            f"jarvis://pair?host={urllib.parse.quote(host)}"
            f"&ip={urllib.parse.quote(ip)}"
            f"&port={self.port}"
            f"&token={urllib.parse.quote(tok)}"
            f"&fp={urllib.parse.quote(fp)}"
            f"&tls={1 if self._use_tls else 0}"
        )
        ps = self.get_phone_status_snapshot()
        info: dict[str, Any] = {
            "enabled": self.is_running(),
            "ip": ip,
            "port": self.port,
            "token": tok,
            "host": host,
            "tls": self._use_tls,
            "cert_sha256": fp,
            "pair_uri": pair_uri,
            "pending_pairs": self.get_pending_pair_requests(),
            "phone_connected": ps["online"],
            "phone_device": ps["device_name"],
            "phone_battery": ps["battery_percent"],
        }
        if include_qr and self.is_running():
            info["qr_data_uri"] = build_pairing_qr_data_uri(pair_uri)
        else:
            info["qr_data_uri"] = ""
        return info

    def get_phone_status_snapshot(self) -> dict[str, Any]:
        """Return latest synced phone telemetry, notifications, and live online status."""
        now = time.time()
        with self._phone_cond:
            st = dict(self._phone_state)
            st["notifications"] = list(self._phone_state.get("notifications") or [])
        last_seen = float(st.get("last_seen_ts", 0.0) or 0.0)
        st["age_seconds"] = round(now - last_seen, 1) if last_seen > 0 else -1.0
        st["online"] = last_seen > 0 and (now - last_seen) <= 45.0
        return st

    def send_phone_command(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        wait_timeout: float = 8.0,
    ) -> tuple[bool, str, dict[str, Any]]:
        """Queue an encrypted command for the connected Android phone and await its result."""
        if not self.is_running():
            return False, "Phone Sync server is currently OFF. Turn ON LAN Sync in Settings first.", {}
        cmd_id = f"pcmd_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
        payload = {
            "id": cmd_id,
            "action": (action or "").strip(),
            "params": dict(params or {}),
            "created_at": time.time(),
        }
        deadline = time.monotonic() + max(0.5, min(20.0, float(wait_timeout)))
        with self._phone_cond:
            self._phone_cmd_queue.append(payload)
            if len(self._phone_cmd_queue) > 20:
                self._phone_cmd_queue = self._phone_cmd_queue[-20:]
            self._phone_cond.notify_all()

            while cmd_id not in self._phone_cmd_results:
                rem = deadline - time.monotonic()
                if rem <= 0 or self._stopping_phone:
                    break
                self._phone_cond.wait(timeout=min(0.5, rem))

            res = self._phone_cmd_results.pop(cmd_id, None)

        if res is None:
            return (
                False,
                "Phone didn't respond yet — make sure J.A.R.V.I.S. Android is paired and online on Wi-Fi.",
                {},
            )
        ok = bool(res.get("ok", True))
        msg = str(res.get("message") or ("Done on phone." if ok else "Phone action failed."))
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        return ok, msg, data

    def stage_outgoing_file(self, file_path: Path) -> tuple[str, dict[str, Any]]:
        """Expose a local non-secret file briefly on /api/files?id=... for TLS download to phone."""
        resolved = Path(file_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Not a file: {resolved}")
        fid = f"f_{secrets.token_hex(6)}"
        meta = {
            "id": fid,
            "filename": resolved.name,
            "path": str(resolved),
            "size_bytes": resolved.stat().st_size,
            "created_at": time.time(),
        }
        with self._phone_cond:
            self._staged_files[fid] = meta
            while len(self._staged_files) > 20:
                self._staged_files.popitem(last=False)
        return fid, meta

    def _record_and_check_nonce(self, nonce: str, ts_val: int) -> bool:
        now = time.time()
        if abs(now - ts_val) > _HMAC_MAX_SKEW_SEC:
            return False
        if not nonce or len(nonce) < 6 or len(nonce) > 96:
            return False
        with self._lock:
            cutoff = now - _NONCE_TTL_SEC
            while self._seen_nonces:
                first_k = next(iter(self._seen_nonces))
                if self._seen_nonces[first_k] < cutoff:
                    self._seen_nonces.pop(first_k, None)
                else:
                    break
            if nonce in self._seen_nonces:
                return False
            self._seen_nonces[nonce] = now
            return True

    def _verify_hmac_request(self, headers: Any, method: str, path: str, body: bytes) -> tuple[bool, str]:
        expected_tok = get_or_create_sync_token()
        if not expected_tok:
            return False, "Missing server token"
        ts_raw = str(headers.get("X-Jarvis-Timestamp") or "").strip()
        nonce = str(headers.get("X-Jarvis-Nonce") or "").strip()
        sig = str(headers.get("X-Jarvis-Signature") or "").strip().lower()
        if not (ts_raw and nonce and sig):
            return False, "Missing HMAC authentication headers"
        try:
            ts_int = int(ts_raw)
        except ValueError:
            return False, "Invalid timestamp"
        if not self._record_and_check_nonce(nonce, ts_int):
            return False, "Expired or replayed nonce"
        expected_sig = compute_hmac_signature(expected_tok, ts_raw, nonce, method, path, body)
        if not hmac.compare_digest(expected_sig, sig):
            return False, "Invalid HMAC signature"
        return True, ""

    def _start_discovery(self) -> None:
        self._stop_discovery.clear()
        if self._discovery_port is not None and self._discovery_port >= 0:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(0.6)
                sock.bind(("0.0.0.0", self._discovery_port))
                self._disc_sock = sock
                self._disc_thread = threading.Thread(
                    target=self._udp_discovery_loop, name="jarvis-udp-disc", daemon=True
                )
                self._disc_thread.start()
            except OSError:
                self._disc_sock = None

        # Best-effort mDNS responder on 224.0.0.251:5353 so Android NsdManager sees _jarvis._tcp.local.
        try:
            msock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            msock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            msock.settimeout(0.75)
            msock.bind(("", MDNS_PORT))
            mreq = struct.pack("4s4s", socket.inet_aton(MDNS_GROUP), socket.inet_aton("0.0.0.0"))
            msock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            self._mdns_sock = msock
            self._mdns_thread = threading.Thread(
                target=self._mdns_loop, name="jarvis-mdns-disc", daemon=True
            )
            self._mdns_thread.start()
        except OSError:
            self._mdns_sock = None

    def _udp_discovery_loop(self) -> None:
        while not self._stop_discovery.is_set() and self._disc_sock is not None:
            try:
                data, addr = self._disc_sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", errors="replace").strip()
            if not text.startswith("JARVIS_DISCOVER_V1"):
                continue
            nonce = text.split(":", 1)[1].strip() if ":" in text else ""
            payload = {
                "service": "jarvis_sync",
                "host": socket.gethostname(),
                "ip": get_local_lan_ip(),
                "port": self.port,
                "tls": self._use_tls,
                "cert_sha256": self.cert_sha256 if self._use_tls else "",
                "nonce": nonce,
            }
            try:
                self._disc_sock.sendto(json.dumps(payload).encode("utf-8"), addr)
            except OSError:
                pass

    def _mdns_loop(self) -> None:
        service_type = "_jarvis._tcp.local."
        host_raw = re_sanitize_mdns(socket.gethostname())
        host_fqdn = f"{host_raw}.local."
        instance = f"JARVIS-{host_raw}"
        while not self._stop_discovery.is_set() and self._mdns_sock is not None:
            try:
                data, addr = self._mdns_sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if b"jarvis" not in data.lower():
                continue
            try:
                pkt = _build_mdns_response(
                    service_type,
                    instance,
                    host_fqdn,
                    get_local_lan_ip(),
                    self.port,
                    self.cert_sha256,
                )
                self._mdns_sock.sendto(pkt, (MDNS_GROUP, MDNS_PORT))
                self._mdns_sock.sendto(pkt, addr)
            except OSError:
                pass

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._server is not None:
                proto = "https" if self._use_tls else "http"
                return True, f"LAN Sync already listening on {proto}://{get_local_lan_ip()}:{self.port}"
            parent = self

            class _Handler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: Any) -> None:
                    pass

                def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                    self._send_bytes(
                        status,
                        "application/json; charset=utf-8",
                        json.dumps(payload).encode("utf-8"),
                    )

                def _read_raw_body(self, max_bytes: int | None = None) -> bytes:
                    if max_bytes is None:
                        path_only = urllib.parse.urlsplit(self.path).path
                        max_bytes = 24 * 1024 * 1024 if path_only == "/api/files" else 524_288
                    try:
                        length = int(self.headers.get("Content-Length", "0") or 0)
                    except ValueError:
                        length = 0
                    if length <= 0 or length > max_bytes:
                        return b""
                    return self.rfile.read(length)

                def _require_auth(self, body: bytes = b"") -> bool:
                    ok, err = parent._verify_hmac_request(self.headers, self.command, self.path, body)
                    if not ok:
                        self._send_json(401, {"ok": False, "error": err})
                        return False
                    return True

                def do_GET(self) -> None:  # noqa: N802
                    parsed = urllib.parse.urlsplit(self.path)
                    if parsed.path == "/api/pair/status":
                        qs = urllib.parse.parse_qs(parsed.query)
                        req_id = (qs.get("request_id") or [""])[0].strip()
                        nonce = (qs.get("nonce") or [""])[0].strip()
                        with parent._lock:
                            entry = parent._pending_pairs.get(req_id)
                            if (
                                not entry
                                or float(entry.get("expires_at", 0)) < time.time()
                                or not nonce
                                or not hmac.compare_digest(str(entry.get("nonce", "")), nonce)
                            ):
                                self._send_json(404, {"ok": False, "error": "Pairing request not found or expired"})
                                return
                            if entry.get("approved"):
                                entry["picked_up"] = True
                                tok = get_or_create_sync_token()
                                fp = parent.cert_sha256 if parent._use_tls else ""
                                parent._pending_pairs.pop(req_id, None)
                                self._send_json(
                                    200,
                                    {
                                        "ok": True,
                                        "approved": True,
                                        "token": tok,
                                        "host": socket.gethostname(),
                                        "ip": get_local_lan_ip(),
                                        "port": parent.port,
                                        "tls": parent._use_tls,
                                        "cert_sha256": fp,
                                    },
                                )
                                return
                            self._send_json(200, {"ok": True, "approved": False})
                        return

                    if not self._require_auth(b""):
                        return

                    if parsed.path == "/api/ping":
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "host": socket.gethostname(),
                                "tls": parent._use_tls,
                                "cert_sha256": parent.cert_sha256,
                                "keep_awake": parent._get_keep_awake(),
                                "wake_words": parent._get_wake_words(),
                            },
                        )
                        return
                    if parsed.path == "/api/notes":
                        self._send_json(200, {"ok": True, "notes_text": parent._get_notes()})
                        return
                    if parsed.path == "/api/wake_words":
                        self._send_json(200, {"ok": True, "wake_words": parent._get_wake_words()})
                        return
                    if parsed.path == "/api/memory":
                        entries = parent._get_memory() if parent._get_memory else []
                        self._send_json(200, {"ok": True, "entries": entries})
                        return
                    if parsed.path == "/api/timers":
                        timers = parent._get_timers() if parent._get_timers else []
                        self._send_json(200, {"ok": True, "timers": timers})
                        return
                    if parsed.path == "/api/clipboard":
                        clip_txt = parent._get_clipboard() if parent._get_clipboard else parent._shared_clipboard
                        self._send_json(200, {"ok": True, "text": clip_txt or ""})
                        return
                    if parsed.path == "/api/files":
                        qs = urllib.parse.parse_qs(parsed.query)
                        fid = (qs.get("id") or [""])[0].strip()
                        if fid:
                            with parent._phone_cond:
                                meta = dict(parent._staged_files.get(fid) or {})
                            fpath = Path(str(meta.get("path", "")))
                            if (not meta or not fpath.is_file()) and parent._resolve_shared_file and fid.startswith("path:"):
                                cand = parent._resolve_shared_file(fid[5:])
                                if cand is not None and cand.is_file():
                                    fpath = cand
                            if not fpath.is_file():
                                self._send_json(404, {"ok": False, "error": "Staged file not found"})
                                return
                            raw = fpath.read_bytes()
                            ctype = mimetypes.guess_type(fpath.name)[0] or "application/octet-stream"
                            self.send_response(200)
                            self.send_header("Content-Type", ctype)
                            self.send_header("Content-Length", str(len(raw)))
                            self.send_header("X-Jarvis-Filename", urllib.parse.quote(fpath.name))
                            self.end_headers()
                            self.wfile.write(raw)
                            return
                        with parent._phone_cond:
                            staged = [
                                {
                                    "id": k,
                                    "filename": v["filename"],
                                    "size_bytes": v["size_bytes"],
                                }
                                for k, v in parent._staged_files.items()
                            ]
                            inbox = list(parent._file_inbox[-15:])
                        self._send_json(200, {"ok": True, "staged": staged, "inbox": inbox})
                        return
                    if parsed.path == "/api/phone/poll":
                        qs = urllib.parse.parse_qs(parsed.query)
                        dev = (qs.get("device") or [""])[0].strip()[:48]
                        try:
                            wait_sec = max(0.0, min(15.0, float((qs.get("wait") or ["0"])[0])))
                        except ValueError:
                            wait_sec = 0.0
                        deadline = time.monotonic() + wait_sec
                        with parent._phone_cond:
                            if dev:
                                parent._phone_state["device_name"] = dev
                            parent._phone_state["last_seen_ts"] = time.time()
                            while not parent._phone_cmd_queue and not parent._stopping_phone:
                                rem = deadline - time.monotonic()
                                if rem <= 0:
                                    break
                                parent._phone_cond.wait(timeout=min(0.6, rem))
                            cmds = list(parent._phone_cmd_queue)
                            parent._phone_cmd_queue.clear()
                        self._send_json(200, {"ok": True, "commands": cmds})
                        return
                    self._send_json(404, {"ok": False, "error": "Not found"})

                def do_POST(self) -> None:  # noqa: N802
                    raw_body = self._read_raw_body()
                    parsed = urllib.parse.urlsplit(self.path)
                    try:
                        body = json.loads(raw_body.decode("utf-8", errors="replace")) if raw_body else {}
                        if not isinstance(body, dict):
                            body = {}
                    except json.JSONDecodeError:
                        body = {}

                    # Interactive phone pair-approval endpoint (never reveals secret until user approves on HUD)
                    if parsed.path == "/api/pair/request":
                        dev_name = str(body.get("device_name", "Android Phone")).strip()[:40] or "Android Phone"
                        nonce = str(body.get("nonce", "")).strip()
                        if len(nonce) < 8 or len(nonce) > 96:
                            self._send_json(400, {"ok": False, "error": "Invalid pairing nonce"})
                            return
                        now = time.time()
                        req_id = secrets.token_hex(8)
                        verify_code = f"{secrets.randbelow(900000) + 100000}"
                        with parent._lock:
                            stale = [
                                k for k, v in parent._pending_pairs.items() if float(v.get("expires_at", 0)) < now
                            ]
                            for k in stale:
                                parent._pending_pairs.pop(k, None)
                            if len(parent._pending_pairs) >= 5:
                                oldest = next(iter(parent._pending_pairs))
                                parent._pending_pairs.pop(oldest, None)
                            parent._pending_pairs[req_id] = {
                                "device_name": dev_name,
                                "nonce": nonce,
                                "verify_code": verify_code,
                                "approved": False,
                                "picked_up": False,
                                "expires_at": now + _PAIR_TTL_SEC,
                            }
                        if parent._on_pair_request:
                            parent._on_pair_request(
                                {
                                    "request_id": req_id,
                                    "device_name": dev_name,
                                    "verify_code": verify_code,
                                }
                            )
                        if parent._on_event:
                            parent._on_event(
                                f"Pairing request from '{dev_name}' (Code: {verify_code}) — click APPROVE in Settings -> LAN Sync."
                            )
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "request_id": req_id,
                                "verify_code": verify_code,
                                "expires_in": _PAIR_TTL_SEC,
                            },
                        )
                        return

                    if not self._require_auth(raw_body):
                        return

                    if parsed.path == "/api/command":
                        cmd = str(body.get("command", "")).strip()
                        if not cmd:
                            self._send_json(400, {"ok": False, "error": "Empty command"})
                            return
                        msg = parent._on_command(cmd)
                        if parent._on_event:
                            parent._on_event(f"Phone sync command: {cmd}")
                        self._send_json(200, {"ok": True, "message": msg})
                        return

                    if parsed.path == "/api/keep_awake":
                        action = str(body.get("action", "on")).strip()
                        dur = int(body.get("duration_minutes", 0) or 0)
                        screen = bool(body.get("keep_screen_on", False))
                        active, msg = parent._on_keep_awake(action, dur, screen)
                        self._send_json(200, {"ok": True, "keep_awake": active, "message": msg})
                        return

                    if parsed.path == "/api/notes":
                        text = str(body.get("notes_text", ""))
                        mode = str(body.get("mode", "merge"))
                        merged = parent._set_notes(text, mode)
                        self._send_json(200, {"ok": True, "notes_text": merged})
                        return

                    if parsed.path == "/api/wake_words":
                        raw_words = str(body.get("wake_words", "")).strip()
                        words = parent._set_wake_words(raw_words)
                        self._send_json(200, {"ok": True, "wake_words": words})
                        return

                    if parsed.path == "/api/memory":
                        incoming = body.get("entries", [])
                        merged = (
                            parent._merge_memory(incoming)
                            if parent._merge_memory
                            else (parent._get_memory() if parent._get_memory else [])
                        )
                        self._send_json(200, {"ok": True, "entries": merged})
                        return

                    if parsed.path == "/api/timers":
                        action = str(body.get("action", "list")).strip().lower()
                        msg = ""
                        if action == "set" and parent._set_timer:
                            mins = float(body.get("minutes", 1) or 1)
                            lbl = str(body.get("label", "Timer")).strip() or "Timer"
                            msg = parent._set_timer(mins, lbl)
                        elif action == "cancel" and parent._cancel_timer:
                            tid = str(body.get("timer_id", "all")).strip() or "all"
                            msg = parent._cancel_timer(tid)
                        timers = parent._get_timers() if parent._get_timers else []
                        self._send_json(200, {"ok": True, "message": msg, "timers": timers})
                        return

                    if parsed.path == "/api/tts":
                        if not parent._synthesize_tts_mp3:
                            self._send_json(503, {"ok": False, "error": "TTS relay unavailable"})
                            return
                        text = str(body.get("text", "")).strip()
                        voice_prof = str(body.get("voice_profile", "teen_girl")).strip()
                        emotion = str(body.get("emotion", "")).strip()
                        if not text:
                            self._send_json(400, {"ok": False, "error": "Empty TTS text"})
                            return
                        try:
                            mp3 = parent._synthesize_tts_mp3(text, voice_prof, emotion)
                            self._send_bytes(200, "audio/mpeg", mp3)
                        except Exception as exc:  # noqa: BLE001
                            self._send_json(502, {"ok": False, "error": str(exc)})
                        return

                    if parsed.path == "/api/clipboard":
                        text = str(body.get("text", ""))
                        paste_now = bool(body.get("paste", False))
                        if not text.strip():
                            self._send_json(400, {"ok": False, "error": "Empty clipboard text"})
                            return
                        with parent._phone_cond:
                            parent._shared_clipboard = text
                        msg = (
                            parent._set_clipboard(text, paste_now)
                            if parent._set_clipboard
                            else "Updated shared clipboard."
                        )
                        if parent._on_event:
                            parent._on_event(f"Phone clipboard synced ({len(text)} chars).")
                        self._send_json(200, {"ok": True, "message": msg, "text": text})
                        return

                    if parsed.path == "/api/files":
                        raw_name = str(body.get("filename", "")).strip()
                        b64_data = str(body.get("data_base64", "")).strip()
                        if not raw_name or not b64_data:
                            self._send_json(400, {"ok": False, "error": "filename and data_base64 required"})
                            return
                        safe_name = Path(raw_name).name or f"phone_drop_{int(time.time())}.bin"
                        try:
                            raw_bytes = base64.b64decode(b64_data, validate=True)
                        except Exception:  # noqa: BLE001
                            self._send_json(400, {"ok": False, "error": "Invalid base64 payload"})
                            return
                        if len(raw_bytes) > 16 * 1024 * 1024:
                            self._send_json(413, {"ok": False, "error": "File exceeds 16 MB limit"})
                            return
                        if parent._save_dropped_file:
                            saved_path = parent._save_dropped_file(safe_name, raw_bytes)
                        else:
                            drop_dir = Path(tempfile.gettempdir()) / "JarvisDrops"
                            drop_dir.mkdir(parents=True, exist_ok=True)
                            saved_path = drop_dir / safe_name
                            saved_path.write_bytes(raw_bytes)
                        entry = {
                            "filename": saved_path.name,
                            "path": str(saved_path),
                            "size_bytes": len(raw_bytes),
                            "received_at": time.time(),
                        }
                        with parent._phone_cond:
                            parent._file_inbox.append(entry)
                            if len(parent._file_inbox) > 25:
                                parent._file_inbox = parent._file_inbox[-25:]
                        if parent._on_event:
                            parent._on_event(
                                f"Received file from phone: {saved_path.name} ({max(1, len(raw_bytes) // 1024)} KB) -> {saved_path}"
                            )
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "filename": saved_path.name,
                                "saved_path": str(saved_path),
                                "size_bytes": len(raw_bytes),
                            },
                        )
                        return

                    if parsed.path == "/api/phone/state":
                        dev = str(body.get("device_name", "")).strip()[:48]
                        bat = int(body.get("battery_percent", -1) if body.get("battery_percent") is not None else -1)
                        chg = bool(body.get("charging", False))
                        notifs = body.get("notifications")
                        notif_list = (
                            [dict(n) for n in notifs if isinstance(n, dict)][:30]
                            if isinstance(notifs, list)
                            else None
                        )
                        with parent._phone_cond:
                            if dev:
                                parent._phone_state["device_name"] = dev
                            if bat >= 0:
                                parent._phone_state["battery_percent"] = bat
                                parent._phone_state["charging"] = chg
                            if notif_list is not None:
                                parent._phone_state["notifications"] = notif_list
                            parent._phone_state["last_seen_ts"] = time.time()
                        snap = parent.get_phone_status_snapshot()
                        if parent._on_phone_state:
                            try:
                                parent._on_phone_state(snap)
                            except Exception:  # noqa: BLE001
                                pass
                        self._send_json(200, {"ok": True, "server_time": time.time()})
                        return

                    if parsed.path == "/api/phone/result":
                        cmd_id = str(body.get("command_id", "")).strip()
                        if not cmd_id:
                            self._send_json(400, {"ok": False, "error": "Missing command_id"})
                            return
                        with parent._phone_cond:
                            parent._phone_cmd_results[cmd_id] = {
                                "ok": bool(body.get("ok", True)),
                                "message": str(body.get("message", "")),
                                "data": body.get("data") if isinstance(body.get("data"), dict) else {},
                                "ts": time.time(),
                            }
                            if len(parent._phone_cmd_results) > 40:
                                oldest = next(iter(parent._phone_cmd_results))
                                parent._phone_cmd_results.pop(oldest, None)
                            parent._phone_state["last_seen_ts"] = time.time()
                            parent._phone_cond.notify_all()
                        self._send_json(200, {"ok": True})
                        return

                    self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

            try:
                srv = ThreadingHTTPServer(("0.0.0.0", self._port), _Handler)
                srv.daemon_threads = True
                if self._use_tls:
                    cert_pem, key_pem, fp = get_or_create_lan_tls_material()
                    self._cert_sha256 = fp
                    tmp_dir = Path(tempfile.mkdtemp(prefix="jarvis_tls_"))
                    cert_path = tmp_dir / "server.crt"
                    key_path = tmp_dir / "server.key"
                    cert_path.write_bytes(cert_pem)
                    key_path.write_bytes(key_pem)
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
                    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
                    self._tls_tmp_dir = tmp_dir
            except Exception as exc:  # noqa: BLE001
                self._cleanup_tls_tmp()
                return False, f"Could not start LAN Sync on port {self._port}: {exc}"

            with self._phone_cond:
                self._stopping_phone = False
            self._server = srv
            self._thread = threading.Thread(target=srv.serve_forever, name="jarvis-lan-sync", daemon=True)
            self._thread.start()
            self._start_discovery()
            proto = "https" if self._use_tls else "http"
            return True, f"LAN Sync active at {proto}://{get_local_lan_ip()}:{self.port}"

    def _cleanup_tls_tmp(self) -> None:
        if self._tls_tmp_dir is not None:
            try:
                shutil.rmtree(self._tls_tmp_dir, ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
            self._tls_tmp_dir = None

    def stop(self) -> str:
        with self._phone_cond:
            self._stopping_phone = True
            self._phone_cond.notify_all()
        self._stop_discovery.set()
        for s_attr in ("_disc_sock", "_mdns_sock"):
            sock = getattr(self, s_attr, None)
            setattr(self, s_attr, None)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        for t_attr in ("_disc_thread", "_mdns_thread"):
            th = getattr(self, t_attr, None)
            setattr(self, t_attr, None)
            if th is not None and th.is_alive():
                th.join(timeout=1.0)

        with self._lock:
            srv = self._server
            self._server = None
            th = self._thread
            self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        if th is not None and th.is_alive():
            th.join(timeout=1.5)
        self._cleanup_tls_tmp()
        return "LAN Sync stopped."


def re_sanitize_mdns(raw: str) -> str:
    clean = "".join(ch for ch in (raw or "jarvis-pc") if ch.isalnum() or ch == "-")
    return (clean or "jarvis-pc")[:32]
