"""Music library indexing, ID3/Gemini language classification, and local/web media playback."""

from __future__ import annotations

import difflib
import json
import os
import random
import re
import sys
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

_RECENT_SONGS: list[str] = []

_AUDIO_EXTENSIONS = {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg", ".opus", ".wma"}

_MIN_SONG_BYTES = 300_000

_SKIP_SCAN_DIRS = {
    "windows",
    "program files",
    "program files (x86)",
    "appdata",
    "programdata",
    "$recycle.bin",
    "system volume information",
    "xboxgames",
    "riot games",
    "esupport",
    "mingw64",
    "git",
    "node_modules",
    "recovery",
    "perflogs",
    "whatsapp audio",
    "whatsapp voice notes",
    "android",
    "dcim",
    "pictures",
    "eclipse",
    "eclipse-workspace",
    "application data",
    "local settings",
    "my documents",
}


def _decode_id3_text(raw: bytes) -> str:
    """Decode an ID3v2 text information frame payload cleanly."""
    if not raw:
        return ""
    enc = raw[0]
    body = raw[1:]
    try:
        if enc == 0:
            text = body.decode("latin-1", errors="ignore")
        elif enc == 1:
            text = body.decode("utf-16", errors="ignore")
        elif enc == 2:
            text = body.decode("utf-16-be", errors="ignore")
        else:
            text = body.decode("utf-8", errors="ignore")
        return text.replace("\x00", "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _read_id3_tags(file_path: Path) -> dict[str, str]:
    """Read basic ID3v2 metadata (title, artist, album, genre, language) if present."""
    tags: dict[str, str] = {}
    try:
        with file_path.open("rb") as fh:
            header = fh.read(10)
            if len(header) < 10 or header[:3] != b"ID3":
                return tags
            major_ver = header[3]
            size = (
                ((header[6] & 0x7F) << 21)
                | ((header[7] & 0x7F) << 14)
                | ((header[8] & 0x7F) << 7)
                | (header[9] & 0x7F)
            )
            tag_data = fh.read(min(size, 4096))
    except OSError:
        return tags

    frame_map = {
        "TIT2": "title",
        "TPE1": "artist",
        "TALB": "album",
        "TCON": "genre",
        "TLAN": "language",
    }
    pos = 0
    limit = len(tag_data)
    while pos + 10 <= limit and major_ver >= 3:
        frame_id = tag_data[pos : pos + 4].decode("latin-1", errors="ignore")
        if not frame_id.strip("\x00"):
            break
        raw_size = tag_data[pos + 4 : pos + 8]
        if major_ver == 4:
            frame_size = (
                ((raw_size[0] & 0x7F) << 21)
                | ((raw_size[1] & 0x7F) << 14)
                | ((raw_size[2] & 0x7F) << 7)
                | (raw_size[3] & 0x7F)
            )
        else:
            frame_size = int.from_bytes(raw_size, "big")
        pos += 10
        if frame_size <= 0 or pos + frame_size > limit:
            break
        if frame_id in frame_map:
            val = _decode_id3_text(tag_data[pos : pos + frame_size])
            if val:
                tags[frame_map[frame_id]] = val
        pos += frame_size
    return tags


def _clean_song_title(stem: str) -> str:
    """Return a clean human-readable song title from filename stem."""
    cleaned = re.sub(r"\([^)]*(?:kbps|pagal|koshal|pendujatt|mr-jat|songspk|sambalpuristar|skysound|raag)[^)]*\)", "", stem, flags=re.I)
    cleaned = re.sub(r"\[[^\]]*kbps[^\]]*\]", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:320|256|192|128)\s*kbps\b", "", cleaned, flags=re.I)
    cleaned = cleaned.replace("_", " ").replace("-", " ")
    return " ".join(cleaned.split()).strip() or stem


def _heuristic_song_language(text: str) -> str | None:
    """Detect obvious song language from Unicode script, keywords, or known artists."""
    if re.search(r"[\u0c80-\u0cff]", text):
        return "kannada"
    if re.search(r"[\u0900-\u097f]", text):
        return "hindi"
    if re.search(r"[\u0b80-\u0bff]", text):
        return "tamil"
    if re.search(r"[\u0c00-\u0c7f]", text):
        return "telugu"
    if re.search(r"[\u0a00-\u0a7f]", text):
        return "punjabi"

    lower = text.lower()
    kannada_cues = (
        "kannada",
        "sandalwood",
        "chandan shetty",
        "kantara",
        "dwapara",
        "mungaru",
        "kaagadada",
        "doniyalli",
        "bisilu kudureyondu",
        "graamaayana",
        "kudiyode",
        "mosa madalendu",
        "naane neenanthe",
        "gelathi",
        "madana mana mohini",
        "madhyarathrili",
        "hodi ombath",
        "hodi gelati",
        "yeno onthara",
        "bangle bangari",
        "masth malaika",
        "afro tapang",
        "brahmakalasha",
        "kannina bhashe",
        "chikiri",
        "benki song",
        "konane",
        "ayyo sivane",
        "jaskaran singh",
    )
    if any(cue in lower for cue in kannada_cues):
        return "kannada"

    hindi_cues = (
        "hindi",
        "bollywood",
        "arijit singh",
        "jubin nautiyal",
        "neha kakkar",
        "pritam",
        "vishal mishra",
        "tony kakkar",
        "nusrat fateh",
        "nfak",
        "asees",
        "kesariya",
        "brahmastra",
        "pachtaoge",
        "atrangi re",
        "om shanti om",
        "gunday",
        "raabta",
        "ek tha tiger",
        "bodyguard",
        "sanam teri kasam",
        "housefull",
        "aaj ki raat",
        "afghan jalebi",
        "hamari adhuri kahani",
        "zihaal e miskin",
        "dil lagana",
        "taaron ke shehar",
        "tu hai kahan",
        "tu jaane na",
        "phir bhi tumko",
        "phir aur kya chahiye",
        "dhokha",
        "pungi",
        "deewangi",
        "gulabi sadi",
        "nainowale",
        "chaka chak",
        "ye parda hata do",
        "sanson ki mala",
        "sochta hoon",
        "zulam sirf",
        "ik mulaqaat",
        "hue bechain",
        "yaar naa miley",
        "mann mera",
        "naina crew",
    )
    if any(cue in lower for cue in hindi_cues):
        return "hindi"

    punjabi_cues = ("punjabi", "jatt", "pendu", "wakhra swag")
    if any(cue in lower for cue in punjabi_cues):
        return "punjabi"

    tamil_cues = ("tamil", "kollywood", "achacho", "karuppa kooda")
    if any(cue in lower for cue in tamil_cues):
        return "tamil"

    telugu_cues = ("telugu", "tollywood", "baahubali", "manohari")
    if any(cue in lower for cue in telugu_cues):
        return "telugu"

    english_cues = (
        "english",
        "mockingbird",
        "7 years",
        "let her go",
        "let me down slowly",
        "sapphire",
        "sea shanty",
        "despacito",
        "cowbell warrior",
        "we were kids",
        "last talk",
    )
    if any(cue in lower for cue in english_cues):
        return "english"

    return None


def _classify_unknown_songs_with_gemini(entries: list[dict[str, Any]]) -> None:
    """Classify any untagged songs once using Gemini Flash-Lite so language filters are accurate."""
    unknown = [e for e in entries if not e.get("language")]
    if not unknown:
        return

    load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env", override=False)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_api_key_here":
        return

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=10000, retry_options=types.HttpRetryOptions(attempts=1)),
        )
        lines = []
        for idx, item in enumerate(unknown):
            desc = item["title"]
            if item.get("artist"):
                desc += f" - {item['artist']}"
            if item.get("album"):
                desc += f" ({item['album']})"
            lines.append(f"{idx}: {desc}")

        prompt = (
            "Classify the primary language of each song below as one of: "
            "kannada, hindi, english, punjabi, tamil, telugu, other. "
            "Return ONLY valid JSON mapping index string to language.\n\n"
            + "\n".join(lines)
        )
        resp = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0),
        )
        raw_text = (resp.text or "").strip()
        match = re.search(r"\{.*\}", raw_text, re.DOTALL)
        if not match:
            return
        parsed = json.loads(match.group(0))
        valid_langs = {"kannada", "hindi", "english", "punjabi", "tamil", "telugu", "other"}
        for idx_str, lang in parsed.items():
            try:
                idx_num = int(idx_str)
            except ValueError:
                continue
            lang_norm = str(lang).strip().lower()
            if 0 <= idx_num < len(unknown) and lang_norm in valid_langs:
                unknown[idx_num]["language"] = lang_norm
    except Exception:  # noqa: BLE001
        pass


def _scan_local_songs(read_id3: bool = False) -> list[dict[str, Any]]:
    """Scan local folders live on demand for stored audio tracks (no stale cache)."""
    scan_roots: list[Path] = [Path.home()]
    if sys.platform == "win32":
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            drive = Path(f"{letter}:\\")
            if drive.exists():
                scan_roots.append(drive)

    discovered: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_paths: set[str] = set()
    ordered_entries: list[tuple[int, Path]] = []
    music_dir = Path.home() / "Music"

    for root_dir in scan_roots:
        if not root_dir.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".") and d.lower() not in _SKIP_SCAN_DIRS
            ]
            if Path(dirpath).name.lower() in _SKIP_SCAN_DIRS:
                continue
            for fname in filenames:
                if os.path.splitext(fname)[1].lower() not in _AUDIO_EXTENSIONS:
                    continue
                if fname.startswith(("AUD-", "PTT-")):
                    continue
                fpath = Path(dirpath) / fname
                try:
                    if fpath.stat().st_size < _MIN_SONG_BYTES:
                        continue
                except OSError:
                    continue
                prio = 0 if str(fpath).lower().startswith(str(music_dir).lower()) else 1
                ordered_entries.append((prio, fpath))

    ordered_entries.sort(key=lambda pair: (pair[0], pair[1].name.lower()))

    for _prio, fpath in ordered_entries:
        path_str = str(fpath)
        if path_str in seen_paths:
            continue
        seen_paths.add(path_str)

        clean_stem = _clean_song_title(fpath.stem)
        dedupe_key = re.sub(r"[^a-z0-9\u0900-\u0cff]+", "", clean_stem.lower())
        if dedupe_key and dedupe_key in seen_keys:
            continue
        if dedupe_key:
            seen_keys.add(dedupe_key)

        id3 = _read_id3_tags(fpath) if read_id3 else {}
        title = id3.get("title") or clean_stem
        artist = id3.get("artist", "")
        album = id3.get("album", "")
        combined = " ".join(
            [
                fpath.stem,
                str(fpath.parent.name),
                title,
                artist,
                album,
                id3.get("genre", ""),
                id3.get("language", ""),
            ]
        )
        lang = _heuristic_song_language(combined)

        discovered.append(
            {
                "path": path_str,
                "filename": fpath.name,
                "title": title,
                "clean_stem": clean_stem,
                "artist": artist,
                "album": album,
                "language": lang or "",
            }
        )

    return discovered


def _pick_non_repeating(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick a random song while avoiding recent repeats when alternatives exist."""
    fresh = [c for c in candidates if c["path"] not in _RECENT_SONGS[-5:]]
    chosen = random.choice(fresh if fresh else candidates)
    _RECENT_SONGS.append(chosen["path"])
    if len(_RECENT_SONGS) > 15:
        del _RECENT_SONGS[:-15]
    return chosen


def _launch_local_song(song: dict[str, Any], prefix: str = "Playing offline song") -> str:
    """Open a local song file in the default media player."""
    path = song["path"]
    title = song.get("clean_stem") or song.get("title") or Path(path).stem
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            webbrowser.open(Path(path).as_uri())
        return f"{prefix}: '{title}' ({Path(path).name})."
    except OSError as exc:
        return f"Found local song '{title}', but failed to play it: {exc}"


def _extract_language_and_song_query(query: str, language: str) -> tuple[str, str]:
    """Normalize explicit language filter and residual specific song query."""
    supported_langs = ("kannada", "hindi", "english", "punjabi", "tamil", "telugu")
    lang_aliases = {
        "canada": "kannada",
        "kannad": "kannada",
        "hindhi": "hindi",
        "indi": "hindi",
    }
    lang_norm = language.strip().lower()
    lang_norm = lang_aliases.get(lang_norm, lang_norm)
    raw = query.strip()
    lower = raw.lower()
    for alias, canonical in lang_aliases.items():
        lower = re.sub(rf"\b{re.escape(alias)}\b", canonical, lower)

    if not lang_norm:
        for lang in supported_langs:
            if re.search(rf"\b{lang}\b", lower):
                lang_norm = lang
                break

    cleaned = re.sub(
        r"\b(play|run|put|start|listen|some|any|random|a|an|the|offline|local|stored|music|song|songs|track|tracks|from|my|folder|folders|please)\b",
        " ",
        lower,
    )
    if lang_norm:
        cleaned = re.sub(rf"\b{re.escape(lang_norm)}\b", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return lang_norm, cleaned


def _enrich_id3_for_song(song: dict[str, Any]) -> None:
    """Read ID3 metadata lazily for a single track when needed."""
    if song.get("_id3_read"):
        return
    song["_id3_read"] = True
    id3 = _read_id3_tags(Path(song["path"]))
    if id3.get("title"):
        song["title"] = id3["title"]
    if id3.get("artist"):
        song["artist"] = id3["artist"]
    if id3.get("album"):
        song["album"] = id3["album"]
    if not song.get("language"):
        combined = " ".join(
            [
                song.get("filename", ""),
                song.get("title", ""),
                song.get("artist", ""),
                song.get("album", ""),
                id3.get("genre", ""),
                id3.get("language", ""),
            ]
        )
        song["language"] = _heuristic_song_language(combined) or ""


def play_music(query: str = "", language: str = "") -> str:
    """Scan local folders live and play a stored song offline first.

    Always scans folders live at the time of the request so newly added songs
    are detected immediately without stale caching.
    """
    lang_filter, song_query = _extract_language_and_song_query(query, language)
    songs = _scan_local_songs(read_id3=False)

    # If a language filter is active, ensure any unlabelled songs are classified live on demand.
    if lang_filter and songs:
        if any(not s.get("language") for s in songs):
            _classify_unknown_songs_with_gemini(songs)

    # 1. Specific song requested -> check filenames first, then ID3 tags if needed.
    if song_query:
        pool = [s for s in songs if not lang_filter or s.get("language") == lang_filter]
        best = _match_specific_song(song_query, pool)
        if best is None and pool:
            # Check ID3 metadata (artist/title/album) lazily across local tracks.
            for item in pool:
                if not str(item["path"]).lower().endswith(".mp3"):
                    continue
                _enrich_id3_for_song(item)
            best = _match_specific_song(song_query, pool)

        if best is not None:
            return _launch_local_song(best, prefix="Playing offline song")

        search_term = f"{song_query} {lang_filter}".strip()
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(search_term)}"
        webbrowser.open(url, new=2)
        return f"'{song_query}' was not found in your local folders, so I opened YouTube online for '{search_term}'."

    # 2. Language-specific offline song requested (e.g. 'kannada song' or 'hindi song')
    if lang_filter:
        lang_pool = [
            s
            for s in songs
            if s.get("language") == lang_filter
            or lang_filter in s.get("filename", "").lower()
            or lang_filter in s.get("path", "").lower()
        ]
        if lang_pool:
            chosen = _pick_non_repeating(lang_pool)
            return _launch_local_song(chosen, prefix=f"Playing offline {lang_filter.title()} song")

        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(lang_filter + ' song')}"
        webbrowser.open(url, new=2)
        return f"No offline {lang_filter.title()} songs were found in your local folders, so I searched YouTube online."

    # 3. Generic request ('play a song' / 'run a song') -> strictly offline if any songs exist
    if songs:
        chosen = _pick_non_repeating(songs)
        return _launch_local_song(chosen, prefix="Playing offline song")

    url = "https://www.youtube.com/results?search_query=top+hits+music"
    webbrowser.open(url, new=2)
    return "No offline songs were found in your local folders, so I opened YouTube online."


def _match_specific_song(song_query: str, pool: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Score local songs against a requested specific song name or artist."""
    if not pool:
        return None

    needle = " ".join(re.sub(r"[^a-z0-9\u0900-\u0cff\s]", " ", song_query.lower()).split())
    if not needle:
        return None
    needle_tokens = set(needle.split())

    best_score = 0.0
    best_song: dict[str, Any] | None = None

    for song in pool:
        hay_raw = " ".join(
            [
                song.get("clean_stem", ""),
                song.get("title", ""),
                song.get("artist", ""),
                song.get("album", ""),
            ]
        )
        hay = " ".join(re.sub(r"[^a-z0-9\u0900-\u0cff\s]", " ", hay_raw.lower()).split())
        if not hay:
            continue

        score = 0.0
        clean_title = " ".join(
            re.sub(r"[^a-z0-9\u0900-\u0cff\s]", " ", song.get("clean_stem", "").lower()).split()
        )
        if needle == clean_title:
            score = 1.0
        elif needle in hay:
            score = 0.92
        else:
            hay_tokens = set(hay.split())
            overlap = len(needle_tokens & hay_tokens) / max(1, len(needle_tokens))
            ratio = difflib.SequenceMatcher(None, needle, clean_title or hay).ratio()
            score = max(overlap * 0.85, ratio)

        if score > best_score:
            best_score = score
            best_song = song

    return best_song if best_score >= 0.62 else None
