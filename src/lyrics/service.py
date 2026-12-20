"""Lyrics service for fetching, caching, and enriching synchronized lyrics."""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median
from typing import Optional
from src.core.icon_mapper import LyricIconMapper
from src.core.parser import LRCParser
from src.lyrics.builtin_lyrics import BUILTIN_LYRICS
from src.models.lyrics import LyricLine, LyricWord, LyricsDocument
from src.version import APP_VERSION

try:
    import syncedlyrics
    HAS_SYNCEDLYRICS = True
except ImportError:
    HAS_SYNCEDLYRICS = False


class LyricsService:
    """Manages fetching, disk caching, parsing, and icon-enrichment of lyrics."""

    LRCLIB_GET_URL = "https://lrclib.net/api/get"
    LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
    NOT_FOUND_DAYS = 3
    USER_AGENT = f"WordPulse/{APP_VERSION} (lyrics display for Windows)"

    def __init__(
        self,
        cache_dir: Optional[str] = None,
        parser: Optional[LRCParser] = None,
        icon_mapper: Optional[LyricIconMapper] = None,
    ):
        if cache_dir:
            self.cache_dir = Path(cache_dir)
        else:
            self.cache_dir = Path.home() / ".wordpulse" / "lyrics_cache"
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:                 # home folder not writable: cache in the temp folder instead
            import tempfile
            self.cache_dir = Path(tempfile.gettempdir()) / "WordPulse" / "lyrics_cache"
            self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.parser = parser or LRCParser()
        self.icon_mapper = icon_mapper or LyricIconMapper()
        self._providers = None                # syncedlyrics sources, built on first use
        self._cache_lock = threading.RLock()

    def _normalize_key(self, title: str, artist: str) -> str:
        clean_title = re.sub(r"[\(\[].*?[\)\]]", "", title)  # Strip (Remastered), [Live], etc.
        clean = f"{artist} - {clean_title}".lower()
        return "".join(c for c in clean if c.isalnum() or c.isspace()).strip()

    def _get_cache_path(self, norm_key: str) -> Path:
        safe_filename = "".join(c if c.isalnum() or c in "-_" else "_" for c in norm_key)[:120]
        return self.cache_dir / f"{safe_filename}.json"

    # ---- online sources ----
    @staticmethod
    def _simple(text: str) -> str:
        return " ".join("".join(c if c.isalnum() else " " for c in (text or "").lower()).split())

    def _is_match(self, r: dict, title: str, artist: str, duration: float) -> bool:
        """True when a search result is plausibly this song (not just the first hit)."""
        if r.get("instrumental"):
            return False
        want_t = self._simple(title)
        got_t = self._simple(re.sub(r"[\(\[].*?[\)\]]", "", r.get("trackName") or ""))
        if not want_t or not got_t or (want_t not in got_t and got_t not in want_t):
            return False
        got_a = self._simple(r.get("artistName"))
        parts = [self._simple(a) for a in
                 re.split(r",|&|\bfeat\.?|\bft\.?|\bwith\b|\bx\b", artist or "", flags=re.I)]
        if not any(a and got_a and (a in got_a or got_a in a) for a in parts):
            return False
        r_dur = float(r.get("duration") or 0)
        return not (duration > 0 and r_dur > 0 and abs(r_dur - duration) > 5)

    def _supported_lrclib_timing(self, release: dict, title: str, artist: str, duration: float) -> str:
        """Prefer a published timing supported by other copies of the same recording."""
        original = release["syncedLyrics"]
        original_doc = self.parser.parse(original)
        if original_doc.has_word_sync or not duration or abs(float(release["duration"]) - duration) > 0.75:
            return original

        query = urllib.parse.urlencode({"q": f"{title} {artist}"})
        try:
            rows = self._http_json(f"{self.LRCLIB_SEARCH_URL}?{query}", timeout=4)
        except (OSError, ValueError):
            return original
        if not isinstance(rows, list):
            return original

        def artist_key(name):
            name = re.sub(r"^(.+),\s*the$", r"the \1", (name or "").strip(), flags=re.I)
            return self._simple(name)

        def timeline(doc):
            return tuple((self._simple(line.text), line.start_time) for line in doc.lines if line.text.strip())

        def distance(a, b):
            matcher = SequenceMatcher(None, [text for text, _ in a], [text for text, _ in b], autojunk=False)
            gaps = [abs(a[x + i][1] - b[y + i][1])
                    for x, y, n in matcher.get_matching_blocks() for i in range(n)]
            if len(gaps) < max(12, 0.64 * max(len(a), len(b))):
                return None
            typical = median(gaps)
            return typical if typical <= 1.2 else None

        baseline = timeline(original_doc)
        candidates = {baseline: original}
        for row in rows:
            if not isinstance(row, dict) or row.get("instrumental"):
                continue
            if self._simple(row.get("trackName")) != self._simple(title) or artist_key(row.get("artistName")) != artist_key(artist):
                continue
            try:
                length = float(row.get("duration") or 0)
            except (ValueError, TypeError):
                continue
            raw = row.get("syncedLyrics")
            if not isinstance(raw, str) or not raw or abs(length - duration) > 0.75:
                continue
            doc = self.parser.parse(raw)
            timing = timeline(doc)
            if timing and timing not in candidates and distance(baseline, timing) is not None:
                candidates[timing] = raw
            if len(candidates) >= 8:
                break
        if len(candidates) < 4:
            return original

        scores = {}
        for entry in candidates:
            gaps = [distance(entry, peer) for peer in candidates if peer != entry]
            if any(gap is None for gap in gaps):
                return original
            scores[entry] = median(gaps)
        best = min(scores, key=scores.get)
        return candidates[best] if scores[baseline] - scores[best] >= 0.10 else original

    def _fetch_lrclib(self, title: str, artist: str, duration: float = 0.0, album: str = ""):
        """LRCLIB exact lookup, then a checked search. Returns (synced, plain, reachable)."""
        params = {"track_name": title, "artist_name": artist}
        if album:
            try:
                release = self._http_json(
                    f"{self.LRCLIB_GET_URL}?{urllib.parse.urlencode(dict(params, album_name=album))}", timeout=4
                )
                length = float(release.get("duration") or 0)
                # A player can report a slightly shortened timeline for the same release.
                tolerance = min(6.0, max(2.5, duration * 0.025))
                if (release.get("syncedLyrics") and self._simple(release.get("albumName")) == self._simple(album)
                        and self._simple(release.get("trackName")) == self._simple(title)
                        and self._is_match(release, title, artist, 0)
                        and (not duration or length > 0 and abs(length - duration) <= tolerance)):
                    return self._supported_lrclib_timing(release, title, artist, duration), None, True
            except (AttributeError, TypeError, ValueError, OSError):
                pass
            params["album_name"] = album
        if duration > 0:
            params["duration"] = str(round(duration))
        plain, reached = None, False

        try:
            data = self._http_json(f"{self.LRCLIB_GET_URL}?{urllib.parse.urlencode(params)}", timeout=4)
            reached = True
            if data.get("syncedLyrics") and (not album or self._is_match(data, title, artist, duration)):
                return data["syncedLyrics"], None, True
            plain = data.get("plainLyrics") or None
        except urllib.error.HTTPError as error:
            reached = error.code == 404
        except Exception:
            pass                     # no connection, DNS failure, timeout...

        try:
            q = urllib.parse.quote(f"{title} {artist}".strip())
            results = self._http_json(f"{self.LRCLIB_SEARCH_URL}?q={q}", timeout=4)
            reached = True
            matches = [r for r in results if isinstance(r, dict) and self._is_match(r, title, artist, duration)] \
                if isinstance(results, list) else []
            if album:
                matches.sort(key=lambda r: (self._simple(r.get("albumName")) != self._simple(album),
                                             abs(float(r.get("duration") or 0) - duration) if duration else 0))
            for r in matches:
                if r.get("syncedLyrics"):
                    return r["syncedLyrics"], None, True
            plain = plain or next((r["plainLyrics"] for r in matches if r.get("plainLyrics")), None)
        except urllib.error.HTTPError as error:
            reached = reached or error.code == 404
        except Exception:
            pass
        return None, plain, reached

    def _other_providers(self) -> list:
        """(name, provider) pairs from syncedlyrics, best word timing first; built once."""
        if not HAS_SYNCEDLYRICS:
            return []
        if self._providers is None:
            from syncedlyrics.providers import Genius, Megalobiz, Musixmatch, NetEase
            made = []
            for name, factory in (("Musixmatch", lambda: Musixmatch(enhanced=True)), ("NetEase", NetEase),
                                  ("Megalobiz", Megalobiz), ("Genius", Genius)):
                try:
                    made.append((name, factory()))
                except Exception:
                    logging.getLogger("wordpulse").warning("Lyrics source %s unavailable", name)
            self._providers = made
        return self._providers

    def _fetch_online(self, title: str, artist: str, duration: float = 0.0, album: str = ""):
        """Tries every source until one has synced lyrics; plain text only if none do.

        Returns (raw_lrc, source), with Offline or Partial for failed lookups.
        """
        clean_title = re.sub(r"[\(\[].*?[\)\]]", "", title).strip()
        plain = None
        unreachable = 0

        synced, lr_plain, reached = self._fetch_lrclib(title if album else clean_title, artist, duration, album)
        if synced:
            return synced, "LRCLIB"
        if lr_plain:
            plain = (lr_plain, "LRCLIB")
        if not reached:
            unreachable += 1

        providers = self._other_providers()
        term = f"{clean_title} {artist}".strip()
        for name, provider in providers:
            try:
                lrc = provider.get_lrc(term)
            except Exception:
                unreachable += 1
                continue
            if lrc and lrc.synced:
                return lrc.synced, name
            if lrc and lrc.unsynced and not plain:
                plain = (lrc.unsynced, name)

        if plain:
            return plain
        if unreachable == 1 + len(providers):
            return None, "Offline"
        return None, "Partial" if unreachable else ""

    def create_empty_or_placeholder_doc(self, title: str, artist: str) -> LyricsDocument:
        """Returns a stylish placeholder when no synchronized lyrics are found."""
        placeholder_line = LyricLine(
            text="No synced lyrics available for this track",
            start_time=0.0,
            end_time=999.0,
            words=[LyricWord(text="No", start_time=0.0, end_time=999.0),
                   LyricWord(text="synced", start_time=0.0, end_time=999.0),
                   LyricWord(text="lyrics", start_time=0.0, end_time=999.0, icon="🎵"),
                   LyricWord(text="available", start_time=0.0, end_time=999.0)]
        )
        return LyricsDocument(
            track_title=title,
            artist=artist,
            lines=[placeholder_line],
            is_synced=False,
            has_word_sync=False,
            source="None"
        )

    def _release_cache_path(self, norm_key: str, title: str, album: str) -> Path:
        if not album:
            return self._get_cache_path(norm_key)
        # Include the unstripped track title to separate live/remix recordings.
        return self._get_cache_path(f"release2 {self._simple(album)} {self._simple(title)} {norm_key}")

    def get_cached_lyrics(self, title: str, artist: str, album: str = "") -> Optional[LyricsDocument]:
        """Read tapped, cached, or built-in lyrics without network I/O."""
        with self._cache_lock:
            return self._get_cached_lyrics(title, artist, album)

    def _get_cached_lyrics(self, title: str, artist: str, album: str = "") -> Optional[LyricsDocument]:
        norm_key = self._normalize_key(title, artist)

        # 0. Your own tap-synced timing always wins
        tapped = self.get_cached_tapped(title, artist)
        if tapped:
            return tapped

        cache_path = self._get_cache_path(norm_key)
        release_path = self._release_cache_path(norm_key, title, album)
        for candidate in dict.fromkeys((cache_path, release_path)):
            if not candidate.exists():
                continue
            try:
                with candidate.open("r", encoding="utf-8") as f:
                    cached_data = json.load(f)
                if album and candidate == cache_path and not cached_data.get("override"):
                    continue
                raw_lrc = cached_data.get("raw_lrc")
                if raw_lrc:
                    doc = self.parser.parse(raw_lrc, title=title, artist=artist)
                    if cached_data.get("source"):
                        doc.source = cached_data["source"]
                    return self.icon_mapper.enrich_document(doc)
            except Exception:
                # a damaged cache file (half-written, edited by hand...): drop it and fetch again
                logging.getLogger("wordpulse").warning("Ignoring damaged lyrics cache file %s", candidate.name)
                try:
                    candidate.unlink()
                except OSError:
                    pass
        raw_lrc = BUILTIN_LYRICS.get(norm_key)
        if raw_lrc:
            doc = self.parser.parse(raw_lrc, title=title, artist=artist)
            doc.source = "Demo"
            return self.icon_mapper.enrich_document(doc)
        return None

    @staticmethod
    def _write_cache(path: Path, data: dict) -> None:
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temp, path)

    def _tapped_path(self, title: str, artist: str) -> Path:
        return self._get_cache_path(self._normalize_key(title, artist)).with_suffix(".tapped.json")

    def get_cached_tapped(self, title: str, artist: str) -> Optional[LyricsDocument]:
        path = self._tapped_path(title, artist)
        if not path.exists():
            return None
        try:
            raw_lrc = json.loads(path.read_text(encoding="utf-8")).get("raw_lrc")
            if not isinstance(raw_lrc, str) or not raw_lrc:
                return None
            doc = self.parser.parse(raw_lrc, title=title, artist=artist)
        except Exception:
            return None
        doc.source = "Tapped"
        return self.icon_mapper.enrich_document(doc)

    def save_tapped_lrc(self, title: str, artist: str, raw_lrc: str) -> LyricsDocument:
        """Stores word timings you tapped; kept separate so a re-fetch never overwrites them."""
        path = self._tapped_path(title, artist)
        with self._cache_lock:
            self._write_cache(path, {"title": title, "artist": artist, "raw_lrc": raw_lrc})
            return self.get_cached_tapped(title, artist)

    def delete_tapped(self, title: str, artist: str) -> None:
        path = self._tapped_path(title, artist)
        with self._cache_lock:
            path.unlink(missing_ok=True)

    # ---- fixing wrong lyrics ----
    def _http_json(self, url: str, timeout: float = 6):
        req = urllib.request.Request(url, headers={"User-Agent": self.USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def search_alternatives(self, title: str, artist: str, query: str = "") -> list:
        """Other lyric versions on LRCLIB for this song (or a custom search)."""
        clean_title = re.sub(r"[\(\[].*?[\)\]]", "", title).strip()
        q = query.strip() or f"{clean_title} {artist}".strip()
        try:
            results = self._http_json(f"{self.LRCLIB_SEARCH_URL}?q={urllib.parse.quote(q)}")
        except Exception:
            return []
        out = []
        for r in results[:25] if isinstance(results, list) else []:
            if not isinstance(r, dict):
                continue
            synced = r.get("syncedLyrics") or ""
            if not isinstance(synced, str):
                continue
            out.append({
                "id": r.get("id"),
                "title": r.get("trackName") or "",
                "artist": r.get("artistName") or "",
                "album": r.get("albumName") or "",
                "duration": r.get("duration") or 0,
                "timing": "words" if re.search(r"<\d+:\d+", synced) else ("lines" if synced else "none"),
                "instrumental": bool(r.get("instrumental")),
            })
        return out

    def _store_override(self, title: str, artist: str, raw_lrc: str, source: str) -> LyricsDocument:
        """Replaces the cached lyrics for this song; old taps no longer match the words, so they go."""
        cache_path = self._get_cache_path(self._normalize_key(title, artist))
        doc = self.parser.parse(raw_lrc, title=title, artist=artist)
        doc.source = source
        doc = self.icon_mapper.enrich_document(doc)
        with self._cache_lock:
            self._write_cache(cache_path, {"title": title, "artist": artist, "raw_lrc": raw_lrc,
                                           "source": source, "override": True})
            self.delete_tapped(title, artist)
        return doc

    def use_alternative(self, title: str, artist: str, lrclib_id: int) -> Optional[LyricsDocument]:
        try:
            data = self._http_json(f"https://lrclib.net/api/get/{int(lrclib_id)}")
        except Exception:
            return None
        raw = (data.get("syncedLyrics") or data.get("plainLyrics")) if isinstance(data, dict) else None
        return self._store_override(title, artist, raw, "LRCLIB") if isinstance(raw, str) and raw else None

    def import_lyrics(self, title: str, artist: str, text: str) -> Optional[LyricsDocument]:
        """Your own .lrc file or pasted lyrics (plain text can then be tap-synced)."""
        text = (text or "").strip()
        if not text:
            return None
        return self._store_override(title, artist, text[:200_000], "Imported")

    def get_lyrics(self, title: str, artist: str, duration: float = 0.0, album: str = "") -> LyricsDocument:
        """Main entry point: checks builtin, checks cache, fetches network, parses, and enriches."""
        cached = self.get_cached_lyrics(title, artist, album)
        if cached:
            return cached

        norm_key = self._normalize_key(title, artist)
        cache_path = self._release_cache_path(norm_key, title, album)
        none_path = cache_path.with_suffix(".none.json")

        # recently looked up and nothing exists: don't ask again on every play
        try:
            if time.time() - none_path.stat().st_mtime < self.NOT_FOUND_DAYS * 86400:
                return self.create_empty_or_placeholder_doc(title, artist)
        except OSError:
            pass

        # 3. Online fetch, across every source
        raw_lrc, source = (self._fetch_online(title, artist, duration, album) if album
                           else self._fetch_online(title, artist, duration))
        with self._cache_lock:
            cached = self._get_cached_lyrics(title, artist, album)
            if cached:
                return cached

            if raw_lrc:
                try:
                    doc = self.parser.parse(raw_lrc, title=title, artist=artist)
                    doc.source = source
                    doc = self.icon_mapper.enrich_document(doc)
                except Exception:
                    logging.getLogger("wordpulse").exception("Couldn't read the lyrics found for %s", title)
                    return self.create_empty_or_placeholder_doc(title, artist)
                try:
                    self._write_cache(cache_path, {"title": title, "artist": artist, "raw_lrc": raw_lrc, "source": source})
                except OSError:
                    pass
                return doc

            doc = self.create_empty_or_placeholder_doc(title, artist)
            if source == "Offline":
                doc.source = source
            elif source != "Partial":
                try:
                    self._write_cache(none_path, {"title": title, "artist": artist})
                except OSError:
                    pass
            return doc

    def prune_cache(self, max_files: int = 4000) -> int:
        """Limit disposable cache entries while keeping taps and user-selected lyrics."""
        with self._cache_lock:
            files = [f for f in self.cache_dir.glob("*.json") if not f.name.endswith(".tapped.json")]
            if len(files) <= max_files:
                return 0
            disposable = []
            for path in files:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and (data.get("override") or data.get("source") == "Imported"):
                        continue
                    disposable.append((path.stat().st_mtime, path))
                except (ValueError, OSError):
                    continue
            disposable.sort()
            removed = 0
            for _, path in disposable[:max(0, len(disposable) - max_files)]:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
            return removed

