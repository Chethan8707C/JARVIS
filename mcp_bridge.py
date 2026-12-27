"""Pure-stdlib JSON-RPC 2.0 stdio MCP client & server registry for J.A.R.V.I.S.

Adapted from OpenJarvis's MCPClient & MCPToolAdapter pattern.
"""

from __future__ import annotations

import atexit
import itertools
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from typing import Any

from app_paths import data_path
from security_guard import sanitize_untrusted_tool_output

DEFAULT_MCP_CONFIG_PATH = data_path("mcp_servers.json")
_MCP_CONFIG_PATH = DEFAULT_MCP_CONFIG_PATH
_MCP_LOCK = threading.RLock()
_CLIENTS: dict[str, "MCPStdioClient"] = {}


def set_mcp_config_path(path: str | Path | None) -> Path:
    """Override mcp_servers.json path cleanly (primarily for isolated tests)."""
    global _MCP_CONFIG_PATH
    with _MCP_LOCK:
        shutdown_all_mcp_servers()
        _MCP_CONFIG_PATH = Path(path) if path else DEFAULT_MCP_CONFIG_PATH
        return _MCP_CONFIG_PATH


def get_mcp_config_path() -> Path:
    with _MCP_LOCK:
        return _MCP_CONFIG_PATH


def load_mcp_server_configs() -> dict[str, dict[str, Any]]:
    """Load enabled MCP server definitions from mcp_servers.json."""
    with _MCP_LOCK:
        path = _MCP_CONFIG_PATH
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    servers_obj = raw.get("servers") if isinstance(raw, dict) else raw
    if not isinstance(servers_obj, dict):
        return {}

    configs: dict[str, dict[str, Any]] = {}
    for name, spec in servers_obj.items():
        if not isinstance(spec, dict):
            continue
        if not bool(spec.get("enabled", True)):
            continue
        cmd = str(spec.get("command") or "").strip()
        if not cmd:
            continue
        args = [str(a) for a in (spec.get("args") or []) if a is not None]
        env_raw = spec.get("env") if isinstance(spec.get("env"), dict) else {}
        env = {str(k): str(v) for k, v in env_raw.items()}
        configs[str(name).strip()] = {
            "name": str(name).strip(),
            "command": cmd,
            "args": args,
            "env": env,
        }
    return configs


class MCPStdioClient:
    """Thread-safe newline-delimited JSON-RPC 2.0 MCP client over subprocess stdio."""

    def __init__(
        self,
        server_name: str,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.server_name = server_name
        self._command = command
        self._args = list(args or [])
        self._env = dict(env or {})
        self._proc: subprocess.Popen[str] | None = None
        self._req_lock = threading.RLock()
        self._id_counter = itertools.count(1)
        self._initialized = False
        self._tools_cache: list[dict[str, Any]] = []
        self._line_queue: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None

    def _start_process(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        merged_env = os.environ.copy()
        merged_env.update(self._env)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self._line_queue = queue.Queue()
        self._proc = subprocess.Popen(
            [self._command, *self._args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=merged_env,
            creationflags=creationflags,
        )
        self._initialized = False
        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            daemon=True,
            name=f"JarvisMCPReader-{self.server_name}",
        )
        self._reader_thread.start()

    def _read_stdout_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            self._line_queue.put(None)
            return
        try:
            for line in proc.stdout:
                self._line_queue.put(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._line_queue.put(None)

    def _send_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
        notify_only: bool = False,
    ) -> dict[str, Any]:
        with self._req_lock:
            self._start_process()
            assert self._proc is not None and self._proc.stdin is not None
            req_id = None if notify_only else next(self._id_counter)
            msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                msg["params"] = params
            if req_id is not None:
                msg["id"] = req_id
            payload = json.dumps(msg, ensure_ascii=False) + "\n"
            self._proc.stdin.write(payload)
            self._proc.stdin.flush()

            if notify_only:
                return {}

            deadline = threading.Event()
            # Read matching id response up to timeout.
            import time

            end_t = time.monotonic() + max(1.0, float(timeout))
            while not deadline.is_set():
                rem = end_t - time.monotonic()
                if rem <= 0:
                    raise TimeoutError(f"MCP '{self.server_name}' timed out waiting for '{method}'")
                try:
                    raw_line = self._line_queue.get(timeout=rem)
                except queue.Empty as exc:
                    raise TimeoutError(f"MCP '{self.server_name}' timed out waiting for '{method}'") from exc
                if raw_line is None:
                    raise RuntimeError(f"MCP '{self.server_name}' closed stdout unexpectedly.")
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict) and parsed.get("id") == req_id:
                    if parsed.get("error") is not None:
                        err = parsed["error"]
                        msg_err = err.get("message") if isinstance(err, dict) else str(err)
                        raise RuntimeError(f"MCP error: {msg_err}")
                    return parsed
            return {}

    def ensure_initialized(self) -> None:
        with self._req_lock:
            if self._initialized and self._proc is not None and self._proc.poll() is None:
                return
            self._send_rpc(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "jarvis-desktop", "version": "1.0.0"},
                },
                timeout=10.0,
            )
            self._send_rpc("notifications/initialized", {}, notify_only=True)
            self._initialized = True

    def list_tools(self, refresh: bool = False) -> list[dict[str, Any]]:
        with self._req_lock:
            self.ensure_initialized()
            if self._tools_cache and not refresh:
                return list(self._tools_cache)
            resp = self._send_rpc("tools/list", {}, timeout=10.0)
            result = resp.get("result") if isinstance(resp, dict) else {}
            tools_list = result.get("tools") if isinstance(result, dict) else []
            self._tools_cache = [dict(t) for t in tools_list if isinstance(t, dict)]
            return list(self._tools_cache)

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None, timeout: float = 20.0) -> str:
        with self._req_lock:
            self.ensure_initialized()
            resp = self._send_rpc(
                "tools/call",
                {"name": tool_name, "arguments": dict(arguments or {})},
                timeout=timeout,
            )
        result = resp.get("result") if isinstance(resp, dict) else {}
        if not isinstance(result, dict):
            return str(result)
        parts = result.get("content") or []
        chunks: list[str] = []
        for item in parts:
            if isinstance(item, dict) and item.get("text") is not None:
                chunks.append(str(item["text"]))
        raw_text = "\n".join(chunks).strip() or json.dumps(result, ensure_ascii=False)
        sanitized, _findings = sanitize_untrusted_tool_output("run_mcp_tool", raw_text)
        if result.get("isError"):
            return f"MCP tool '{tool_name}' returned error: {sanitized}"
        return sanitized

    def close(self) -> None:
        with self._req_lock:
            proc = self._proc
            self._proc = None
            self._initialized = False
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass


def get_mcp_status_snapshot() -> dict[str, Any]:
    """Return configured MCP server metadata for HUD Settings telemetry."""
    cfgs = load_mcp_server_configs()
    return {
        "config_path": str(get_mcp_config_path()),
        "configured_count": len(cfgs),
        "servers": sorted(cfgs.keys()),
    }


def list_all_mcp_tools() -> list[dict[str, Any]]:
    """Discover tools across all configured stdio MCP servers cleanly."""
    cfgs = load_mcp_server_configs()
    if not cfgs:
        return []
    discovered: list[dict[str, Any]] = []
    with _MCP_LOCK:
        for name, spec in cfgs.items():
            client = _CLIENTS.get(name)
            if client is None:
                client = MCPStdioClient(name, spec["command"], spec["args"], spec["env"])
                _CLIENTS[name] = client
            try:
                for tool in client.list_tools():
                    discovered.append(
                        {
                            "server": name,
                            "name": str(tool.get("name", "")),
                            "description": str(tool.get("description", ""))[:180],
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                discovered.append({"server": name, "name": "(error)", "description": str(exc)})
    return discovered


def invoke_mcp_tool(server_name: str, tool_name: str, arguments: dict[str, Any] | None = None) -> str:
    """Invoke a named tool on a configured stdio MCP server."""
    cfgs = load_mcp_server_configs()
    target = (server_name or "").strip()
    if target not in cfgs:
        avail = ", ".join(sorted(cfgs.keys())) or "none configured"
        return f"MCP server '{target}' is not configured (available: {avail})."
    with _MCP_LOCK:
        client = _CLIENTS.get(target)
        if client is None:
            spec = cfgs[target]
            client = MCPStdioClient(target, spec["command"], spec["args"], spec["env"])
            _CLIENTS[target] = client
    return client.call_tool(tool_name, arguments or {})


def shutdown_all_mcp_servers() -> None:
    """Terminate all active MCP stdio subprocesses cleanly."""
    with _MCP_LOCK:
        for client in list(_CLIENTS.values()):
            client.close()
        _CLIENTS.clear()


atexit.register(shutdown_all_mcp_servers)
