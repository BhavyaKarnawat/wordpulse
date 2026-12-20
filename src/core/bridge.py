"""Robust JavaScript <-> Python communication bridge for pywebview."""
import logging
import time
from bisect import bisect_right
from operator import itemgetter
from typing import Any, Callable, Dict, Optional
from src.core.config import settings_to_dict
from src.models.settings import DisplayMode, DisplayStyle


class UIBridge:
    """API methods exposed directly to frontend JavaScript via window.pywebview.api."""

    def __init__(self):
        self._window = None
        self._on_style_change: Optional[Callable[[DisplayStyle], None]] = None
        self._on_mode_change: Optional[Callable[[DisplayMode], None]] = None
        self._on_always_on_top: Optional[Callable[[bool], None]] = None
        self._on_mock_toggle: Optional[Callable[[bool], None]] = None
        self._on_seek: Optional[Callable[[float], bool]] = None
        self._on_toggle_playback: Optional[Callable[[], bool]] = None
        self._on_next_track: Optional[Callable[[], bool]] = None
        self._on_prev_track: Optional[Callable[[], bool]] = None
        self._on_timing_offset_change: Optional[Callable[[int], None]] = None
        self.actions: Dict[str, Callable] = {}      # filled in by the coordinator
        self._runtime: Dict[str, Any] = {}
        self.beat_source: Optional[Callable[[], Dict[str, Any]]] = None
        self.on_save_tapped: Optional[Callable[[list], bool]] = None
        self.on_reset_tapped: Optional[Callable[[], bool]] = None

        # Cached in-memory snapshot for non-blocking client pulls
        self._state_version = 0
        self._cached_track: Dict[str, Any] = {}
        self._cached_lyrics: Dict[str, Any] = {}
        self._timing_snapshot = ({}, {})
        self._cached_palette: Dict[str, Any] = {}
        self._cached_settings: Dict[str, Any] = {}
        self._current_position: float = 0.0
        self._current_status: str = "STOPPED"
        self._current_track_id: str = ""
        self._rendered_style = ("", "")
        self._can_seek = False
        self._playback_rate = 1.0
        self._measured_at: float = time.monotonic()
        self._wallpaper_cache: dict = {}
        self.last_poll: float = 0.0

    def set_window(self, window):
        self._window = window

    # Property accessors for coordinator wiring
    @property
    def on_style_change(self):
        return self._on_style_change

    @on_style_change.setter
    def on_style_change(self, callback):
        self._on_style_change = callback

    @property
    def on_mode_change(self):
        return self._on_mode_change

    @on_mode_change.setter
    def on_mode_change(self, callback):
        self._on_mode_change = callback

    @property
    def on_always_on_top(self):
        return self._on_always_on_top

    @on_always_on_top.setter
    def on_always_on_top(self, callback):
        self._on_always_on_top = callback

    @property
    def on_mock_toggle(self):
        return self._on_mock_toggle

    @on_mock_toggle.setter
    def on_mock_toggle(self, callback):
        self._on_mock_toggle = callback

    @property
    def on_seek(self):
        return self._on_seek

    @on_seek.setter
    def on_seek(self, callback):
        self._on_seek = callback

    @property
    def on_toggle_playback(self):
        return self._on_toggle_playback

    @on_toggle_playback.setter
    def on_toggle_playback(self, callback):
        self._on_toggle_playback = callback

    @property
    def on_next_track(self):
        return self._on_next_track

    @on_next_track.setter
    def on_next_track(self, callback):
        self._on_next_track = callback

    @property
    def on_prev_track(self):
        return self._on_prev_track

    @on_prev_track.setter
    def on_prev_track(self, callback):
        self._on_prev_track = callback

    @property
    def on_timing_offset_change(self):
        return self._on_timing_offset_change

    @on_timing_offset_change.setter
    def on_timing_offset_change(self, callback):
        self._on_timing_offset_change = callback

    # --- Methods called from Python to update internal state (NON-BLOCKING) ---

    def update_snapshot(self, track_info, lyrics_doc, palette, settings, *, update_playback=True):
        """Updates internal snapshot data cleanly without evaluating blocking scripts."""
        self._state_version += 1

        self._cached_track = {
            "title": track_info.title,
            "artist": track_info.artist,
            "album": track_info.album,
            "display_title": track_info.display_title,
            "display_artist": track_info.display_artist,
            "duration": track_info.duration,
            "position": track_info.position,
            "playback_rate": track_info.playback_rate,
            "status": track_info.status.value,
            "thumbnail_base64": track_info.thumbnail_base64,
            "track_id": track_info.track_id,
        }
        if update_playback:
            self.update_playback_position(track_info.position, track_info.status.value,
                                          track_info.track_id, track_info.can_seek, track_info.playback_rate)

        lines_data = []
        for line in lyrics_doc.lines:
            words_data = [
                {"text": w.text, "start_time": w.start_time, "end_time": w.end_time, "icon": w.icon}
                for w in line.words
            ]
            lines_data.append({
                "text": line.text,
                "start_time": line.start_time,
                "end_time": line.end_time,
                "words": words_data,
            })

        self._cached_lyrics = {
            "track_title": lyrics_doc.track_title,
            "artist": lyrics_doc.artist,
            "is_synced": lyrics_doc.is_synced,
            "has_word_sync": lyrics_doc.has_word_sync,
            "source": getattr(lyrics_doc, "source", ""),
            "lines": lines_data,
        }
        self._timing_snapshot = (self._cached_track, self._cached_lyrics)

        self._cached_palette = {
            "background": palette.background,
            "highlight": palette.highlight,
            "accent": palette.accent,
            "surface": palette.surface,
        }

        self._cached_settings = dict(settings_to_dict(settings), **self._runtime)

    def push_settings(self, settings, runtime: Optional[Dict[str, Any]] = None) -> None:
        """Publishes changed settings and live state (hidden, battery, per-song offset) so the page re-syncs."""
        if runtime is not None:
            self._runtime = dict(runtime)
        self._cached_settings = dict(settings_to_dict(settings), **self._runtime)
        self._state_version += 1

    def update_playback_position(self, position: float, status_str: str, track_id: str,
                                 can_seek: bool = False, playback_rate: float = 1.0):
        """Quickly updates current playback position and state."""
        self._current_position = position
        self._current_status = status_str
        self._current_track_id = track_id
        self._can_seek = can_seek
        self._playback_rate = playback_rate
        self._measured_at = time.monotonic()

    # --- Methods called from JavaScript (async promises) ---

    def get_state(self) -> Dict[str, Any]:
        """Called by JavaScript to retrieve full track, lyrics, palette, and settings."""
        return {
            "track": self._cached_track,
            "lyrics": self._cached_lyrics,
            "palette": self._cached_palette,
            "settings": self._cached_settings,
            "version": self._state_version,
        }

    def get_playback(self, heartbeat: bool = True) -> Dict[str, Any]:
        """Fast lightweight poll for playback position and track identity."""
        if heartbeat:
            self.last_poll = time.monotonic() # the main page is alive (watchdog)
        beat = None
        if self.beat_source:
            try:
                beat = self.beat_source()
            except Exception:
                beat = None
        return {
            "beat": beat,
            "position": self._playback_position(time.monotonic()),
            "status": self._current_status,
            "track_id": self._current_track_id,
            "can_seek": self._can_seek,
            "playback_rate": self._playback_rate,
            "active_style": self.active_style,
            "version": self._state_version,
        }

    @staticmethod
    def lyric_offset_ms(cfg) -> int:
        manual = cfg.get("timing_offset_ms", 0) + cfg.get("song_offset_ms", 0)
        if cfg.get("timing_offset_ms") or cfg.get("song_offset_ms") or not cfg.get("experimental_audio_alignment", False):
            return manual
        return cfg.get("auto_lyric_offset_ms", 0)

    def _playback_position(self, now: float) -> float:
        if self._current_status == "PLAYING":
            return self._current_position + (now - self._measured_at) * self._playback_rate
        return self._current_position

    def get_timing_preview(self, track_id: str) -> dict:
        """Small live lyric sample for the song tab, independent of the page watchdog."""
        track, lyrics = self._timing_snapshot
        lines = lyrics.get("lines") or []
        if not track_id or track_id != self._current_track_id or track_id != track.get("track_id"):
            return {"status": "unavailable"}
        if not lines or (not lyrics.get("is_synced") and not lyrics.get("has_word_sync")
                         and not any(line["start_time"] for line in lines)):
            return {"status": "unavailable"}
        cfg = self._cached_settings
        position = self._playback_position(time.monotonic())
        position += self.lyric_offset_ms(cfg) / 1000
        if track["duration"] > 0:
            position = min(position, track["duration"])
        index = bisect_right(lines, position, key=itemgetter("start_time")) - 1
        if index < 0:
            return {"status": "gap"}
        line = lines[index]
        words = line["words"]
        last = words[-1] if words else None
        end = last["end_time"] if last and last["end_time"] > last["start_time"] else line["end_time"]
        if end > 0 and position >= end + 1.2:
            if index + 1 == len(lines):
                return {"status": "outro"}
            if lines[index + 1]["start_time"] - end > 2.1:
                return {"status": "gap"}
        active = max(0, bisect_right(words, position, key=itemgetter("start_time")) - 1)
        return {"status": "line", "words": [word["text"] for word in words] or [line["text"]], "active": active}

    @property
    def active_style(self) -> str:
        track_id, style = self._rendered_style
        return style if track_id == self._current_track_id else ""

    def report_active_style(self, track_id: str, style: str) -> bool:
        if track_id != self._current_track_id or not isinstance(style, str):
            return False
        try:
            rendered = DisplayStyle(style)
        except ValueError:
            return False
        self._rendered_style = (track_id, rendered.value)
        return True

    def set_display_style(self, style_str: str) -> bool:
        try:
            style = DisplayStyle[style_str.upper()]
            if self._on_style_change:
                self._on_style_change(style)
            if self._cached_settings:
                self._cached_settings["display_style"] = style.value
            return True
        except Exception:
            return False

    def set_display_mode(self, mode_str: str) -> bool:
        try:
            mode = DisplayMode[mode_str.upper()]
            if self._on_mode_change:
                self._on_mode_change(mode)
            if self._cached_settings:
                self._cached_settings["display_mode"] = mode.value
            return True
        except Exception:
            return False

    def toggle_always_on_top(self, enable: bool) -> bool:
        if self._on_always_on_top:
            self._on_always_on_top(enable)
        if self._cached_settings:
            self._cached_settings["always_on_top"] = enable
        return True

    def toggle_mock_mode(self, is_mock: bool) -> bool:
        if self._on_mock_toggle:
            self._on_mock_toggle(is_mock)
        if self._cached_settings:
            self._cached_settings["mock_mode"] = is_mock
        return True

    def seek(self, position_sec: float) -> bool:
        return bool(self._on_seek and self._on_seek(position_sec))

    def toggle_playback(self) -> bool:
        return bool(self._on_toggle_playback and self._on_toggle_playback())

    def next_track(self) -> bool:
        return bool(self._on_next_track and self._on_next_track())

    def prev_track(self) -> bool:
        return bool(self._on_prev_track and self._on_prev_track())

    def save_word_timings(self, lines: list, track_id: Optional[str] = None) -> bool:
        """From the tap-to-sync window: every line with its (partly tapped) word times."""
        args = (lines,) if track_id is None else (lines, track_id)
        return bool(self.on_save_tapped and self.on_save_tapped(*args))

    def reset_word_timings(self, track_id: Optional[str] = None) -> bool:
        """Forget tapped timings for the current song and go back to the source lyrics."""
        args = () if track_id is None else (track_id,)
        return bool(self.on_reset_tapped and self.on_reset_tapped(*args))

    # --- settings window / tray actions ---
    def _act(self, name: str, *args):
        fn = self.actions.get(name)
        if not fn:
            return None
        try:
            return fn(*args)
        except (ValueError, KeyError):
            raise                       # bad input: callers turn these into a friendly {"error": ...}
        except Exception as e:
            logging.getLogger("wordpulse").exception("Action %s failed", name)
            return {"error": f"{e.__class__.__name__}: {e}"}

    def report_error(self, message: str) -> bool:
        """JavaScript errors from the pages end up in the log (at most 20 a minute)."""
        now = time.monotonic()
        self._err_times = [t for t in getattr(self, "_err_times", []) if now - t < 60]
        if len(self._err_times) < 20:
            self._err_times.append(now)
            logging.getLogger("wordpulse").warning("Page error: %s", str(message)[:500])
        return True

    def quit_app(self) -> bool:
        self._act("exit_screensaver")       # same clean shutdown as the screensaver exit
        return True

    def get_settings_payload(self) -> Dict[str, Any]:
        return self._act("settings_payload") or {}

    def set_setting(self, name: str, value) -> Dict[str, Any]:
        try:
            return self._act("set_setting", name, value) or {}
        except (ValueError, KeyError) as e:
            return {"error": str(e)}

    def open_sync_window(self):
        self._act("open_sync")
        return True

    def search_lyrics(self, query: str = "") -> list:
        return self._act("search_lyrics", query) or []

    def use_lyrics(self, lrclib_id: int, track_id: Optional[str] = None) -> bool:
        args = (lrclib_id,) if track_id is None else (lrclib_id, track_id)
        return self._act("use_lyrics", *args) is True

    def import_lyrics(self, text: str, track_id: Optional[str] = None) -> bool:
        args = (text,) if track_id is None else (text, track_id)
        return self._act("import_lyrics", *args) is True

    def open_logs(self) -> str:
        return self._act("open_logs") or ""

    def check_updates(self) -> Dict[str, Any]:
        return self._act("check_updates") or {}

    def song_offset(self, delta_ms: int, track_id: Optional[str] = None):
        args = (int(delta_ms),) if track_id is None else (int(delta_ms), track_id)
        return self._act("song_offset", *args) or 0

    def reset_song_offset(self, track_id: Optional[str] = None):
        return self._act("reset_song_offset", *((track_id,) if track_id is not None else ())) or 0

    def exit_screensaver(self) -> bool:
        self._act("exit_screensaver")
        return True

    def set_song_mood(self, mood: str, track_id: Optional[str] = None) -> Dict[str, Any]:
        args = (mood,) if track_id is None else (mood, track_id)
        return self._act("song_mood", *args) or {}

    def welcome_action(self, name: str) -> bool:
        return bool(self._act("welcome", name))

    def open_settings(self) -> bool:
        self._act("open_settings")
        return True

    def close_settings(self) -> bool:
        return bool(self._act("close_settings"))

    def report_perf(self, stats: Dict[str, Any]) -> bool:
        """Frame-timing stats from the page; printed when WORDPULSE_DEBUG is set."""
        self.last_perf = stats
        import os
        if os.environ.get("WORDPULSE_DEBUG"):
            print(f"[perf] {stats}", flush=True)
            import logging
            logging.getLogger("wordpulse").info("[perf] %s", stats)
        return True

    def choose_wallpaper_media(self):
        return self._act("choose_wallpaper_media")

    def choose_wallpaper_folder(self):
        return self._act("choose_wallpaper_folder")

    def get_wallpaper_media(self) -> dict:
        return self._act("wallpaper_media") or {}

    def get_lyric_work_area(self, mirror_index: int = 0):
        return self._act("lyric_work_area", mirror_index) if isinstance(mirror_index, int) else None

    def get_wallpaper(self, mirror_index: int = 0) -> str:
        """The desktop wallpaper as a data URL (used behind the lyrics in desktop mode)."""
        from src.core.desktop import monitor_wallpapers, wallpaper_data_url
        rect = self._act("wallpaper_monitor", mirror_index) if isinstance(mirror_index, int) else None
        cache = self._wallpaper_cache
        if rect not in cache:
            cache[rect] = wallpaper_data_url(path=monitor_wallpapers().get(rect) if rect else None)
        return cache[rect]

    def forget_wallpaper(self) -> None:
        """The wallpaper changed; the next get_wallpaper reads the new one."""
        self._wallpaper_cache = {}

    def adjust_timing_offset(self, delta_ms: int) -> bool:
        if self._on_timing_offset_change:
            self._on_timing_offset_change(delta_ms)
        return True
