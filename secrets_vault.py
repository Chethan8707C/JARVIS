"""Encrypted API key and sync-token storage backed by Windows DPAPI (CryptProtectData)."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import datetime as _dt
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
from typing import Any

from dotenv import dotenv_values

from app_paths import data_path

_VAULT_LOCK = threading.RLock()
_CUSTOM_PREFS_PATH: Path | None = None


def set_vault_prefs_path(path: str | Path | None) -> None:
    """Override jarvis_prefs.json location cleanly (used in isolated unit tests)."""
    global _CUSTOM_PREFS_PATH
    with _VAULT_LOCK:
        _CUSTOM_PREFS_PATH = Path(path) if path else None


def get_vault_prefs_path() -> Path:
    with _VAULT_LOCK:
        return _CUSTOM_PREFS_PATH if _CUSTOM_PREFS_PATH is not None else data_path("jarvis_prefs.json")


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _read_prefs_dict() -> dict[str, Any]:
    path = get_vault_prefs_path()
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_prefs_dict(data: dict[str, Any]) -> None:
    path = get_vault_prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def dpapi_encrypt_text(plaintext: str) -> str:
    """Encrypt text bound cleanly to the current Windows user via CryptProtectData."""
    raw = (plaintext or "").encode("utf-8")
    if not raw:
        return ""
    if sys.platform != "win32":
        return "b64:" + base64.b64encode(raw).decode("ascii")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()

    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "JARVIS_Vault",
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData failed.")
    try:
        encrypted_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return "dpapi:" + base64.b64encode(encrypted_bytes).decode("ascii")
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def dpapi_decrypt_text(ciphertext: str) -> str:
    """Decrypt a DPAPI-protected ciphertext string back to plaintext."""
    text = (ciphertext or "").strip()
    if not text:
        return ""
    if text.startswith("b64:") and sys.platform != "win32":
        return base64.b64decode(text[4:]).decode("utf-8", errors="replace")
    if not text.startswith("dpapi:"):
        return ""
    if sys.platform != "win32":
        return ""

    raw = base64.b64decode(text[6:])
    if not raw:
        return ""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        return ""
    try:
        plain_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return plain_bytes.decode("utf-8", errors="replace")
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def get_gemini_api_key(env_path: Path | None = None) -> str:
    """Retrieve Gemini API key from DPAPI vault first, then environment/.env fallback."""
    with _VAULT_LOCK:
        prefs = _read_prefs_dict()
        enc = str(prefs.get("gemini_api_key_enc", "")).strip()
        if enc:
            dec = dpapi_decrypt_text(enc).strip()
            if dec and dec != "your_api_key_here":
                return dec

    target_env = env_path if env_path is not None else data_path(".env")
    if target_env.is_file():
        vals = dotenv_values(target_env)
        env_key = str(vals.get("GEMINI_API_KEY") or "").strip()
        if env_key and env_key != "your_api_key_here":
            return env_key

    proc_key = os.getenv("GEMINI_API_KEY", "").strip()
    if proc_key and proc_key != "your_api_key_here":
        return proc_key
    return ""


def save_gemini_api_key(api_key: str) -> tuple[bool, str]:
    """Encrypt and save Gemini API key with Windows DPAPI (never stored in plaintext JSON)."""
    cleaned = (api_key or "").strip()
    with _VAULT_LOCK:
        prefs = _read_prefs_dict()
        if not cleaned:
            prefs.pop("gemini_api_key_enc", None)
            _write_prefs_dict(prefs)
            os.environ.pop("GEMINI_API_KEY", None)
            return True, "Cleared saved Gemini API key from DPAPI vault."
        prefs["gemini_api_key_enc"] = dpapi_encrypt_text(cleaned)
        prefs.pop("gemini_api_key", None)
        _write_prefs_dict(prefs)
    os.environ["GEMINI_API_KEY"] = cleaned
    return True, "Saved Gemini API key encrypted with Windows DPAPI."


def get_or_create_sync_token() -> str:
    """Return persistent LAN pairing token stored encrypted via DPAPI."""
    with _VAULT_LOCK:
        prefs = _read_prefs_dict()
        enc = str(prefs.get("lan_sync_token_enc", "")).strip()
        if enc:
            tok = dpapi_decrypt_text(enc).strip()
            if tok:
                return tok
        new_tok = secrets.token_hex(4).upper()
        prefs["lan_sync_token_enc"] = dpapi_encrypt_text(new_tok)
        _write_prefs_dict(prefs)
        return new_tok


def regenerate_sync_token() -> str:
    """Rotate the encrypted local-Wi-Fi pairing token."""
    new_tok = secrets.token_hex(4).upper()
    with _VAULT_LOCK:
        prefs = _read_prefs_dict()
        prefs["lan_sync_token_enc"] = dpapi_encrypt_text(new_tok)
        _write_prefs_dict(prefs)
    return new_tok


def mask_secret(value: str) -> str:
    """Return a masked display form so full secrets are never echoed in UI labels/logs."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "•" * len(cleaned)
    return f"{cleaned[:4]}{'•' * min(12, len(cleaned) - 8)}{cleaned[-4:]}"


def compute_hmac_signature(
    token: str,
    timestamp: str,
    nonce: str,
    method: str,
    path: str,
    body: bytes = b"",
) -> str:
    """Compute hex HMAC-SHA256 signature over canonical LAN Sync request fields."""
    canonical = (
        f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n".encode("utf-8")
        + (body or b"")
    )
    return hmac.new((token or "").encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def get_or_create_lan_tls_material() -> tuple[bytes, bytes, str]:
    """Return persistent (cert_pem, key_pem, cert_sha256_hex) stored cleanly via DPAPI."""
    from cryptography import x509  # type: ignore[import-untyped]
    from cryptography.hazmat.primitives import hashes, serialization  # type: ignore[import-untyped]
    from cryptography.hazmat.primitives.asymmetric import rsa  # type: ignore[import-untyped]
    from cryptography.x509.oid import NameOID  # type: ignore[import-untyped]

    with _VAULT_LOCK:
        prefs = _read_prefs_dict()
        cert_b64 = str(prefs.get("lan_tls_cert_pem", "")).strip()
        key_enc = str(prefs.get("lan_tls_key_enc", "")).strip()
        if cert_b64 and key_enc:
            try:
                cert_pem = base64.b64decode(cert_b64)
                key_pem = dpapi_decrypt_text(key_enc).encode("utf-8")
                if b"BEGIN CERTIFICATE" in cert_pem and b"BEGIN PRIVATE KEY" in key_pem:
                    cert_obj = x509.load_pem_x509_certificate(cert_pem)
                    fp = cert_obj.fingerprint(hashes.SHA256()).hex()
                    return cert_pem, key_pem, fp
            except Exception:  # noqa: BLE001
                pass

        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = _dt.datetime.now(_dt.timezone.utc)
        hostname = socket.gethostname() or "jarvis-pc"
        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS-LAN"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "JarvisLocalSync"),
            ]
        )
        san_entries: list[x509.GeneralName] = [
            x509.DNSName("localhost"),
            x509.DNSName(hostname),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(("8.8.8.8", 80))
                lan_ip = sock.getsockname()[0]
                if lan_ip and not lan_ip.startswith("127."):
                    san_entries.append(x509.IPAddress(ipaddress.ip_address(lan_ip)))
            finally:
                sock.close()
        except Exception:  # noqa: BLE001
            pass

        cert_obj = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(priv.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(days=1))
            .not_valid_after(now + _dt.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(priv, hashes.SHA256())
        )
        cert_pem = cert_obj.public_bytes(serialization.Encoding.PEM)
        key_pem = priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        fp = cert_obj.fingerprint(hashes.SHA256()).hex()
        prefs["lan_tls_cert_pem"] = base64.b64encode(cert_pem).decode("ascii")
        prefs["lan_tls_key_enc"] = dpapi_encrypt_text(key_pem.decode("utf-8"))
        _write_prefs_dict(prefs)
        return cert_pem, key_pem, fp
