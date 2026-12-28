"""Offline local Ollama HTTP client with dynamic Python tool calling and streaming."""

from __future__ import annotations

import http.client
import inspect
import json
import re
import threading
import typing
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator

from security_guard import ToolLoopGuard, sanitize_untrusted_tool_output

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = ""
DEFAULT_OFFLINE_MODE = "local_first"  # "local_first" | "auto" | "always" | "off"
VALID_OFFLINE_MODES = ("local_first", "auto", "always", "off")


class CloudHandoffRequested(Exception):
    """Raised cleanly when local Ollama explicitly hands a turn off to Gemini cloud."""

    def __init__(self, reason: str = "Task requires cloud capabilities.") -> None:
        self.reason = (reason or "Task requires cloud capabilities.").strip()
        super().__init__(self.reason)

_PREFERRED_CHAT_MODELS = (
    "qwen2.5",
    "qwen3",
    "llama3.2",
    "llama3.1",
    "llama3",
    "gemma3",
    "gemma2",
    "mistral",
    "phi4",
    "phi3",
    "deepseek-r1",
)
_EMBED_HINTS = ("embed", "minilm", "bge-", "e5-", "nomic-embed", "mxbai-embed", "snowflake-arctic")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)


def normalize_offline_mode(mode: str | None) -> str:
    """Normalize offline/local routing mode to 'local_first', 'auto', 'always', or 'off'."""
    norm = (mode or DEFAULT_OFFLINE_MODE).strip().lower()
    aliases = {
        "local_first": "local_first",
        "local-first": "local_first",
        "localfirst": "local_first",
        "prefer_local": "local_first",
        "hybrid": "local_first",
        "auto": "auto",
        "fallback": "auto",
        "ollama": "always",
        "local": "always",
        "always": "always",
        "ollama_only": "always",
        "off": "off",
        "disabled": "off",
        "gemini": "off",
    }
    return aliases.get(norm, DEFAULT_OFFLINE_MODE)


def normalize_ollama_url(raw_url: str | None) -> str:
    """Validate and normalize local/LAN Ollama HTTP URL cleanly."""
    candidate = (raw_url or "").strip().rstrip("/")
    if not candidate:
        return DEFAULT_OLLAMA_URL
    if "://" not in candidate:
        candidate = f"http://{candidate}"
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return DEFAULT_OLLAMA_URL
    return f"{parsed.scheme}://{parsed.netloc}"


def strip_thinking_tags(text: str) -> str:
    """Remove <think>...</think> reasoning blocks emitted by local reasoning models."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub(" ", text)
    if "<think>" in cleaned.lower():
        cleaned = re.split(r"<think>", cleaned, maxsplit=1, flags=re.IGNORECASE)[0]
    cleaned = cleaned.replace("</think>", " ")
    return re.sub(r"[ \t]+", " ", cleaned).strip()


def _pick_best_chat_model(models: list[str], preferred: str = "") -> str:
    if not models:
        return preferred.strip()
    pref = (preferred or "").strip()
    if pref:
        if pref in models:
            return pref
        pref_low = pref.lower()
        for m in models:
            if m.lower() == pref_low or m.lower().startswith(pref_low + ":"):
                return m
    chat_models = [
        m for m in models if not any(hint in m.lower() for hint in _EMBED_HINTS)
    ] or list(models)
    for family in _PREFERRED_CHAT_MODELS:
        for m in chat_models:
            if m.lower().startswith(family):
                return m
    return chat_models[0]


def probe_ollama(
    base_url: str | None = None,
    preferred_model: str = "",
    timeout: float = 1.6,
) -> dict[str, Any]:
    """Query local Ollama /api/tags and return availability + discovered chat models."""
    url = normalize_ollama_url(base_url)
    pref = (preferred_model or "").strip()
    try:
        req = urllib.request.Request(f"{url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=max(0.4, float(timeout))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        payload = json.loads(raw) if raw else {}
        raw_models = payload.get("models") if isinstance(payload, dict) else []
        models: list[str] = []
        if isinstance(raw_models, list):
            for entry in raw_models:
                if isinstance(entry, dict) and entry.get("name"):
                    models.append(str(entry["name"]).strip())
                elif isinstance(entry, str) and entry.strip():
                    models.append(entry.strip())
        chat_models = [
            m for m in models if not any(hint in m.lower() for hint in _EMBED_HINTS)
        ] or models
        selected = _pick_best_chat_model(chat_models, pref)
        return {
            "available": True,
            "url": url,
            "models": chat_models,
            "all_models": models,
            "selected_model": selected,
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "url": url,
            "models": [],
            "all_models": [],
            "selected_model": pref or "llama3.2",
            "error": str(exc),
        }


def _annotation_to_json_type(annotation: Any) -> str:
    if annotation is inspect.Parameter.empty or annotation is None:
        return "string"
    if isinstance(annotation, str):
        low = annotation.lower()
        if "bool" in low:
            return "boolean"
        if "int" in low:
            return "integer"
        if "float" in low:
            return "number"
        if "list" in low or "sequence" in low:
            return "array"
        return "string"
    origin = typing.get_origin(annotation)
    if origin in (list, tuple, set):
        return "array"
    if origin in (typing.Union, getattr(typing, "UnionType", object)):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if args:
            return _annotation_to_json_type(args[0])
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if annotation in (list, tuple):
        return "array"
    if annotation is dict:
        return "object"
    return "string"


def build_ollama_tool_schemas(tools: list[Callable[..., Any]]) -> tuple[list[dict[str, Any]], dict[str, Callable[..., Any]]]:
    """Convert Python tool callables into Ollama/OpenAI JSON function declarations."""
    schemas: list[dict[str, Any]] = []
    tool_map: dict[str, Callable[..., Any]] = {}
    for fn in tools:
        if not callable(fn):
            continue
        name = getattr(fn, "__name__", "")
        if not name:
            continue
        tool_map[name] = fn
        doc = inspect.getdoc(fn) or f"Execute {name}."
        first_line = doc.splitlines()[0].strip()
        sig = inspect.signature(fn)
        properties: dict[str, dict[str, Any]] = {}
        required: list[str] = []
        for param_name, param in sig.parameters.items():
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            jtype = _annotation_to_json_type(param.annotation)
            prop_spec: dict[str, Any] = {"type": jtype}
            if param.default is inspect.Parameter.empty:
                required.append(param_name)
            properties[param_name] = prop_spec

        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": first_line[:240],
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required,
                    },
                },
            }
        )
    return schemas, tool_map


def _coerce_arg_value(val: Any, annotation: Any) -> Any:
    jtype = _annotation_to_json_type(annotation)
    if val is None:
        return None
    try:
        if jtype == "boolean":
            if isinstance(val, bool):
                return val
            if isinstance(val, str):
                return val.strip().lower() in ("1", "true", "yes", "on")
            return bool(val)
        if jtype == "integer":
            return int(float(val)) if isinstance(val, str) else int(val)
        if jtype == "number":
            return float(val)
        if jtype == "string" and not isinstance(val, str):
            return json.dumps(val, ensure_ascii=False)
    except (ValueError, TypeError):
        return val
    return val


def _execute_tool_call(
    tool_map: dict[str, Callable[..., Any]],
    name: str,
    raw_args: Any,
    on_tool_event: Callable[[str], None] | None = None,
    loop_guard: ToolLoopGuard | None = None,
    trace_meta: dict[str, Any] | None = None,
) -> str:
    fn = tool_map.get(name)
    if fn is None:
        return f"Unknown tool '{name}'."

    if isinstance(raw_args, str):
        try:
            args_dict = json.loads(raw_args) if raw_args.strip() else {}
        except json.JSONDecodeError:
            args_dict = {}
    elif isinstance(raw_args, dict):
        args_dict = dict(raw_args)
    else:
        args_dict = {}

    if loop_guard is not None:
        verdict = loop_guard.check_call(name, args_dict)
        if verdict.blocked:
            if trace_meta is not None:
                trace_meta.setdefault("loop_triggers", []).append(f"block:{verdict.trigger_type}:{name}")
            return verdict.reason

    sig = inspect.signature(fn)
    filtered: dict[str, Any] = {}
    accepts_kwargs = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    for key, val in args_dict.items():
        if key in sig.parameters:
            filtered[key] = _coerce_arg_value(val, sig.parameters[key].annotation)
        elif accepts_kwargs:
            filtered[key] = val

    if trace_meta is not None:
        trace_meta.setdefault("tools_used", []).append(name)

    if on_tool_event is not None:
        try:
            on_tool_event(f"Offline AI ran tool: {name}")
        except Exception:  # noqa: BLE001
            pass

    try:
        result = fn(**filtered)
        raw_out = str(result) if result is not None else "Done."
    except Exception as exc:  # noqa: BLE001
        raw_out = f"Tool '{name}' failed: {exc}"

    sanitized, findings = sanitize_untrusted_tool_output(name, raw_out)
    if findings and trace_meta is not None:
        trace_meta.setdefault("security_flags", []).extend(f.rule for f in findings)
    return sanitized


def _build_ollama_messages(
    system_instruction: str,
    history_turns: list[dict[str, str]] | None,
    user_prompt: str,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    for turn in history_turns or []:
        role = str(turn.get("role", "")).strip().lower()
        text = str(turn.get("text", "")).strip()
        if not text:
            continue
        mapped_role = "assistant" if role in ("model", "assistant") else "user"
        messages.append({"role": mapped_role, "content": text})
    messages.append({"role": "user", "content": user_prompt})
    return messages


_OLLAMA_TLS = threading.local()


class _KeepAliveResponse:
    """Thin adapter exposing readline()/read()/close() over an http.client response."""

    def __init__(self, conn: http.client.HTTPConnection, resp: http.client.HTTPResponse, pool_key: str) -> None:
        self._conn = conn
        self._resp = resp
        self._pool_key = pool_key
        self._closed = False

    def readline(self) -> bytes:
        return self._resp.readline()

    def read(self) -> bytes:
        return self._resp.read()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._resp.close()
        except Exception:  # noqa: BLE001
            pass
        if not getattr(self, "_finished", False):
            _drop_ollama_conn(self._pool_key)

    def mark_finished(self) -> None:
        self._finished = True

    def __enter__(self) -> "_KeepAliveResponse":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def _get_ollama_conn(parsed: urllib.parse.ParseResult, timeout: float) -> tuple[http.client.HTTPConnection, str]:
    pool: dict[str, http.client.HTTPConnection] = getattr(_OLLAMA_TLS, "pool", None) or {}
    _OLLAMA_TLS.pool = pool
    key = f"{parsed.scheme}://{parsed.netloc}"
    conn = pool.get(key)
    if conn is not None:
        conn.timeout = max(2.0, float(timeout))
        return conn, key
    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(parsed.hostname or "127.0.0.1", parsed.port or 443, timeout=max(2.0, float(timeout)))
    else:
        conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=max(2.0, float(timeout)))
    pool[key] = conn
    return conn, key


def _drop_ollama_conn(key: str) -> None:
    pool: dict[str, http.client.HTTPConnection] | None = getattr(_OLLAMA_TLS, "pool", None)
    if not pool:
        return
    old = pool.pop(key, None)
    if old is not None:
        try:
            old.close()
        except Exception:  # noqa: BLE001
            pass


def _post_ollama_chat(
    base_url: str,
    payload: dict[str, Any],
    timeout: float,
    stream: bool = False,
) -> Any:
    url = normalize_ollama_url(base_url)
    parsed = urllib.parse.urlparse(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
    last_exc: Exception | None = None

    for attempt in range(2):
        conn, key = _get_ollama_conn(parsed, timeout)
        try:
            conn.request("POST", "/api/chat", body=body, headers=headers)
            resp = conn.getresponse()
            if resp.status >= 400:
                detail = resp.read().decode("utf-8", errors="replace")
                resp.close()
                raise RuntimeError(f"Ollama HTTP {resp.status}: {detail}")
            if stream:
                return _KeepAliveResponse(conn, resp, key)
            try:
                raw = resp.read().decode("utf-8", errors="replace")
            finally:
                resp.close()
            return json.loads(raw) if raw else {}
        except RuntimeError:
            raise
        except (http.client.HTTPException, OSError) as exc:
            last_exc = exc
            _drop_ollama_conn(key)
            if attempt == 1:
                raise
    if last_exc is not None:
        raise last_exc
    return {}


def _is_tools_unsupported_error(err: Exception) -> bool:
    low = str(err).lower()
    return "does not support tools" in low or ("tool" in low and "400" in low)


def _is_thinking_model(model: str) -> bool:
    low = (model or "").strip().lower()
    return any(tok in low for tok in ("qwen3", "deepseek-r1", "qwq", "gpt-oss"))


def _is_think_unsupported_error(err: Exception) -> bool:
    low = str(err).lower()
    return "think" in low and ("400" in low or "invalid" in low or "unsupported" in low or "unknown" in low)


def ollama_chat(
    base_url: str,
    model: str,
    system_instruction: str,
    history_turns: list[dict[str, str]] | None,
    user_prompt: str,
    tools: list[Callable[..., Any]] | None = None,
    on_tool_event: Callable[[str], None] | None = None,
    max_tool_hops: int = 5,
    timeout: float = 45.0,
    max_tokens: int = 0,
    trace_meta: dict[str, Any] | None = None,
    disable_thinking: bool = True,
) -> str:
    """Run an offline Ollama chat completion with automatic local tool calling."""
    messages = _build_ollama_messages(system_instruction, history_turns, user_prompt)
    schemas, tool_map = build_ollama_tool_schemas(tools or [])
    use_tools = bool(schemas)
    send_think_false = bool(disable_thinking and _is_thinking_model(model))
    loop_guard = ToolLoopGuard()

    for _hop in range(max(1, int(max_tool_hops))):
        options: dict[str, Any] = {"temperature": 0.7}
        if max_tokens > 0:
            options["num_predict"] = int(max_tokens)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "keep_alive": "15m",
            "options": options,
        }
        if send_think_false:
            payload["think"] = False
        if use_tools and schemas:
            payload["tools"] = schemas

        try:
            resp = _post_ollama_chat(base_url, payload, timeout=timeout, stream=False)
        except Exception as exc:
            if send_think_false and _is_think_unsupported_error(exc):
                send_think_false = False
                continue
            if use_tools and _is_tools_unsupported_error(exc):
                use_tools = False
                continue
            raise

        if trace_meta is not None and isinstance(resp, dict):
            if resp.get("prompt_eval_count"):
                trace_meta["input_tokens"] = trace_meta.get("input_tokens", 0) + int(resp["prompt_eval_count"])
            if resp.get("eval_count"):
                trace_meta["output_tokens"] = trace_meta.get("output_tokens", 0) + int(resp["eval_count"])

        msg = resp.get("message") if isinstance(resp, dict) else {}
        if not isinstance(msg, dict):
            msg = {}
        tool_calls = msg.get("tool_calls") if isinstance(msg.get("tool_calls"), list) else []
        content = strip_thinking_tags(str(msg.get("content") or ""))

        if tool_calls and use_tools:
            messages.append(msg)
            for tc in tool_calls:
                if not isinstance(tc, dict):
                    continue
                fn_obj = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                t_name = str(fn_obj.get("name") or tc.get("name") or "").strip()
                t_args = fn_obj.get("arguments", tc.get("arguments", {}))
                if not t_name:
                    continue
                if t_name == "handoff_to_cloud":
                    raw_reason = ""
                    if isinstance(t_args, dict):
                        raw_reason = str(t_args.get("reason") or "")
                    elif isinstance(t_args, str):
                        try:
                            raw_reason = str(json.loads(t_args).get("reason") or "")
                        except Exception:  # noqa: BLE001
                            raw_reason = t_args
                    _execute_tool_call(
                        tool_map,
                        t_name,
                        t_args,
                        on_tool_event=on_tool_event,
                        loop_guard=loop_guard,
                        trace_meta=trace_meta,
                    )
                    raise CloudHandoffRequested(raw_reason or "Local model requested cloud handoff.")
                tool_output = _execute_tool_call(
                    tool_map,
                    t_name,
                    t_args,
                    on_tool_event=on_tool_event,
                    loop_guard=loop_guard,
                    trace_meta=trace_meta,
                )
                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "content": tool_output,
                    "name": t_name,
                }
                if tc.get("id"):
                    tool_msg["tool_call_id"] = tc["id"]
                messages.append(tool_msg)
            continue

        if content:
            return content
        return "[neutral] Done! Anything else you want?"

    return "[neutral] Done! Anything else you want?"


def ollama_chat_stream(
    base_url: str,
    model: str,
    system_instruction: str,
    history_turns: list[dict[str, str]] | None,
    user_prompt: str,
    tools: list[Callable[..., Any]] | None = None,
    on_tool_event: Callable[[str], None] | None = None,
    max_tool_hops: int = 5,
    timeout: float = 45.0,
    max_tokens: int = 0,
    trace_meta: dict[str, Any] | None = None,
    disable_thinking: bool = True,
) -> Iterator[str]:
    """Stream Ollama NDJSON reply chunks incrementally while supporting multi-hop tool calls."""
    messages = _build_ollama_messages(system_instruction, history_turns, user_prompt)
    schemas, tool_map = build_ollama_tool_schemas(tools or [])
    use_tools = bool(schemas)
    send_think_false = bool(disable_thinking and _is_thinking_model(model))
    emitted_any = False
    loop_guard = ToolLoopGuard()

    for _hop in range(max(1, int(max_tool_hops))):
        options: dict[str, Any] = {"temperature": 0.7}
        if max_tokens > 0:
            options["num_predict"] = int(max_tokens)
        stream_payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "keep_alive": "15m",
            "options": options,
        }
        if send_think_false:
            stream_payload["think"] = False
        if use_tools and schemas:
            stream_payload["tools"] = schemas

        try:
            resp = _post_ollama_chat(base_url, stream_payload, timeout=timeout, stream=True)
        except Exception as exc:
            if send_think_false and _is_think_unsupported_error(exc):
                send_think_false = False
                continue
            if use_tools and _is_tools_unsupported_error(exc):
                use_tools = False
                continue
            raise

        in_think = False
        pending = ""
        collected_calls: list[dict[str, Any]] = []
        raw_content_parts: list[str] = []

        try:
            while True:
                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = obj.get("message") if isinstance(obj, dict) else {}
                if isinstance(msg, dict):
                    chunk_calls = msg.get("tool_calls")
                    if isinstance(chunk_calls, list) and chunk_calls and use_tools:
                        collected_calls.extend([tc for tc in chunk_calls if isinstance(tc, dict)])
                    chunk = str(msg.get("content") or "")
                    if chunk:
                        raw_content_parts.append(chunk)
                        if not collected_calls:
                            pending += chunk
                            while pending:
                                low = pending.lower()
                                if in_think:
                                    end_idx = low.find("</think>")
                                    if end_idx < 0:
                                        pending = ""
                                        break
                                    pending = pending[end_idx + len("</think>") :]
                                    in_think = False
                                else:
                                    start_idx = low.find("<think>")
                                    if start_idx >= 0:
                                        before = pending[:start_idx]
                                        if before:
                                            emitted_any = True
                                            yield before
                                        pending = pending[start_idx + len("<think>") :]
                                        in_think = True
                                    else:
                                        if "<" in pending[max(0, len(pending) - 8) :]:
                                            safe_cut = pending.rfind("<")
                                            if safe_cut > 0:
                                                emitted_any = True
                                                yield pending[:safe_cut]
                                                pending = pending[safe_cut:]
                                            break
                                        emitted_any = True
                                        yield pending
                                        pending = ""
                if isinstance(obj, dict) and obj.get("done"):
                    if hasattr(resp, "mark_finished"):
                        resp.mark_finished()
                    if trace_meta is not None:
                        if obj.get("prompt_eval_count"):
                            trace_meta["input_tokens"] = trace_meta.get("input_tokens", 0) + int(obj["prompt_eval_count"])
                        if obj.get("eval_count"):
                            trace_meta["output_tokens"] = trace_meta.get("output_tokens", 0) + int(obj["eval_count"])
                    break
            if pending and not in_think and not collected_calls:
                cleaned_tail = strip_thinking_tags(pending)
                if cleaned_tail:
                    emitted_any = True
                    yield cleaned_tail
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

        if collected_calls and use_tools:
            messages.append(
                {
                    "role": "assistant",
                    "content": "".join(raw_content_parts),
                    "tool_calls": collected_calls,
                }
            )
            for tc in collected_calls:
                fn_obj = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                t_name = str(fn_obj.get("name") or tc.get("name") or "").strip()
                t_args = fn_obj.get("arguments", tc.get("arguments", {}))
                if not t_name:
                    continue
                if t_name == "handoff_to_cloud":
                    raw_reason = ""
                    if isinstance(t_args, dict):
                        raw_reason = str(t_args.get("reason") or "")
                    elif isinstance(t_args, str):
                        try:
                            raw_reason = str(json.loads(t_args).get("reason") or "")
                        except Exception:  # noqa: BLE001
                            raw_reason = t_args
                    _execute_tool_call(
                        tool_map,
                        t_name,
                        t_args,
                        on_tool_event=on_tool_event,
                        loop_guard=loop_guard,
                        trace_meta=trace_meta,
                    )
                    raise CloudHandoffRequested(raw_reason or "Local model requested cloud handoff.")
                tool_output = _execute_tool_call(
                    tool_map,
                    t_name,
                    t_args,
                    on_tool_event=on_tool_event,
                    loop_guard=loop_guard,
                    trace_meta=trace_meta,
                )
                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "content": tool_output,
                    "name": t_name,
                }
                if tc.get("id"):
                    tool_msg["tool_call_id"] = tc["id"]
                messages.append(tool_msg)
            continue

        if not emitted_any:
            yield "[neutral] Done! Anything else you want?"
        return

    if not emitted_any:
        yield "[neutral] Done! Anything else you want?"


def ollama_extract_json(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 12.0,
) -> Any:
    """Ask a local Ollama model for structured JSON (used by offline auto-memory extraction)."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
    }
    resp = _post_ollama_chat(base_url, payload, timeout=timeout, stream=False)
    msg = resp.get("message") if isinstance(resp, dict) else {}
    raw_text = strip_thinking_tags(str(msg.get("content") or "")) if isinstance(msg, dict) else ""
    if not raw_text:
        return []
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        m = re.search(r"(\[.*\]|\{.*\})", raw_text, flags=re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                return []
        return []
