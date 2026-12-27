"""Weather, Morning/Daily Briefing, Multi-Source Deep Research, AI Performance, and MCP tools.

Adapted from OpenJarvis workflows (morning_digest, deep_research, weather, mcp_adapter).
"""

from __future__ import annotations

from datetime import datetime
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from history_store import search_hud_history
from mcp_bridge import invoke_mcp_tool, list_all_mcp_tools
from memory_store import list_memory_entries
from routines_store import list_routine_entries, list_scheduled_alarms
from security_guard import sanitize_untrusted_tool_output
from trace_store import get_trace_summary

from . import productivity as _prod
from . import safety_vision as _safety
from . import system_power as _power

_WMO_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Light snow",
    80: "Rain showers",
    81: "Moderate showers",
    82: "Heavy showers",
    95: "Thunderstorm",
}

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_DDG_LINK_RE = re.compile(
    r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>',
    re.IGNORECASE,
)
_DDG_SNIPPET_RE = re.compile(
    r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)</a>|'
    r'<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)</div>',
    re.IGNORECASE,
)


def _fetch_json(url: str, timeout: float = 5.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "JarvisDesktop/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw) if raw else {}
    return parsed if isinstance(parsed, dict) else {}


def _detect_city_via_ip(timeout: float = 3.0) -> tuple[str, float | None, float | None]:
    try:
        info = _fetch_json("https://ipapi.co/json/", timeout=timeout)
        city = str(info.get("city") or "").strip()
        lat = info.get("latitude")
        lon = info.get("longitude")
        if city and lat is not None and lon is not None:
            return city, float(lat), float(lon)
    except Exception:  # noqa: BLE001
        pass
    return "", None, None


def get_weather(city: str = "") -> str:
    """Get live current weather conditions and today's high/low temperature for a city (or auto-detect location)."""
    target_city = (city or "").strip()
    lat: float | None = None
    lon: float | None = None
    resolved_label = target_city

    try:
        if target_city:
            geo_url = (
                "https://geocoding-api.open-meteo.com/v1/search?"
                + urllib.parse.urlencode({"name": target_city, "count": 1, "language": "en", "format": "json"})
            )
            geo = _fetch_json(geo_url, timeout=5.0)
            results = geo.get("results") or []
            if results:
                first = results[0]
                lat = float(first["latitude"])
                lon = float(first["longitude"])
                admin = str(first.get("admin1") or first.get("country") or "").strip()
                resolved_label = f"{first.get('name', target_city)}" + (f", {admin}" if admin else "")
        else:
            det_city, lat, lon = _detect_city_via_ip(timeout=3.5)
            resolved_label = det_city or "your area"

        if lat is None or lon is None:
            return f"Couldn't resolve coordinates for weather lookup ({target_city or 'auto-location'})."

        fc_url = (
            "https://api.open-meteo.com/v1/forecast?"
            + urllib.parse.urlencode(
                {
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 1,
                }
            )
        )
        fc = _fetch_json(fc_url, timeout=5.0)
        cur = fc.get("current") or {}
        daily = fc.get("daily") or {}
        temp = cur.get("temperature_2m")
        feels = cur.get("apparent_temperature")
        hum = cur.get("relative_humidity_2m")
        wind = cur.get("wind_speed_10m")
        code = int(cur.get("weather_code", -1)) if cur.get("weather_code") is not None else -1
        cond = _WMO_CODES.get(code, "Clear conditions")

        tmax = (daily.get("temperature_2m_max") or [None])[0]
        tmin = (daily.get("temperature_2m_min") or [None])[0]
        rain_p = (daily.get("precipitation_probability_max") or [None])[0]

        parts = [f"Weather in {resolved_label}: {cond}, {temp}°C"]
        if feels is not None:
            parts.append(f"(feels like {feels}°C)")
        if tmax is not None and tmin is not None:
            parts.append(f"High {tmax}°C / Low {tmin}°C")
        if hum is not None:
            parts.append(f"Humidity {hum}%")
        if wind is not None:
            parts.append(f"Wind {wind} km/h")
        if rain_p is not None and int(rain_p) > 0:
            parts.append(f"Rain chance {rain_p}%")
        return ", ".join(parts) + "."
    except Exception as exc:  # noqa: BLE001
        return f"Weather lookup is unavailable right now ({exc})."


def get_daily_briefing(city: str = "") -> str:
    """Compile a grounded Daily / Morning Briefing: weather, alarms, timers, notes, routines, phone alerts & laptop power."""
    now = datetime.now()
    sections: list[str] = [
        f"Daily Briefing for {now.strftime('%A, %B %d, %Y at %I:%M %p')}",
    ]

    # 1. Optional live weather (silently skip if completely offline/unreachable)
    try:
        weather_txt = get_weather(city=city)
        if not weather_txt.startswith(("Weather lookup is unavailable", "Couldn't resolve coordinates")):
            sections.append(f"WEATHER: {weather_txt}")
    except Exception:  # noqa: BLE001
        pass

    # 2. Scheduled alarms & active timers
    try:
        alarms = [a for a in list_scheduled_alarms() if a.get("enabled", True)]
        if alarms:
            al_items = [
                f"{a.get('label', 'Alarm')} at {a.get('time_display', a.get('time_24', ''))} ({a.get('repeat', 'once')})"
                for a in alarms[:5]
            ]
            sections.append("ALARMS: " + "; ".join(al_items))
    except Exception:  # noqa: BLE001
        pass

    try:
        timers_str = _power.list_active_timers()
        if "don't have any active timers" not in timers_str.lower():
            sections.append(f"TIMERS: {timers_str}")
    except Exception:  # noqa: BLE001
        pass

    # 3. Notes snippet
    try:
        notes_raw = _power.get_notes_text().strip()
        if notes_raw:
            snippet = notes_raw.splitlines()[:4]
            sections.append("NOTES: " + " | ".join(line.strip() for line in snippet if line.strip())[:240])
    except Exception:  # noqa: BLE001
        pass

    # 4. Saved custom routines count
    try:
        routines = list_routine_entries()
        if routines:
            rnames = [str(r.get("name", "")) for r in routines[:4] if r.get("name")]
            sections.append(f"ROUTINES ({len(routines)}): " + ", ".join(rnames))
    except Exception:  # noqa: BLE001
        pass

    # 5. Paired phone alerts (if bridge connected)
    bridge = _prod._LAN_SYNC_BRIDGE
    if bridge is not None and bridge.is_running():
        snap = bridge.get_phone_status_snapshot()
        notifs = list(snap.get("notifications") or [])
        if notifs:
            top = [
                f"[{n.get('app_name', 'App')}] {n.get('title', '')}: {str(n.get('text', ''))[:60]}"
                for n in notifs[:4]
            ]
            sections.append(f"PHONE NOTIFICATIONS ({len(notifs)}): " + "; ".join(top))

    # 6. Recent remembered facts/tasks
    try:
        mems = [m for m in list_memory_entries() if m.get("kind") == "fact"]
        if mems:
            recent = [str(m.get("value") or m.get("key", "")) for m in mems[-3:]]
            sections.append("REMEMBERED: " + "; ".join(recent))
    except Exception:  # noqa: BLE001
        pass

    # 7. Laptop power/system snapshot
    try:
        snap = _power.get_telemetry_snapshot()
        bat = snap.get("battery_percent")
        plugged = snap.get("battery_plugged")
        bat_desc = f"{bat}% ({'plugged in' if plugged else 'on battery'})" if bat is not None else "AC desktop"
        sections.append(f"SYSTEM: Battery {bat_desc}, CPU {snap.get('cpu_percent')}%, RAM {snap.get('ram_percent')}%.")
    except Exception:  # noqa: BLE001
        pass

    return "\n".join(sections)


def _strip_html(raw: str) -> str:
    txt = _HTML_TAG_RE.sub(" ", raw or "")
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


def _unwrap_ddg_href(href: str) -> str:
    if "uddg=" in href:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return qs["uddg"][0]
    if href.startswith("//"):
        return "https:" + href
    return href


def _search_duckduckgo_html(query: str, max_results: int = 4) -> list[dict[str, str]]:
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 JarvisDesktop/1.0"})
    with urllib.request.urlopen(req, timeout=6.0) as resp:
        body = resp.read().decode("utf-8", errors="replace")

    links = _DDG_LINK_RE.findall(body)
    snippets = _DDG_SNIPPET_RE.findall(body)
    out: list[dict[str, str]] = []
    for idx, (href, title_raw) in enumerate(links[:max_results]):
        title = _strip_html(title_raw)
        clean_url = _unwrap_ddg_href(html.unescape(href))
        snip = ""
        if idx < len(snippets):
            snip = _strip_html(snippets[idx][0] or snippets[idx][1])
        if title and clean_url:
            out.append({"title": title, "url": clean_url, "snippet": snip[:320]})
    return out


def _search_wikipedia_summary(topic: str) -> dict[str, str] | None:
    slug = urllib.parse.quote((topic or "").strip().replace(" ", "_"))
    if not slug:
        return None
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    try:
        data = _fetch_json(url, timeout=4.0)
    except Exception:  # noqa: BLE001
        return None
    extract = str(data.get("extract") or "").strip()
    title = str(data.get("title") or topic).strip()
    page_url = str((data.get("content_urls") or {}).get("desktop", {}).get("page") or "")
    if extract:
        return {"title": title, "url": page_url, "snippet": extract[:450]}
    return None


def deep_research(topic: str, include_local: bool = True, max_sources: int = 5) -> str:
    """Research a topic across local files/notes/history/memory and live web sources, returning cited findings."""
    q = (topic or "").strip()
    if not q:
        return "Tell me what topic you'd like me to research."

    limit = max(2, min(8, int(max_sources)))
    citations: list[str] = []
    local_notes: list[str] = []

    if include_local:
        try:
            mem_hit = _prod.recall_memory(q)
            if not mem_hit.startswith("No saved") and not mem_hit.startswith("I don't have"):
                local_notes.append(f"Memory matches:\n{mem_hit[:500]}")
        except Exception:  # noqa: BLE001
            pass

        try:
            hist_hits = search_hud_history(q, limit=4)
            if hist_hits:
                h_lines = [f"- [{h.get('sender', '')}] {str(h.get('text', ''))[:140]}" for h in hist_hits]
                local_notes.append("Past chat history:\n" + "\n".join(h_lines))
        except Exception:  # noqa: BLE001
            pass

        try:
            file_hits = _prod._search_files_internal(q, max_results=3)
            if file_hits:
                f_lines = [f"- {f['name']} ({f['path']})" for f in file_hits]
                local_notes.append("Matching local files:\n" + "\n".join(f_lines))
        except Exception:  # noqa: BLE001
            pass

    web_sources: list[dict[str, str]] = []
    try:
        web_sources.extend(_search_duckduckgo_html(q, max_results=limit))
    except Exception:  # noqa: BLE001
        pass

    if len(web_sources) < 2:
        wiki = _search_wikipedia_summary(q)
        if wiki is not None:
            web_sources.append(wiki)

    for idx, item in enumerate(web_sources[:limit], 1):
        title = item.get("title", "Source")
        url = item.get("url", "")
        snip = item.get("snippet", "")
        citations.append(f"[{idx}] {title} ({url})\n    {snip}")

    chunks: list[str] = [f"Research findings for '{q}':"]
    if local_notes:
        chunks.append("LOCAL CONTEXT:\n" + "\n\n".join(local_notes))
    if citations:
        chunks.append("WEB SOURCES:\n" + "\n".join(citations))
    elif not local_notes:
        chunks.append("No online results or matching local files were reachable right now.")

    raw_report = "\n\n".join(chunks)
    sanitized, _findings = sanitize_untrusted_tool_output("deep_research", raw_report)
    return sanitized


def get_ai_performance_report(window_hours: int = 24) -> str:
    """Summarize recent AI response speed, local Ollama vs Gemini usage, token volume, and estimated cost savings."""
    summary = get_trace_summary(window_hours=window_hours)
    total = int(summary["total_turns"])
    if total == 0:
        return f"No recorded AI turns in the last {summary['window_hours']} hours yet."
    return (
        f"Last {summary['window_hours']}h AI performance: {total} turn(s), "
        f"{summary['local_offload_pct']}% handled locally "
        f"({summary['local_turns']} local / {summary['cloud_turns']} cloud), "
        f"avg response {summary['avg_latency_ms']:.0f} ms, "
        f"tokens {summary['total_input_tokens'] + summary['total_output_tokens']:,}, "
        f"est. cloud cost ${summary['estimated_cost_usd']:.4f}, "
        f"est. local savings ${summary['estimated_savings_usd']:.4f}, "
        f"security flags {summary['security_warnings']}, loop guards {summary['loop_blocks']}."
    )


def list_mcp_tools() -> str:
    """List external tools discovered from configured local stdio MCP servers (mcp_servers.json)."""
    items = list_all_mcp_tools()
    if not items:
        return (
            "No external MCP servers configured yet. Add stdio server definitions to "
            "mcp_servers.json to extend JARVIS with MCP tools."
        )
    lines = [f"- {t['server']}.{t['name']}: {t['description']}" for t in items[:25]]
    return "Available MCP tools:\n" + "\n".join(lines)


def run_mcp_tool(server_name: str, tool_name: str, arguments_json: str = "{}") -> str:
    """Execute a tool on a configured external stdio MCP server cleanly."""
    raw_args = (arguments_json or "{}").strip()
    try:
        parsed_args = json.loads(raw_args) if raw_args else {}
    except json.JSONDecodeError:
        return "arguments_json must be valid JSON object text."
    if not isinstance(parsed_args, dict):
        return "arguments_json must decode to a JSON object."

    low_tool = (tool_name or "").strip().lower()
    if any(k in low_tool for k in ("delete", "remove", "drop", "write", "create", "send", "exec", "run")):
        guarded = _safety._maybe_defer_sensitive_action(
            "run_mcp_tool",
            f"Run MCP tool '{server_name}.{tool_name}'?",
            lambda: run_mcp_tool(server_name=server_name, tool_name=tool_name, arguments_json=arguments_json),
        )
        if guarded is not None:
            return guarded

    return invoke_mcp_tool(server_name=server_name, tool_name=tool_name, arguments=parsed_args)
