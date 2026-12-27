"""Windows UIA & OCR element inspection, verified WhatsApp automation, and GUI input tools."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

from memory_store import resolve_contact_phone

from . import win_input as _win
from . import safety_vision as _safety
from . import apps as _apps

def _find_and_click_via_uia(hwnd: int, button_names: tuple[str, ...]) -> str | None:
    """Query Windows UIAutomation on hwnd for a named button and click it."""
    targets = {n.strip().lower() for n in button_names if n}
    if not targets:
        return None
    for el in _uia_inspect_elements(hwnd):
        norm = str(el.get("name", "")).strip().lower()
        if norm in targets:
            width = int(el.get("right", 0)) - int(el.get("left", 0))
            height = int(el.get("bottom", 0)) - int(el.get("top", 0))
            if width >= 18 and height >= 14:
                _win._click_screen_point(int(el["cx"]), int(el["cy"]))
                return norm
    return None


def _find_and_click_via_ocr(rect: tuple[int, int, int, int], target_word: str = "play") -> bool:
    """Capture window screenshot and locate target_word via Windows.Media.Ocr to click it."""
    left, top, right, bottom = rect
    width = right - left
    height = bottom - top
    if width < 200 or height < 200:
        return False

    tmp_fd, tmp_path = tempfile.mkstemp(prefix="jarvis_ocr_", suffix=".png")
    os.close(tmp_fd)
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        img.save(tmp_path, format="PNG")

        escaped_path = tmp_path.replace("'", "''")
        ps_script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
function AwaitWinRT($asyncOp, $resultType) {{
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1
    }})[0].MakeGenericMethod($resultType)
    $task = $asTask.Invoke($null, @($asyncOp))
    return $task.GetAwaiter().GetResult()
}}
$file = AwaitWinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{escaped_path}')) ([Windows.Storage.StorageFile])
$stream = AwaitWinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = AwaitWinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = AwaitWinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {{ exit 0 }}
$ocr = AwaitWinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()
foreach ($line in $ocr.Lines) {{
    foreach ($word in $line.Words) {{
        if ($word.Text.Trim().ToLowerInvariant() -eq '{target_word.lower()}') {{
            $r = $word.BoundingRect
            if ($r.Y -ge ({height} * 0.40) -and $r.X -le ({width} * 0.72)) {{
                $cx = [int][Math]::Round($r.X + $r.Width / 2.0)
                $cy = [int][Math]::Round($r.Y + $r.Height / 2.0)
                Write-Output "$cx|$cy"
                exit 0
            }}
        }}
    }}
}}
"""
        enc = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
        res = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (res.stdout or "").strip()
        if res.returncode == 0 and "|" in out:
            cx_rel, cy_rel = out.splitlines()[-1].split("|", 1)
            _win._click_screen_point(left + int(cx_rel), top + int(cy_rel))
            return True
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
    return False


def _uia_inspect_elements(hwnd: int) -> list[dict[str, Any]]:
    """Collect visible enabled UIA elements with bounds/centers in-process via pythonnet (PowerShell fallback)."""
    if sys.platform != "win32" or not hwnd:
        return []

    if _win._ensure_inproc_uia():
        try:
            try:
                ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:  # noqa: BLE001
                pass
            AutomationElement = _win._DOTNET_UIA_STATE["AutomationElement"]
            CacheRequest = _win._DOTNET_UIA_STATE["CacheRequest"]
            PropertyCondition = _win._DOTNET_UIA_STATE["PropertyCondition"]
            AndCondition = _win._DOTNET_UIA_STATE["AndCondition"]
            TreeScope = _win._DOTNET_UIA_STATE["TreeScope"]
            ValuePattern = _win._DOTNET_UIA_STATE["ValuePattern"]
            IntPtr = _win._DOTNET_UIA_STATE["IntPtr"]

            win = AutomationElement.FromHandle(IntPtr(int(hwnd)))
            if win is None:
                return []
            cr = CacheRequest()
            cr.TreeScope = TreeScope.Element
            cr.Add(AutomationElement.NameProperty)
            cr.Add(AutomationElement.ControlTypeProperty)
            cr.Add(AutomationElement.BoundingRectangleProperty)
            cr.Add(ValuePattern.Pattern)
            cr.Add(ValuePattern.ValueProperty)
            cond = AndCondition(
                PropertyCondition(AutomationElement.IsOffscreenProperty, False),
                PropertyCondition(AutomationElement.IsEnabledProperty, True),
            )
            tok = cr.Activate()
            try:
                desc = win.FindAll(TreeScope.Descendants, cond)
            finally:
                tok.Dispose()
            interactive_types = {
                "Button", "Edit", "TabItem", "MenuItem", "ListItem",
                "Hyperlink", "CheckBox", "RadioButton", "ComboBox",
                "TreeItem", "Document", "Slider",
            }
            elements: list[dict[str, Any]] = []
            for el in desc:
                if len(elements) >= 180:
                    break
                try:
                    c = el.Cached
                    r = c.BoundingRectangle
                    if r.IsEmpty or r.Width < 10 or r.Height < 10:
                        continue
                    name = re.sub(r"\s+", " ", (c.Name or "")).strip()
                    ctype = str(c.ControlType.ProgrammaticName or "").replace("ControlType.", "")
                    interactive = ctype in interactive_types
                    val = ""
                    if ctype == "Edit":
                        try:
                            vp = el.GetCachedPattern(ValuePattern.Pattern)
                            if vp is not None:
                                val = re.sub(r"\s+", " ", (vp.Cached.Value or "")).strip()[:80]
                        except Exception:  # noqa: BLE001
                            try:
                                vp = el.GetCurrentPattern(ValuePattern.Pattern)
                                if vp is not None:
                                    val = re.sub(r"\s+", " ", (vp.Current.Value or "")).strip()[:80]
                            except Exception:  # noqa: BLE001
                                pass
                    if not interactive and not name:
                        continue
                    if not name and not val and ctype != "Edit":
                        continue
                    elements.append(
                        {
                            "type": ctype,
                            "name": name,
                            "value": val,
                            "cx": int(round(r.Left + r.Width / 2.0)),
                            "cy": int(round(r.Top + r.Height / 2.0)),
                            "left": int(round(r.Left)),
                            "top": int(round(r.Top)),
                            "right": int(round(r.Right)),
                            "bottom": int(round(r.Bottom)),
                            "interactive": interactive,
                        }
                    )
                except Exception:  # noqa: BLE001
                    continue
            return elements
        except Exception:  # noqa: BLE001
            pass

    ps_script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class JarvisDpiScan {{
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
}}
'@
try {{ [void][JarvisDpiScan]::SetProcessDpiAwarenessContext([IntPtr](-4)) }} catch {{ try {{ [void][JarvisDpiScan]::SetProcessDPIAware() }} catch {{}} }}
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$win = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{hwnd})
if ($null -eq $win) {{ Write-Output '[]'; exit 0 }}
$desc = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$list = New-Object System.Collections.ArrayList
foreach ($el in $desc) {{
    if ($list.Count -ge 180) {{ break }}
    $c = $el.Current
    if ($c.IsOffscreen -or -not $c.IsEnabled) {{ continue }}
    $r = $c.BoundingRectangle
    if ($r.IsEmpty -or $r.Width -lt 10 -or $r.Height -lt 10) {{ continue }}
    $name = ($c.Name -replace "\\s+", " ").Trim()
    $ctype = $c.ControlType.ProgrammaticName -replace '^ControlType\\.', ''
    $interactive = @('Button','Edit','TabItem','MenuItem','ListItem','Hyperlink','CheckBox','RadioButton','ComboBox','TreeItem','Document','Slider') -contains $ctype
    $val = ''
    if ($ctype -eq 'Edit') {{
        try {{
            $vp = $null
            if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp) -and $null -ne $vp) {{
                $val = ($vp.Current.Value -replace "\\s+", " ").Trim()
                if ($val.Length -gt 80) {{ $val = $val.Substring(0, 80) }}
            }}
        }} catch {{}}
    }}
    if (-not $interactive -and [string]::IsNullOrWhiteSpace($name)) {{ continue }}
    if ([string]::IsNullOrWhiteSpace($name) -and [string]::IsNullOrWhiteSpace($val) -and $ctype -ne 'Edit') {{ continue }}
    $cx = [int][Math]::Round($r.Left + $r.Width / 2.0)
    $cy = [int][Math]::Round($r.Top + $r.Height / 2.0)
    [void]$list.Add([PSCustomObject]@{{
        type = $ctype
        name = $name
        value = $val
        cx = $cx
        cy = $cy
        left = [int][Math]::Round($r.Left)
        top = [int][Math]::Round($r.Top)
        right = [int][Math]::Round($r.Right)
        bottom = [int][Math]::Round($r.Bottom)
        interactive = $interactive
    }})
}}
if ($list.Count -eq 0) {{ Write-Output '[]' }} else {{ $list | ConvertTo-Json -Compress }}
"""
    enc = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=9,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw = (res.stdout or "").strip()
        if res.returncode == 0 and raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return [parsed]
            if isinstance(parsed, list):
                return parsed
    except Exception:  # noqa: BLE001
        pass
    return []


def _ocr_scan_window(rect: tuple[int, int, int, int]) -> list[dict[str, Any]]:
    """Run Windows.Media.Ocr over a window bounding box and return text + screen centers."""
    left, top, right, bottom = rect
    if right - left < 120 or bottom - top < 120:
        return []
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="jarvis_uiocr_", suffix=".png")
    os.close(tmp_fd)
    try:
        from PIL import ImageGrab

        try:
            img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        except OSError:
            img = ImageGrab.grab(bbox=(left, top, right, bottom))
        img.save(tmp_path, format="PNG")
        escaped_path = tmp_path.replace("'", "''")
        ps_script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
function AwaitWinRT($asyncOp, $resultType) {{
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1
    }})[0].MakeGenericMethod($resultType)
    $task = $asTask.Invoke($null, @($asyncOp))
    return $task.GetAwaiter().GetResult()
}}
$file = AwaitWinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{escaped_path}')) ([Windows.Storage.StorageFile])
$stream = AwaitWinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = AwaitWinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = AwaitWinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {{ Write-Output '[]'; exit 0 }}
$ocr = AwaitWinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()
$list = New-Object System.Collections.ArrayList
foreach ($line in $ocr.Lines) {{
    $t = ($line.Text -replace "\\s+", " ").Trim()
    if ([string]::IsNullOrWhiteSpace($t)) {{ continue }}
    $words = $line.Words
    if ($words.Count -eq 0) {{ continue }}
    $minX = 999999; $minY = 999999; $maxX = 0; $maxY = 0
    foreach ($w in $words) {{
        $r = $w.BoundingRect
        if ($r.X -lt $minX) {{ $minX = $r.X }}
        if ($r.Y -lt $minY) {{ $minY = $r.Y }}
        if (($r.X + $r.Width) -gt $maxX) {{ $maxX = $r.X + $r.Width }}
        if (($r.Y + $r.Height) -gt $maxY) {{ $maxY = $r.Y + $r.Height }}
    }}
    $cx = {left} + [int][Math]::Round(($minX + $maxX) / 2.0)
    $cy = {top} + [int][Math]::Round(($minY + $maxY) / 2.0)
    [void]$list.Add([PSCustomObject]@{{ text = $t; cx = $cx; cy = $cy }})
    if ($list.Count -ge 70) {{ break }}
}}
if ($list.Count -eq 0) {{ Write-Output '[]' }} else {{ $list | ConvertTo-Json -Compress }}
"""
        enc = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
        res = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        raw = (res.stdout or "").strip()
        if res.returncode == 0 and raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return [parsed]
            if isinstance(parsed, list):
                return parsed
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
    return []


def focus_app_window(app_or_title: str) -> str:
    """Bring an already-open application window to the foreground by name or title."""
    target = _win._resolve_target_window(app_or_title, wait_up_to=2.5)
    if target is None:
        return f"Could not find a visible window matching '{app_or_title}'."
    _hwnd, title, rect = target
    return f"Focused window '{title}' at bounds {rect}."


def inspect_app_ui(app_or_title: str = "", query: str = "") -> str:
    """Inspect clickable buttons, text boxes, tabs, and visible text inside the target or active app."""
    target = _win._resolve_target_window(app_or_title, wait_up_to=2.0)
    if target is None:
        return "No active application window found to inspect."
    hwnd, title, rect = target

    elements = _uia_inspect_elements(hwnd)
    needle = (query or "").strip().lower()
    if needle:
        filtered = [el for el in elements if needle in str(el.get("name", "")).lower()]
        prioritized = filtered if filtered else elements
    else:
        prioritized = sorted(elements, key=lambda el: (not bool(el.get("interactive")), str(el.get("type", ""))))

    lines: list[str] = [f"Window: {title} bounds={rect}"]
    for el in prioritized[:36]:
        name = str(el.get("name") or "(unnamed)")
        val = str(el.get("value") or "").strip()
        val_note = f' value="{val[:40]}"' if val else ""
        lines.append(f"- [{el.get('type', 'Item')}] \"{name[:60]}\"{val_note} at ({el.get('cx')}, {el.get('cy')})")

    need_ocr = len(prioritized) < 8 or (needle and not any(needle in str(e.get("name", "")).lower() for e in prioritized))
    if need_ocr:
        ocr_items = _ocr_scan_window(rect)
        if needle:
            matched_ocr = [o for o in ocr_items if needle in str(o.get("text", "")).lower()]
            ocr_show = matched_ocr or ocr_items
        else:
            ocr_show = ocr_items
        if ocr_show:
            lines.append("Visible OCR text lines:")
            for o in ocr_show[:24]:
                lines.append(f"- [Text] \"{str(o.get('text', ''))[:65]}\" at ({o.get('cx')}, {o.get('cy')})")

    return "\n".join(lines)


def _edit_box_rects(elements: list[dict[str, Any]]) -> list[tuple[int, int, int, int]]:
    """Return screen bounding boxes of Edit input controls so typed search queries aren't mistaken for results."""
    rects: list[tuple[int, int, int, int]] = []
    for el in elements:
        if str(el.get("type", "")) == "Edit" and all(k in el for k in ("left", "top", "right", "bottom")):
            rects.append((int(el["left"]), int(el["top"]), int(el["right"]), int(el["bottom"])))
    return rects


def _point_in_rects(x: int, y: int, rects: list[tuple[int, int, int, int]], pad: int = 4) -> bool:
    for l, t, r, b in rects:
        if (l - pad) <= x <= (r + pad) and (t - pad) <= y <= (b + pad):
            return True
    return False


def _normalize_phone_digits(raw: str) -> str | None:
    """Normalize a spoken/typed phone string to international WhatsApp digits, or None if not a number."""
    txt = (raw or "").strip()
    if not txt or re.search(r"[a-zA-Z]", txt):
        return None
    digits = re.sub(r"\D", "", txt)
    if len(digits) < 7 or len(digits) > 15:
        return None
    cc = os.getenv("JARVIS_DEFAULT_COUNTRY_CODE", "91").strip("+ ") or "91"
    if txt.startswith("+") or len(digits) > 11:
        return digits
    if len(digits) == 11 and digits.startswith("0"):
        return cc + digits[1:]
    if len(digits) == 10:
        return cc + digits
    return digits


def _match_target_text(target: str, candidate_text: str, digits: str | None = None) -> bool:
    """Check whether candidate_text cleanly matches target name or phone digits."""
    cand = (candidate_text or "").strip()
    if not cand:
        return False
    if digits:
        cand_digits = re.sub(r"\D", "", cand)
        tail10 = digits[-10:] if len(digits) >= 10 else digits
        if tail10 and len(tail10) >= 7 and tail10 in cand_digits:
            return True
    tgt = " ".join((target or "").strip().lower().split())
    if not tgt:
        return False
    cand_low = " ".join(cand.lower().split())
    if tgt in cand_low:
        return True
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", tgt) if len(tok) >= 2]
    return bool(tokens) and all(tok in cand_low for tok in tokens)


def click_ui_element(
    element_text: str,
    app_or_title: str = "",
    double_click: bool = False,
    element_type: str = "",
) -> str:
    """Find and click a UI button, list row, link, or input box by name inside the target app.

    By default, avoids clicking an Edit search input box just because it holds your typed query;
    pass element_type='edit' when you explicitly want to focus an Edit text box.
    """
    needle = (element_text or "").strip().lower()
    if not needle:
        return "Tell me which button or UI label to click."

    target = _win._resolve_target_window(app_or_title, wait_up_to=2.0)
    if target is None:
        return "No target window found."
    hwnd, title, rect = target

    elements = _uia_inspect_elements(hwnd)
    edit_rects = _edit_box_rects(elements)
    want_type = (element_type or "").strip().lower()
    digits = _normalize_phone_digits(element_text)

    def _matches_el(el: dict[str, Any], exact: bool) -> bool:
        nm = str(el.get("name", "")).strip()
        val = str(el.get("value", "")).strip()
        if exact:
            return nm.lower() == needle or val.lower() == needle
        return _match_target_text(element_text, nm, digits) or _match_target_text(element_text, val, digits)

    exact_uia = [el for el in elements if _matches_el(el, exact=True)]
    partial_uia = [el for el in elements if _matches_el(el, exact=False)]
    all_hits = exact_uia or partial_uia

    if want_type:
        typed_hits = [el for el in all_hits if want_type in str(el.get("type", "")).lower()]
        non_edit_hits = typed_hits
        edit_only_hits: list[dict[str, Any]] = []
    else:
        non_edit_hits = [el for el in all_hits if str(el.get("type", "")) != "Edit"]
        edit_only_hits = [el for el in all_hits if str(el.get("type", "")) == "Edit"]

    if non_edit_hits:
        non_edit_hits.sort(
            key=lambda el: (
                not bool(el.get("interactive")),
                str(el.get("type", "")) not in ("ListItem", "Button", "Hyperlink", "MenuItem", "TabItem"),
                len(str(el.get("name", ""))),
            )
        )
        chosen = non_edit_hits[0]
        cx, cy = int(chosen["cx"]), int(chosen["cy"])
        _win._focus_window(hwnd)
        time.sleep(0.05)
        _win._click_screen_point(cx, cy, button="left", double_click=double_click)
        return f"Clicked [{chosen.get('type')}] '{chosen.get('name')}' at ({cx}, {cy}) in {title}."

    ocr_items = _ocr_scan_window(rect)
    filtered_ocr = [
        o
        for o in ocr_items
        if want_type == "edit" or not _point_in_rects(int(o.get("cx", -1)), int(o.get("cy", -1)), edit_rects)
    ]
    exact_ocr = [o for o in filtered_ocr if str(o.get("text", "")).strip().lower() == needle]
    partial_ocr = [
        o for o in filtered_ocr if _match_target_text(element_text, str(o.get("text", "")), digits)
    ]
    ocr_hits = exact_ocr or partial_ocr
    if ocr_hits:
        ocr_hits.sort(key=lambda o: len(str(o.get("text", ""))))
        chosen = ocr_hits[0]
        cx, cy = int(chosen["cx"]), int(chosen["cy"])
        _win._focus_window(hwnd)
        time.sleep(0.05)
        _win._click_screen_point(cx, cy, button="left", double_click=double_click)
        return f"Clicked OCR text '{chosen.get('text')}' at ({cx}, {cy}) in {title}."

    if edit_only_hits and want_type != "edit":
        return (
            f"WARNING: Only found input box [Edit] containing '{element_text}' in {title} — "
            "no clickable result row/button matched outside the search box. Do NOT type or send yet; "
            "use wait_seconds(), inspect_app_ui(), or whatsapp_action() for chats."
        )

    return (
        f"Could not find '{element_text}' in {title} via UIA or OCR. "
        "Try inspect_app_ui() or find_on_screen_with_vision(goal, click_immediately=True)."
    )


def verify_active_screen(expected_text: str, app_or_title: str = "") -> str:
    """Verify whether expected_text (name, phone number, heading, or tab) is visibly open outside input boxes."""
    needle = (expected_text or "").strip()
    if not needle:
        return "Provide expected_text to verify on screen."
    target = _win._resolve_target_window(app_or_title, wait_up_to=1.5)
    if target is None:
        return "NOT_VERIFIED: No active window found."
    hwnd, title, rect = target
    digits = _normalize_phone_digits(needle)

    if _match_target_text(needle, title, digits):
        return f"VERIFIED: Window title '{title}' matches '{needle}'."

    elements = _uia_inspect_elements(hwnd)
    edit_rects = _edit_box_rects(elements)
    for el in elements:
        if str(el.get("type", "")) == "Edit":
            continue
        nm = str(el.get("name", ""))
        if _match_target_text(needle, nm, digits):
            return (
                f"VERIFIED: '{needle}' is visible in [{el.get('type')}] "
                f"'{nm[:60]}' at ({el.get('cx')}, {el.get('cy')}) inside '{title}'."
            )

    ocr_items = _ocr_scan_window(rect)
    for o in ocr_items:
        cx, cy = int(o.get("cx", 0)), int(o.get("cy", 0))
        if _point_in_rects(cx, cy, edit_rects):
            continue
        txt = str(o.get("text", ""))
        if _match_target_text(needle, txt, digits):
            return f"VERIFIED: '{needle}' is visible on screen ('{txt[:60]}') in '{title}'."

    return (
        f"NOT_VERIFIED: '{needle}' was NOT found on screen outside search/input boxes in '{title}'. "
        "STOP before typing or sending anything so it does not go to the wrong chat or page."
    )


def _ensure_whatsapp_window(wait_up_to: float = 4.5) -> tuple[int, str, tuple[int, int, int, int]] | None:
    target = _win._resolve_target_window("WhatsApp", wait_up_to=1.0)
    if target is None:
        _apps.open_application("WhatsApp")
        target = _win._resolve_target_window("WhatsApp", wait_up_to=wait_up_to)
    return target


def _scan_whatsapp_regions(
    hwnd: int,
    rect: tuple[int, int, int, int],
) -> dict[str, Any]:
    """Read WhatsApp right-pane header, error banners, sidebar edits, and message composer."""
    left, top, right, bottom = rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    elements = _uia_inspect_elements(hwnd)
    edit_rects = _edit_box_rects(elements)
    ocr_items = _ocr_scan_window(rect)

    right_x_min = left + int(width * 0.28)
    header_y_max = top + int(min(210, height * 0.28))
    composer_y_min = bottom - int(min(200, height * 0.28))

    header_parts: list[str] = []
    error_hits: list[str] = []
    send_btn: dict[str, Any] | None = None
    composer_edit: dict[str, Any] | None = None
    sidebar_search_edit: dict[str, Any] | None = None

    error_phrases = (
        "shared via url is invalid",
        "phone number shared via",
        "isn't on whatsapp",
        "not on whatsapp",
        "couldn't find",
        "no results",
    )

    for el in elements:
        etype = str(el.get("type", ""))
        name = str(el.get("name", ""))
        val = str(el.get("value", ""))
        cx, cy = int(el.get("cx", 0)), int(el.get("cy", 0))
        combined = f"{name} {val}".lower()
        if any(ep in combined for ep in error_phrases):
            error_hits.append(name or val)

        if etype == "Edit":
            if cy >= composer_y_min and cx >= right_x_min:
                composer_edit = el
            elif cx < right_x_min and (top + 35) <= cy <= (top + 230):
                if sidebar_search_edit is None or "search" in combined:
                    sidebar_search_edit = el
        else:
            if cx >= right_x_min and top <= cy <= header_y_max and name:
                header_parts.append(name)
            if etype == "Button" and cy >= composer_y_min and cx >= right_x_min:
                if "send" in name.lower():
                    send_btn = el

    for o in ocr_items:
        txt = str(o.get("text", "")).strip()
        if not txt:
            continue
        cx, cy = int(o.get("cx", 0)), int(o.get("cy", 0))
        low = txt.lower()
        if any(ep in low for ep in error_phrases):
            error_hits.append(txt)
        if not _point_in_rects(cx, cy, edit_rects):
            if cx >= right_x_min and top <= cy <= header_y_max:
                header_parts.append(txt)

    return {
        "elements": elements,
        "edit_rects": edit_rects,
        "ocr": ocr_items,
        "header_text": " | ".join(dict.fromkeys(header_parts)),
        "errors": error_hits,
        "send_btn": send_btn,
        "composer": composer_edit,
        "sidebar_search": sidebar_search_edit,
    }


def _send_verified_whatsapp_composer(
    hwnd: int,
    rect: tuple[int, int, int, int],
    message: str,
    send: bool,
    recipient_label: str,
) -> str:
    """Focus bottom-right message composer explicitly, type message (unless already prefilled), and optionally send."""
    if not message.strip():
        return f"Opened WhatsApp chat for '{recipient_label}' cleanly."

    left, top, right, bottom = rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    state = _scan_whatsapp_regions(hwnd, rect)
    composer = state["composer"]
    comp_val = str((composer or {}).get("value", "") or (composer or {}).get("name", "")).strip().lower()

    if composer is not None:
        _win._focus_window(hwnd)
        time.sleep(0.05)
        _win._click_screen_point(int(composer["cx"]), int(composer["cy"]))
        time.sleep(0.12)
    else:
        # Click inside standard WhatsApp Desktop bottom-right composer area cleanly.
        fallback_x = left + int(width * 0.62)
        fallback_y = bottom - 52
        _win._focus_window(hwnd)
        time.sleep(0.05)
        _win._click_screen_point(fallback_x, fallback_y)
        time.sleep(0.12)

    if message.strip().lower() not in comp_val:
        _win._send_unicode_text(message)
        time.sleep(0.12)

    if not send:
        return f"Opened WhatsApp chat for '{recipient_label}' and typed your message in the composer without sending."

    # Re-scan to prefer clicking the actual UIA Send button cleanly over blind Enter.
    after_type = _scan_whatsapp_regions(hwnd, rect)
    send_btn = after_type["send_btn"]
    if send_btn is not None:
        _win._click_screen_point(int(send_btn["cx"]), int(send_btn["cy"]))
    else:
        _win._press_virtual_key(0x0D)
    return f"Verified WhatsApp chat for '{recipient_label}' and sent: {message}"


def whatsapp_action(recipient: str, message: str = "", send: bool = False) -> str:
    """Open a specific WhatsApp chat by phone number or contact/group name safely, verify the opened chat header, and optionally type/send a message.

    NEVER sends to another group/chat if the target recipient could not be verified.
    """
    if sys.platform != "win32":
        return "WhatsApp desktop automation is only supported on Windows."
    target_who = (recipient or "").strip()
    if not target_who:
        return "Tell me which phone number or WhatsApp contact/group name to open."

    if send and message.strip():
        guarded = _safety._maybe_defer_sensitive_action(
            "whatsapp_send",
            f"Send WhatsApp to {target_who}: \"{message.strip()[:80]}\"?",
            lambda: whatsapp_action(recipient=recipient, message=message, send=send),
        )
        if guarded is not None:
            return guarded

    digits = _normalize_phone_digits(target_who)
    resolved_alias_name = ""
    if digits is None:
        remembered = resolve_contact_phone(target_who)
        if remembered is not None:
            saved_name, saved_phone = remembered
            alias_digits = _normalize_phone_digits(saved_phone)
            if alias_digits is not None:
                digits = alias_digits
                resolved_alias_name = saved_name

    def _matches_recipient_header(candidate_header: str) -> bool:
        if _match_target_text(target_who, candidate_header, digits):
            return True
        if resolved_alias_name and _match_target_text(resolved_alias_name, candidate_header, digits):
            return True
        return False

    display_target = (
        f"{resolved_alias_name} ({digits[-10:]})"
        if resolved_alias_name and digits
        else target_who
    )

    win = _ensure_whatsapp_window()
    if win is None:
        return "WhatsApp Desktop isn't open or installed cleanly."
    hwnd, _title, rect = win
    before = _scan_whatsapp_regions(hwnd, rect)
    before_header = before["header_text"]

    # Path A: Phone number (direct or resolved from remembered contact) -> deterministic whatsapp://send URI.
    if digits is not None:
        try:
            url = f"whatsapp://send?phone={digits}"
            os.startfile(url)  # type: ignore[attr-defined]
        except OSError:
            url = ""

        # Wait for WhatsApp to switch chats cleanly (or pop an error modal).
        deadline = time.monotonic() + 3.5
        after = before
        while time.monotonic() < deadline:
            time.sleep(0.5)
            refreshed = _win._resolve_target_window("WhatsApp", wait_up_to=0.5)
            if refreshed is not None:
                hwnd, _title, rect = refreshed
            after = _scan_whatsapp_regions(hwnd, rect)
            if after["errors"]:
                break
            if _matches_recipient_header(after["header_text"]):
                break
            if before_header and after["header_text"] and after["header_text"] != before_header:
                break

        if after["errors"]:
            return (
                f"WhatsApp reported an error opening '{display_target}' ({after['errors'][0]}). "
                "Aborted safely without typing or sending to any other chat."
            )

        header_ok = _matches_recipient_header(after["header_text"]) or (
            after["composer"] is not None
            and bool(after["header_text"])
            and after["header_text"] != before_header
        )
        if header_ok:
            return _send_verified_whatsapp_composer(hwnd, rect, message, send, display_target)

        # Fallback: try searching sidebar using tail 10 digits or alias name in case deep-link didn't switch.
        target_who_search = resolved_alias_name or digits[-10:]
    else:
        if _matches_recipient_header(before_header):
            return _send_verified_whatsapp_composer(hwnd, rect, message, send, display_target)
        target_who_search = target_who

    # Path B: Contact / Group name (or fallback search) -> search left sidebar, click verified row, verify right header.
    state = _scan_whatsapp_regions(hwnd, rect)
    left, top, right, bottom = rect
    width = max(1, right - left)
    search_box = state["sidebar_search"]
    _win._focus_window(hwnd)
    time.sleep(0.1)

    if search_box is not None:
        _win._click_screen_point(int(search_box["cx"]), int(search_box["cy"]))
        search_bottom = int(search_box.get("bottom", top + 165))
    else:
        # Focus WhatsApp search sidebar safely; fall back to clicking top-left search bar region.
        _win._click_screen_point(left + min(190, int(width * 0.18)), top + 108)
        search_bottom = top + 145

    time.sleep(0.15)
    _win._send_key_combo(["ctrl", "a"])
    time.sleep(0.05)
    _win._press_virtual_key(0x08)
    time.sleep(0.05)
    _win._send_unicode_text(target_who_search)
    time.sleep(1.0)

    search_state = _scan_whatsapp_regions(hwnd, rect)
    if search_state["errors"]:
        return f"Could not find WhatsApp chat '{display_target}' — aborted without messaging another chat."

    sidebar_max_x = left + int(width * 0.43)
    best_row: tuple[int, int, str] | None = None

    # 1. Check UIA non-Edit list rows in sidebar BELOW search box.
    for el in search_state["elements"]:
        if str(el.get("type", "")) == "Edit":
            continue
        cx, cy = int(el.get("cx", 0)), int(el.get("cy", 0))
        if cx <= sidebar_max_x and (search_bottom + 8) <= cy <= (bottom - 20):
            nm = str(el.get("name", ""))
            if _matches_recipient_header(nm):
                best_row = (cx, cy, nm)
                break

    # 2. Fallback to OCR inside sidebar results BELOW search box (never clicking search box itself).
    if best_row is None:
        for o in search_state["ocr"]:
            cx, cy = int(o.get("cx", 0)), int(o.get("cy", 0))
            if _point_in_rects(cx, cy, search_state["edit_rects"]):
                continue
            if cx <= sidebar_max_x and (search_bottom + 8) <= cy <= (bottom - 20):
                txt = str(o.get("text", ""))
                if _matches_recipient_header(txt):
                    best_row = (cx, cy, txt)
                    break

    if best_row is None:
        _win._press_virtual_key(0x1B)  # Clear search cleanly
        return (
            f"Could not find any WhatsApp chat matching '{display_target}' in search results — "
            "aborted safely without sending anything to another chat or group."
        )

    rx, ry, rlabel = best_row
    _win._click_screen_point(rx, ry)
    time.sleep(0.8)

    opened_state = _scan_whatsapp_regions(hwnd, rect)
    if not _matches_recipient_header(opened_state["header_text"]):
        return (
            f"Clicked '{rlabel}', but opened chat header ('{opened_state['header_text'] or 'unknown'}') "
            f"did not verify as '{display_target}'. Stopped safely before typing or sending."
        )

    return _send_verified_whatsapp_composer(hwnd, rect, message, send, display_target)


def click_screen(x: int, y: int, button: str = "left", double_click: bool = False) -> str:
    """Click exact screen coordinates (x, y) using 'left' or 'right' mouse button."""
    if sys.platform != "win32":
        return "Screen click is only supported on Windows."
    try:
        _win._click_screen_point(int(x), int(y), button=button, double_click=double_click)
        kind = "Double-clicked" if (double_click and button != "right") else f"{button.title()}-clicked"
        return f"{kind} at ({int(x)}, {int(y)})."
    except Exception as exc:  # noqa: BLE001
        return f"Mouse click failed: {exc}"


def type_text_input(
    text: str,
    press_enter: bool = False,
    clear_first: bool = False,
    target_field: str = "",
) -> str:
    """Type text into the focused input box (or click target_field first), optionally clearing or pressing Enter."""
    if sys.platform != "win32":
        return "Keyboard typing is only supported on Windows."
    if target_field and target_field.strip():
        tf = target_field.strip()
        click_msg = click_ui_element(tf, element_type="edit")
        if click_msg.startswith(("Could not find", "WARNING:")):
            click_msg = click_ui_element(tf)
        if click_msg.startswith(("Could not find", "WARNING:")):
            return click_msg
        time.sleep(0.15)
    if clear_first:
        _win._send_key_combo(["ctrl", "a"])
        time.sleep(0.05)
        _win._press_virtual_key(0x08)
        time.sleep(0.05)
    if text:
        _win._send_unicode_text(text)
    if press_enter:
        time.sleep(0.06)
        _win._press_virtual_key(0x0D)
    return f"Typed '{text[:60]}'" + (" and pressed Enter." if press_enter else ".")


def press_keyboard_shortcut(keys: str) -> str:
    """Press a keyboard key or shortcut combination such as 'ctrl+l', 'ctrl+f', 'enter', 'tab', 'esc', or 'alt+left'."""
    if sys.platform != "win32":
        return "Keyboard shortcuts are only supported on Windows."
    parts = [p.strip() for p in re.split(r"[+\s]+", (keys or "").strip()) if p.strip()]
    ok, desc = _win._send_key_combo(parts)
    if not ok:
        return desc
    return f"Pressed shortcut {desc}."


def scroll_screen(direction: str = "down", amount: int = 5, x: int = -1, y: int = -1) -> str:
    """Scroll vertically ('up' or 'down') inside the active window."""
    if sys.platform != "win32":
        return "Mouse scroll is only supported on Windows."
    steps = max(1, min(20, int(amount)))
    delta = steps if (direction or "down").strip().lower() == "up" else -steps
    px: int | None = None
    py: int | None = None
    if x >= 0 and y >= 0:
        px, py = int(x), int(y)
    else:
        target = _win._resolve_target_window("", wait_up_to=0.3)
        if target is not None:
            l, t, r, b = target[2]
            px, py = (l + r) // 2, (t + b) // 2
    _win._mouse_scroll(delta, px, py)
    return f"Scrolled {direction} by {steps}."


def wait_seconds(seconds: float = 1.5) -> str:
    """Pause briefly (0.1 to 8.0 seconds) so an app or page finishes loading before the next action."""
    bounded = max(0.1, min(8.0, float(seconds)))
    time.sleep(bounded)
    return f"Waited {bounded:.1f} seconds."
