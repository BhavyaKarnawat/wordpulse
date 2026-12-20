"""Central application coordinator connecting UI, media providers, lyrics, tray and settings."""
import asyncio
import logging
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from src.core import autostart
from src.core.bridge import UIBridge
from src.core.config import ConfigStore, coerce, settings_to_dict
from src.core.desktop import DesktopPinner, FloatingClickThrough, primary_screen_size
from src.core.palette import PaletteExtractor
from src.core.power import PowerManager
from src.core import system
from src.core.mood import MOODS, MOOD_LABELS, GenreTags, classify, word_rate
from src.audio.capture import AudioAnalyzer
from src.audio.lyric_sync import estimate_lyric_offset
from src.lyrics.artwork import ArtworkFinder
import queue
from src.lyrics.service import LyricsService
from src.media.gsmtc_provider import GSMTCMediaProvider
from src.media.mock_provider import MockMediaProvider
from src.models.lyrics import LyricLine, LyricsDocument, LyricWord
from src.models.settings import AppSettings, DEFAULT_MOOD_STYLES, DisplayMode, DisplayStyle
from src.models.theme import PaletteTheme
from src.models.track import PlaybackStatus, TrackInfo
from src.version import APP_VERSION

try:
    import webview
    HAS_WEBVIEW = True
except ImportError:
    HAS_WEBVIEW = False

log = logging.getLogger("wordpulse")
UI_DIR = Path(__file__).parent.parent / "ui"
WALLPAPER_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
WALLPAPER_VIDEOS = {".mp4", ".webm"}

STYLE_LABELS = {
    "SHIP": "Ship", "FISHEYE": "Fisheye", "FISHEYE_VISUAL": "Fisheye Visual", "VISUAL": "Visual",
    "POP": "Pop", "STAMP": "Stamp", "LINE": "Line", "ORBIT": "Orbit",
    "INKBLOT": "Inkblot", "SQUEEZE": "Squeeze", "REMOLD": "Remold",
    "CONSTELLATION": "Constellation", "BRANCHES": "Branches", "WEB": "Web",
    "CODE": "Code", "CODE_VISUAL": "Code Visual", "PRISM": "Prism", "MARQUEE": "Marquee", "CUE": "Cue",
    "JOURNAL": "Journal", "DISPATCH": "Dispatch", "BARREL": "Barrel", "LYRIC_ALERTS": "Lyric Alerts", "FOCUS_CARD": "Focus Card",
    "DEPARTURE": "Departure Board", "RECEIPT": "Thermal Receipt", "WAVEFORM": "Waveform Card",
}
FONTS = ["Segoe UI Variable Display", "Segoe UI", "Bahnschrift", "Arial Black", "Impact",
         "Georgia", "Cascadia Code", "Trebuchet MS", "Verdana", "Comic Sans MS"]


class AppCoordinator:
    """Coordinates lifecycle, polling loops, media synchronization, settings and UI."""

    def __init__(self, settings: Optional[AppSettings] = None, config: Optional[ConfigStore] = None,
                 screensaver: bool = False):
        self.config = config                      # None in tests: nothing is written to disk
        self.settings = settings or AppSettings()
        self.screensaver = screensaver
        self.bridge = UIBridge()
        self.palette_extractor = PaletteExtractor()
        self.power_manager = PowerManager()
        self.lyrics_service = LyricsService()

        self.mock_provider = MockMediaProvider()
        self.gsmtc_provider = GSMTCMediaProvider()
        self._apply_player_prefs()

        self.current_track: Optional[TrackInfo] = None
        self.current_doc: Optional[LyricsDocument] = None
        self.current_palette: Optional[PaletteTheme] = None
        self._lyrics_lock = threading.Lock()
        self._timing_sample = None
        self._timing_since = 0.0
        self._timing_checked = 0.0

        # live state the page needs besides settings
        self.runtime = {"hidden": False, "on_battery": False, "song_offset_ms": 0,
                        "auto_lyric_offset_ms": 0, "auto_lyric_synced": False,
                        "mood": "", "mood_reason": "", "mood_bpm": 0, "mood_source": "", "audio": "off",
                        "debug": bool(os.environ.get("WORDPULSE_DEBUG")), "art_hd": "",
                        "system_reduce_motion": system.system_reduce_motion(), "screensaver": screensaver}
        self.dnd = False
        self._paused_since: Optional[float] = None
        self.known_players: list = []
        self._wallpaper_cycle_started = time.time()
        self._wallpaper_folder_cache = ((), (), 0.0)
        self._has_media_track = False
        self._players_at = 0.0
        self.on_status: Optional[Callable[[str], None]] = None   # tray tooltip
        self.on_notify: Optional[Callable[[str, str], None]] = None  # tray balloon
        self.on_style_menu_changed: Optional[Callable[[], None]] = None
        self.hotkeys: Optional[system.HotkeyListener] = None
        self.log_dir: Optional[Path] = None

        self.is_running = False
        self._poll_thread: Optional[threading.Thread] = None
        self.window = None
        self.settings_window = None
        self._sync_window = None
        self.pinner = DesktopPinner()
        self.overlay_input = FloatingClickThrough()
        self.extra_windows: list = []      # (window, pinner) per extra monitor in "All displays"
        self.audio = AudioAnalyzer()
        self.genre = GenreTags(config.dir / "genre_tags.json" if config else None)
        self.artwork = ArtworkFinder(config.dir / "artwork.json" if config else None)
        self._commands: "queue.Queue[tuple[TrackInfo, str, Optional[float]]]" = queue.Queue()
        self._mood_started = 0.0
        self._mood_final = False
        self._tags: list = []
        self.bridge.beat_source = self._beat_snapshot

        self._setup_bridge_handlers()
        self.push()

    # ------------------------------------------------------------------ plumbing
    @property
    def media_provider(self):
        return self.mock_provider if self.settings.mock_mode else self.gsmtc_provider

    def _setup_bridge_handlers(self):
        b = self.bridge
        b.on_style_change = self.set_display_style
        b.on_mode_change = self.set_display_mode
        b.on_always_on_top = self.set_always_on_top
        b.on_mock_toggle = self.toggle_mock_mode
        b.on_seek = self.seek
        b.on_toggle_playback = self.toggle_playback
        b.on_next_track = self.next_track
        b.on_prev_track = self.prev_track
        b.on_timing_offset_change = self.adjust_song_offset
        b.on_save_tapped = self.save_tapped_timings
        b.on_reset_tapped = self.reset_tapped_timings
        b.actions.update({
            "set_setting": self.set_setting,
            "settings_payload": self.settings_payload,
            "open_sync": self.open_sync_window,
            "search_lyrics": self.search_lyrics,
            "use_lyrics": self.use_lyrics,
            "import_lyrics": self.import_lyrics,
            "open_logs": self.open_logs,
            "check_updates": self.check_updates,
            "song_offset": self.adjust_song_offset,
            "reset_song_offset": self.reset_song_offset,
            "exit_screensaver": self.quit,
            "close_settings": self.close_settings_window,
            "open_settings": self.open_settings_window,
            "choose_wallpaper_media": self.choose_wallpaper_media,
            "choose_wallpaper_folder": self.choose_wallpaper_folder,
            "wallpaper_media": self.wallpaper_media,
            "wallpaper_monitor": self._wallpaper_monitor,
            "lyric_work_area": self._lyric_work_area,
            "song_mood": self.set_song_mood,
            "welcome": self.welcome_action,
        })

    def push(self):
        self.bridge.push_settings(self.settings, self.runtime)

    def save(self):
        if self.config:
            self.config.save_soon(self.settings)

    def _apply_player_prefs(self):
        self.gsmtc_provider.preferred_player = self.settings.preferred_player
        self.gsmtc_provider.ignore_browsers = self.settings.ignore_browsers

    # ------------------------------------------------------------------ settings
    def set_setting(self, name: str, value):
        """One entry point for every change from the settings window or tray."""
        if name == "start_with_windows":
            try:
                self.settings.start_with_windows = autostart.set_enabled(bool(value))
            except OSError:
                log.exception("Could not change start-with-Windows")
            return self.settings_payload()
        if not hasattr(self.settings, name):
            raise ValueError(f"unknown setting {name}")
        value = coerce(name, value, getattr(self.settings, name))

        if name == "display_mode":
            self.set_display_mode(value)
        elif name == "display_style":
            self.set_display_style(value)
            return self.settings_payload()
        elif name == "always_on_top":
            self.set_always_on_top(value)
        else:
            setattr(self.settings, name, value)
            if name == "wallpaper_media":
                self.settings.wallpaper_folder = ""
            elif name == "wallpaper_folder":
                self.settings.wallpaper_media = ""
            if name in ("wallpaper_folder", "wallpaper_interval_s"):
                self._wallpaper_cycle_started = time.time()
            if name == "monitor":
                self._reposition()
                self._sync_extra_windows()
            elif name == "overlay_click_through":
                self._sync_overlay_input()
            elif name in ("preferred_player", "ignore_browsers"):
                self._apply_player_prefs()
                with self._lyrics_lock:
                    self.current_track = None      # re-pick the session on the next poll
            elif name == "hotkeys_enabled":
                self._start_hotkeys() if value else self._stop_hotkeys()
            elif name == "auto_theme" and self.current_track:
                self._refresh_palette()
            self.push()
        self.save()
        if name == "favorite_styles" and self.on_style_menu_changed:
            self.on_style_menu_changed()
        return self.settings_payload()

    def set_display_style(self, style: DisplayStyle):
        self.settings.display_style = style
        self.settings.shuffle = "off"
        if self.settings.auto_mood == "full":
            self.settings.auto_mood = "beats"
        self.push()
        self.save()
        if self.on_style_menu_changed:
            self.on_style_menu_changed()

    def next_style(self):
        styles = list(DisplayStyle)
        i = styles.index(self.settings.display_style)
        self.set_display_style(styles[(i + 1) % len(styles)])

    def set_always_on_top(self, enable: bool):
        self.settings.always_on_top = enable
        self.push()
        self.save()
        if self.window and HAS_WEBVIEW and self.settings.display_mode != DisplayMode.DESKTOP_WALLPAPER:
            self._set_on_top(enable or self.runtime.get("overlay_passive", False))

    def toggle_dnd(self):
        self.dnd = not self.dnd
        self._update_hidden()

    def _set_on_top(self, enable: bool):
        """Always-on-top, set on the window's own thread.

        pywebview's window.on_top sets the WinForms TopMost property from whichever thread
        calls it (here, the page's button handler). That holds Python's lock while Windows
        waits on the window thread, which itself waits on Python: the window froze for good
        when switching from fullscreen to the floating window.
        """
        form = getattr(self.window, "native", None) if self.window else None
        if form is None:
            return

        def _apply():
            form.TopMost = bool(enable)
        try:
            if form.InvokeRequired:
                from System import Action
                form.Invoke(Action(_apply))
            else:
                _apply()
        except Exception:
            log.exception("Setting always-on-top failed")

    def _window_hwnd(self) -> int:
        try:
            return int(self.window.native.Handle.ToInt64())
        except Exception:
            from src.core.desktop import user32
            return user32.FindWindowW(None, "WordPulse") or 0

    def _monitor_rect(self):
        return system.monitor_rect(self.settings.monitor)

    @staticmethod
    def _dpi_scale() -> float:
        try:
            import ctypes
            return ctypes.windll.user32.GetDpiForSystem() / 96.0
        except Exception:
            return 1.0

    def _reposition(self):
        """Moves the lyrics to the chosen monitor in whatever mode we're in."""
        if not (self.window and HAS_WEBVIEW):
            return
        mode = self.settings.display_mode
        try:
            if mode == DisplayMode.DESKTOP_WALLPAPER:
                self.pinner.attach(self._window_hwnd(), self._monitor_rect())
                return
            x, y, w, h = self._monitor_rect()
            k = self._dpi_scale()
            was_full = bool(self.window.fullscreen)
            if was_full:
                self.window.toggle_fullscreen()
            if mode == DisplayMode.FULLSCREEN_AMBIENT:
                self.window.move(int(x / k) + 40, int(y / k) + 40)
                self.window.toggle_fullscreen()
            else:
                self.window.move(int((x + w / 2) / k) - 500, int((y + h / 2) / k) - 260)
        except Exception:
            log.exception("Moving to monitor failed")

    def set_display_mode(self, mode: DisplayMode):
        self.settings.display_mode = mode
        self.push()
        self.save()
        if not (self.window and HAS_WEBVIEW):
            return
        try:
            if mode != DisplayMode.DESKTOP_OVERLAY:
                self._sync_overlay_input()
            if mode == DisplayMode.DESKTOP_WALLPAPER:
                if self.window.fullscreen:
                    self.window.toggle_fullscreen()
                self.pinner.attach(self._window_hwnd(), self._monitor_rect())
                self._sync_extra_windows()
                return
            if self.pinner.attached:
                self.pinner.detach()
            self._sync_extra_windows()
            want_fullscreen = (mode == DisplayMode.FULLSCREEN_AMBIENT)
            if not want_fullscreen:
                if self.window.fullscreen:
                    self.window.toggle_fullscreen()
                self.window.resize(1000, 520)
            self._reposition()
            self._set_on_top(self.settings.always_on_top or self.runtime.get("overlay_passive", False))
            if mode == DisplayMode.DESKTOP_OVERLAY:
                self._sync_overlay_input()
        except Exception:
            log.exception("Display mode switch failed")

    def _sync_overlay_input(self):
        enabled = False
        try:
            if (self.window and HAS_WEBVIEW and not self.screensaver
                    and self.settings.display_mode == DisplayMode.DESKTOP_OVERLAY
                    and self.settings.overlay_click_through):
                enabled = self.overlay_input.enable(self._window_hwnd())
            else:
                self.overlay_input.disable()
        except OSError:
            log.exception("Could not change floating-window input")
            enabled = self.overlay_input.hwnd is not None
        if self.runtime.get("overlay_passive", False) != enabled:
            self.runtime["overlay_passive"] = enabled
            if self.settings.display_mode == DisplayMode.DESKTOP_OVERLAY:
                self._set_on_top(self.settings.always_on_top or enabled)
            self.push()

    def toggle_mock_mode(self, is_mock: bool):
        self.settings.mock_mode = is_mock
        self.push()
        with self._lyrics_lock:
            self.current_track = None  # Force refresh

    def seek(self, position_sec: float) -> bool:
        if not isinstance(position_sec, (int, float)) or not math.isfinite(position_sec) or position_sec < 0:
            return False
        if self.settings.mock_mode:
            self.mock_provider.seek(position_sec)
            return True
        track = self.current_track
        if track and self.bridge._can_seek and track.duration > 0:
            self._commands.put((track, "seek", min(position_sec, track.duration)))
            return True
        return False

    # playback controls: the demo player directly, real apps through Windows' media controls
    # (run on the polling thread, where the media session lives)
    def _queue_media_control(self, command: str) -> bool:
        track = self.current_track
        if not track:
            return False
        self._commands.put((track, command, None))
        return True

    def toggle_playback(self) -> bool:
        if self.settings.mock_mode:
            self.mock_provider.toggle_playback()
            return True
        return self._queue_media_control("play_pause")

    def next_track(self) -> bool:
        if self.settings.mock_mode:
            self.mock_provider.next_track()
            return True
        return self._queue_media_control("next")

    def prev_track(self) -> bool:
        if self.settings.mock_mode:
            self.mock_provider.prev_track()
            return True
        return self._queue_media_control("previous")

    # ------------------------------------------------------------------ timing
    def set_timing_offset(self, offset_ms: int):
        self.settings.timing_offset_ms = int(offset_ms)
        self.push()
        self.save()

    def adjust_timing_offset(self, delta_ms: int):
        self.set_timing_offset(self.settings.timing_offset_ms + int(delta_ms))

    def adjust_song_offset(self, delta_ms: int, track_id: Optional[str] = None):
        """Nudges timing for the song that's playing; remembered for next time."""
        with self._lyrics_lock:
            t = self.current_track
            if track_id is not None and (not t or t.track_id != track_id):
                return {"error": "The song changed before its timing could be adjusted."}
            if not t:
                return self.adjust_timing_offset(delta_ms)
            new = coerce("timing_offset_ms", self.runtime["song_offset_ms"] + int(delta_ms), 0)
            if self.config:
                new = self.config.set_song_offset(t.title, t.artist, new)
            self.runtime["song_offset_ms"] = new
            self.push()
            return new

    def reset_song_offset(self, track_id: Optional[str] = None):
        with self._lyrics_lock:
            t = self.current_track
            if track_id is not None and (not t or t.track_id != track_id):
                return {"error": "The song changed before its timing could be reset."}
            if t and self.config:
                self.config.set_song_offset(t.title, t.artist, 0)
            self.runtime["song_offset_ms"] = 0
            self.push()
            return 0

    # ------------------------------------------------------------------ lyrics actions
    def _snapshot(self):
        if self.current_track and self.current_doc:
            self.bridge.update_snapshot(self.current_track, self.current_doc,
                                        self.current_palette or PaletteTheme.default_theme(), self.settings,
                                        update_playback=False)
            self.push()
            self._emit_status()

    _ANY_DOC = object()

    def _publish_lyrics(self, track, doc, expected_doc=_ANY_DOC) -> bool:
        with self._lyrics_lock:
            if self.current_track is not track or (
                expected_doc is not self._ANY_DOC and self.current_doc is not expected_doc
            ):
                return False
            self.current_doc = doc
            self.runtime.update(auto_lyric_offset_ms=0, auto_lyric_synced=False)
            self._snapshot()
            return True

    def save_tapped_timings(self, lines: list, track_id: Optional[str] = None) -> bool:
        from src.lyrics.tapsync import build_enhanced_lrc, tapped_count
        track = self.current_track
        if not track or (track_id is not None and track.track_id != track_id) or not lines or tapped_count(lines) == 0:
            return False
        previous = self.current_doc
        try:
            raw_lrc = build_enhanced_lrc(lines, untimed=bool(previous and not previous.is_synced),
                                         refine_saved=bool(previous and previous.source == "Tapped"))
        except (ValueError, TypeError, OverflowError):
            return False
        with self._lyrics_lock:
            if self.current_track is not track or self.current_doc is not previous:
                return False
            doc = self.lyrics_service.save_tapped_lrc(track.title, track.artist, raw_lrc)
            if not doc:
                return False
            self.current_doc = doc
            self._snapshot()
            return True

    def reset_tapped_timings(self, track_id: Optional[str] = None) -> bool:
        track = self.current_track
        if not track or (track_id is not None and track.track_id != track_id):
            return False
        previous = self.current_doc
        self.lyrics_service.delete_tapped(track.title, track.artist)
        doc = self.lyrics_service.get_lyrics(track.title, track.artist, track.duration, track.album)
        self._publish_lyrics(track, doc, expected_doc=previous)
        return True

    def search_lyrics(self, query: str = "") -> list:
        t = self.current_track
        if not t and not query:
            return []
        return self.lyrics_service.search_alternatives(t.title if t else "", t.artist if t else "", query)

    def use_lyrics(self, lrclib_id: int, track_id: Optional[str] = None) -> bool:
        t = self.current_track
        if not t or (track_id is not None and t.track_id != track_id):
            return False
        doc = self.lyrics_service.use_alternative(t.title, t.artist, lrclib_id)
        return bool(doc and self._publish_lyrics(t, doc))

    def import_lyrics(self, text: str, track_id: Optional[str] = None) -> bool:
        t = self.current_track
        if not t or (track_id is not None and t.track_id != track_id):
            return False
        doc = self.lyrics_service.import_lyrics(t.title, t.artist, text)
        return bool(doc and self._publish_lyrics(t, doc))

    # ------------------------------------------------------------------ windows
    def _ui(self, name: str) -> str:
        return (UI_DIR / name).resolve().as_uri()

    def open_sync_window(self):
        """Opens the tap-to-sync window for the song that's playing."""
        if not HAS_WEBVIEW:
            return
        if self._sync_window is not None:
            try:
                self._sync_window.show()
                self._sync_window.restore()
                return
            except Exception:
                self._sync_window = None
        self._sync_window = webview.create_window(
            "WordPulse — Sync words", self._ui("sync.html"), js_api=self.bridge,
            width=980, height=600, min_size=(720, 460), background_color="#0c131e", on_top=True,
        )
        self._sync_window.events.closed += lambda: setattr(self, "_sync_window", None)

    def open_settings_window(self):
        """Small settings window; closing it just goes back to the tray."""
        if not HAS_WEBVIEW:
            return
        if self.settings_window is not None:
            try:
                self.settings_window.show()
                self.settings_window.restore()
                return
            except Exception:
                self.settings_window = None
        self.settings_window = webview.create_window(
            "WordPulse Control Centre", self._ui("settings.html"), js_api=self.bridge,
            width=880, height=680, min_size=(640, 520), background_color="#111925",
        )
        self.settings_window.events.closed += lambda: setattr(self, "settings_window", None)

    def choose_wallpaper_media(self):
        if not self.settings_window or not HAS_WEBVIEW:
            return None
        patterns = ";".join("*" + ext for ext in sorted(WALLPAPER_IMAGES | WALLPAPER_VIDEOS))
        paths = self.settings_window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=False, file_types=(f"Wallpaper files ({patterns})",)
        )
        if not paths:
            return None
        path = Path(paths[0])
        if not path.is_file() or path.suffix.lower() not in WALLPAPER_IMAGES | WALLPAPER_VIDEOS:
            return {"error": "Choose an image, MP4, or WebM file."}
        return self.set_setting("wallpaper_media", str(path))

    def choose_wallpaper_folder(self):
        if not self.settings_window or not HAS_WEBVIEW:
            return None
        paths = self.settings_window.create_file_dialog(webview.FileDialog.FOLDER)
        if not paths:
            return None
        return self.set_setting("wallpaper_folder", str(Path(paths[0])))

    def _selected_wallpaper(self, now: float) -> str:
        from src.core.desktop import wallpaper_file_signature

        folder = self.settings.wallpaper_folder
        if not folder:
            return self.settings.wallpaper_media
        signature = wallpaper_file_signature(folder)
        cached, entries, scanned_at = self._wallpaper_folder_cache
        elapsed = max(0, now - self._wallpaper_cycle_started)
        step = int(elapsed // self.settings.wallpaper_interval_s)
        if signature != cached or now - scanned_at >= 5 or (
            entries and not Path(entries[step % len(entries)]).is_file()
        ):
            try:
                entries = tuple(sorted(
                    (str(path) for path in Path(folder).iterdir()
                     if path.suffix.lower() in WALLPAPER_IMAGES | WALLPAPER_VIDEOS and path.is_file()),
                    key=str.casefold,
                ))
            except OSError:
                entries = ()
            self._wallpaper_folder_cache = (signature, entries, now)
        if not entries:
            return ""
        return entries[step % len(entries)]

    def wallpaper_media(self) -> dict:
        path = Path(self._selected_wallpaper(time.time()))
        ext = path.suffix.lower()
        if not path.is_absolute() or not path.is_file() or ext not in WALLPAPER_IMAGES | WALLPAPER_VIDEOS:
            return {}
        return {"kind": "video" if ext in WALLPAPER_VIDEOS else "image", "url": path.as_uri()}

    def open_welcome_window(self):
        """First run only: what the app is and where to find it."""
        if not HAS_WEBVIEW:
            return
        self.welcome_window = webview.create_window(
            "Welcome to WordPulse", self._ui("welcome.html"), js_api=self.bridge,
            width=660, height=700, resizable=False, background_color="#0e0e11", on_top=True,
        )

    def welcome_action(self, name: str):
        if name == "settings":
            self.open_settings_window()
        elif name == "demo":
            self.toggle_mock_mode(True)
        self.settings.welcomed = True
        self.save()
        w = getattr(self, "welcome_window", None)
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass
            self.welcome_window = None
        return True

    def _daily_update_check(self):
        """At most once a day, when enabled: a tray notification if a newer release is out."""
        if not self.settings.check_updates or time.time() - self.settings.last_update_check < 86400:
            return
        self.settings.last_update_check = time.time()
        self.save()
        result = self.check_updates()
        if result.get("available") and self.on_notify:
            self.on_notify("WordPulse update available", f"Version {result['latest']} is out. Tray › Check for Updates.")

    def close_settings_window(self):
        if self.settings_window is not None:
            try:
                self.settings_window.destroy()
            except Exception:
                pass
            self.settings_window = None
        return True

    # ------------------------------------------------------------------ all displays
    def _extra_monitor_rects(self) -> list:
        """Monitors other than the main one, when "All displays" is on in desktop mode."""
        if self.settings.monitor != -1 or self.settings.display_mode != DisplayMode.DESKTOP_WALLPAPER or self.screensaver:
            return []
        mons = system.list_monitors()
        return [(m["x"], m["y"], m["w"], m["h"]) for m in mons[1:]]

    def _lyric_work_area(self, mirror_index: int = 0):
        rect = self._wallpaper_monitor(mirror_index)
        for monitor in system.list_monitors():
            x, y, width, height = (monitor[key] for key in ("x", "y", "w", "h"))
            if (x, y, width, height) == rect:
                left, top, w, h = monitor["work"]
                return [(top - y) / height, (x + width - left - w) / width,
                        (y + height - top - h) / height, (left - x) / width]
        return None

    def _wallpaper_monitor(self, mirror_index: int = 0):
        if not mirror_index:
            return self._monitor_rect()
        monitors = self._extra_monitor_rects()
        return monitors[mirror_index - 1] if 0 < mirror_index <= len(monitors) else None

    def _sync_extra_windows(self):
        """One extra lyrics window per extra monitor, each pinned behind that monitor's icons."""
        if not (HAS_WEBVIEW and self.window):
            return
        wanted = self._extra_monitor_rects()
        while len(self.extra_windows) > len(wanted):      # close ones we no longer need
            win, pin = self.extra_windows.pop()
            try:
                pin.detach()
                win.destroy()
            except Exception:
                pass
        for i, rect in enumerate(wanted):
            if i < len(self.extra_windows):
                win, pin = self.extra_windows[i]
                if pin.attached and pin.rect == rect:
                    continue
                try:
                    pin.attach(pin.hwnd, rect)
                except Exception:
                    log.exception("Re-pinning extra display failed")
                continue
            title = f"WordPulse {i + 2}"
            win = webview.create_window(title, self._ui("index.html") + f"#mirror:{i + 1}", js_api=self.bridge, frameless=True,
                                        x=rect[0], y=rect[1], width=800, height=600, background_color="#000000")
            pin = DesktopPinner()

            def _shown(w=win, p=pin, r=rect, t=title):
                from src.core.desktop import user32
                hwnd = 0
                try:
                    hwnd = int(w.native.Handle.ToInt64())
                except Exception:
                    hwnd = user32.FindWindowW(None, t) or 0
                if not p.attach(hwnd, r):
                    log.warning("Could not pin lyrics to display at %s", r)
            win.events.shown += _shown
            self.extra_windows.append((win, pin))

    def open_logs(self):
        if self.log_dir and sys.platform == "win32":
            os.startfile(str(self.log_dir))
        return str(self.log_dir or "")

    def check_updates(self, notify: bool = False):
        from src.core.updates import check_for_update
        result = check_for_update(self.settings.update_repo, APP_VERSION)
        if notify and self.on_notify:
            if result.get("error"):
                self.on_notify("Update check", result["error"])
            elif result.get("available"):
                self.on_notify("Update available", f"Version {result['latest']} is out.")
            else:
                self.on_notify("Up to date", f"You have the latest version ({APP_VERSION}).")
        return result

    def settings_payload(self) -> dict:
        """Everything the settings window shows."""
        t, doc = self.current_track, self.current_doc
        source = getattr(doc, "source", "") if doc else ""
        song_mood = ""
        if t:
            if self.config:
                song_mood = self.config.get_song_mood(t.title, t.artist)
            elif self.runtime["mood_source"] == "you":
                song_mood = self.runtime["mood"]
        try:
            self.settings.start_with_windows = autostart.is_enabled()
        except Exception:
            pass
        return {
            "settings": settings_to_dict(self.settings),
            "runtime": dict(self.runtime, dnd=self.dnd, active_style=self.bridge.active_style),
            "meta": {
                "version": APP_VERSION,
                "styles": [{"id": k, "label": v} for k, v in STYLE_LABELS.items()],
                "monitors": [m["label"] for m in system.list_monitors()],
                "players": self.known_players,
                "browser_players": [app for app in self.known_players if self.gsmtc_provider.is_browser(app)],
                "has_media_track": self._has_media_track,
                "fonts": FONTS,
                "moods": [{"id": m, "label": MOOD_LABELS[m], "default_styles": DEFAULT_MOOD_STYLES[m]} for m in MOODS],
                "song_mood": song_mood,
                "mood_provisional": self.runtime["mood_source"] == "auto" and not self._mood_final,
                "audio_device": self.audio.device_name,
                "beat": self._beat_snapshot(),
                "hotkeys": [label for label, _m, _v in system.DEFAULT_HOTKEYS.values()],
                "hotkeys_failed": self.hotkeys.failed if self.hotkeys else [],
                "log_dir": str(self.log_dir or ""),
                "save_failed": bool(self.config and getattr(self.config, "save_failed", False)),
                "track": {"title": t.title, "artist": t.artist, "id": t.track_id,
                          "player": "WordPulse demo" if self.settings.mock_mode else t.app_name,
                          "status": self.bridge._current_status} if t else None,
                "lyrics": {
                    "source": source,
                    "word_sync": bool(doc and doc.has_word_sync),
                    "synced": bool(doc and doc.is_synced),
                    "lines": len(doc.lines) if doc else 0,
                },
            },
        }

    # ------------------------------------------------------------------ always-on health
    def _check_display(self, now: float):
        """Resolution changed or a monitor came / went: refit the lyrics (checked every 5 s)."""
        if now - getattr(self, "_display_at", 0) < 5 or not (self.window and HAS_WEBVIEW):
            return
        self._display_at = now
        rect = self._monitor_rect()
        mode = self.settings.display_mode
        if mode == DisplayMode.DESKTOP_WALLPAPER:
            if self.pinner.attached and self.pinner.rect != rect:
                log.info("Display changed to %s; refitting the lyrics", rect)
                self.pinner.attach(self._window_hwnd(), rect)
            current = [pin.rect for _, pin in self.extra_windows]
            if current != self._extra_monitor_rects():
                self._sync_extra_windows()
        elif mode == DisplayMode.FULLSCREEN_AMBIENT and rect != getattr(self, "_covered_rect", rect):
            from src.core.desktop import cover_monitor
            cover_monitor(self._window_hwnd(), rect, topmost=self.screensaver)
        self._covered_rect = rect

    def _wallpaper_tick(self, now: float):
        """Follows wallpaper changes (slideshow or a new picture), checked every second.

        The page paints a copy of the wallpaper behind the lyrics, so it needs the new one;
        and Explorer re-stacks its wallpaper window on top of ours when it changes.
        """
        from src.core.desktop import wallpaper_file_signature, wallpaper_signature
        if not (self.window and HAS_WEBVIEW):
            return
        on_desktop = self.settings.display_mode == DisplayMode.DESKTOP_WALLPAPER
        if on_desktop:
            for pin in [self.pinner] + [p for _, p in self.extra_windows]:
                if pin.is_covered():
                    log.info("Wallpaper window moved over the lyrics; restacking")
                    pin.restack()
        if not on_desktop and self.settings.fullscreen_bg != "wallpaper":
            return
        if now - getattr(self, "_wall_checked_at", 0) < 2:
            return
        self._wall_checked_at = now
        sig = (wallpaper_signature(), wallpaper_file_signature(self._selected_wallpaper(now)))
        seen, last = getattr(self, "_wall_sig", None), getattr(self, "_wall_last", None)
        self._wall_last = sig
        if seen is None:
            self._wall_sig = sig
        elif sig != seen and sig == last:         # changed, and settled (Explorer has finished writing it)
            self._wall_sig = sig
            log.info("Wallpaper changed; refreshing the background")
            if sig[0] != seen[0]:
                self.bridge.forget_wallpaper()
            if sig[1] != seen[1]:
                self.runtime["wallpaper_media_rev"] = self.runtime.get("wallpaper_media_rev", 0) + 1
            self.runtime["wallpaper_rev"] = self.runtime.get("wallpaper_rev", 0) + 1
            self.push()

    @staticmethod
    def page_stalled(last_poll: float, now: float, started: float, limit: float = 20.0) -> bool:
        """The page polls several times a second; a long silence means it crashed or hung."""
        reference = last_poll or started
        return now - reference > limit

    def _watchdog(self, _now: float):
        """Reload the lyrics page if it stops talking to us (renderer crash, hang)."""
        if not (self.window and HAS_WEBVIEW):
            return
        mono = time.monotonic()
        started = getattr(self, "_started_mono", mono)
        if not self.page_stalled(self.bridge.last_poll, mono, started):
            return
        if mono - getattr(self, "_last_reload", 0) < 120:      # at most one reload every 2 minutes
            return
        self._last_reload = mono
        log.warning("Lyrics page stopped responding; reloading it")
        try:
            self.window.load_url(self._ui("index.html"))
            self.bridge.last_poll = mono                         # give it time to come back
        except Exception:
            log.exception("Reloading the lyrics page failed")

    def _fetch_artwork(self, track: TrackInfo):
        self.runtime["art_hd"] = ""
        if not self.settings.hd_artwork or self.settings.mock_mode:
            return
        tid = track.track_id

        def _get():
            url = self.artwork.lookup(track.title, track.artist)
            if url and self.current_track and self.current_track.track_id == tid:
                self.runtime["art_hd"] = url
                self.push()
        threading.Thread(target=_get, daemon=True).start()

    def _retry_if_offline(self, now: float):
        """Lyrics failed because we were offline: try again every 45 s until they load."""
        doc, t = self.current_doc, self.current_track
        if not (doc and t and getattr(doc, "source", "") == "Offline") or now - getattr(self, "_offline_retry", 0) < 45:
            return
        self._offline_retry = now
        def _again():
            new = self.lyrics_service.get_lyrics(t.title, t.artist, t.duration, t.album)
            if new.source != "Offline" and self._publish_lyrics(t, new, expected_doc=doc):
                log.info("Back online: lyrics loaded for %s", t.title)
        threading.Thread(target=_again, daemon=True).start()

    # ------------------------------------------------------------------ mood
    def _beat_snapshot(self) -> dict:
        fake = os.environ.get("WORDPULSE_FAKE_BPM")      # developer switch: test beat effects without audio
        if fake:
            period = 60.0 / float(fake)
            now = time.monotonic()
            return {"bpm": float(fake), "confidence": 0.9, "beat_age": now % period, "period": period,
                    "energy": 0.7, "harshness": 0.1, "brightness": 0.3, "drop_age": None,
                    "status": "listening", "listened_s": 30.0}
        return self.audio.snapshot()

    def _start_mood(self, track: TrackInfo):
        """New song: forget the old tempo and look the artist up in the background."""
        self.audio.reset()
        self._mood_started = time.time()
        self._mood_final = False
        self._tags = self.genre.get(track.artist) or []
        override = self.config.get_song_mood(track.title, track.artist) if self.config else ""
        self.runtime.update(mood=override, mood_source="you" if override else "", mood_reason="",
                            mood_bpm=0)
        self.push()
        if not self._tags and not self.settings.mock_mode:
            artist = track.artist

            def _fetch():
                tags = self.genre.fetch(artist)
                if self.current_track and self.current_track.artist == artist:
                    self._tags = tags
            threading.Thread(target=_fetch, daemon=True).start()

    def _should_auto_sync(self) -> bool:
        doc = self.current_doc
        return bool(self.settings.experimental_audio_alignment and doc and (doc.has_word_sync or doc.is_synced)
                    and doc.source not in {"Tapped", "Demo"}
                    and not self.settings.timing_offset_ms and not self.runtime["song_offset_ms"])

    def _auto_timing_tick(self, track: Optional[TrackInfo]) -> None:
        now = time.monotonic()
        if not track or track.status != PlaybackStatus.PLAYING or self.settings.mock_mode:
            self._timing_sample = None
            return
        previous = self._timing_sample
        self._timing_sample = (track.track_id, track.position, now, track.playback_rate)
        if (previous is None or track.track_id != previous[0] or track.playback_rate != previous[3]
                or abs(track.position - previous[1] - (now - previous[2]) * previous[3]) > 0.55):
            self._timing_since = now
        if (not self._should_auto_sync() or self.runtime["auto_lyric_synced"] or not self.audio.active
                or now - self._timing_since < 19 or now - self._timing_checked < 4):
            return
        self._timing_checked = now
        doc = self.current_doc
        onset_data = [(at, energy) for at, energy in self.audio.lyric_onsets() if at >= self._timing_since]
        if not onset_data or now - onset_data[-1][0] > 0.3:
            return
        rate = track.playback_rate
        times, energy = zip(*onset_data)
        # Line-synced sources have generated word timestamps. Only their
        # published line starts carry independent alignment information.
        starts = ([word.start_time for line in doc.lines for word in line.words if word.text.strip()]
                  if doc.has_word_sync else [line.start_time for line in doc.lines if line.text.strip()])
        offset = estimate_lyric_offset(
            [track.position + (at - now) * rate for at in times], energy, starts, word_timed=doc.has_word_sync,
        )
        if offset is not None:
            with self._lyrics_lock:
                if self.current_doc is doc and self._should_auto_sync():
                    self.runtime.update(auto_lyric_offset_ms=offset, auto_lyric_synced=True)
                    self.push()
                    log.info("Audio supported a lyric timing adjustment of %+d ms", offset)

    def _mood_tick(self, track: Optional[TrackInfo]):
        """Once a second: run capture only while music plays; settle on a mood ~10 s into a song."""
        playing = bool(track and track.status == PlaybackStatus.PLAYING)
        auto_sync = self._should_auto_sync()
        want_audio = (playing and (self.settings.auto_mood != "off" or auto_sync) and not self.settings.mock_mode
                      and not self.runtime["hidden"])
        self.audio.active = want_audio
        status = self.audio.status if self.audio.available else "unavailable"
        if status != self.runtime["audio"]:
            self.runtime["audio"] = status
            self.push()
        if not playing or self.settings.auto_mood == "off" or self.runtime["mood_source"] == "you" or self._mood_final:
            return
        selected_track = self.current_track
        beat = self.audio.snapshot()
        listened = beat.get("listened_s", 0)
        elapsed = time.time() - self._mood_started
        tempo_ready = listened >= 10 and beat["confidence"] >= 0.2 and beat["bpm"] > 0
        density = word_rate(self.current_doc)
        has_context = bool(density or self._tags)
        if not tempo_ready and (not has_context or elapsed < 3 or self.runtime["mood_source"] == "auto"):
            return
        mood, eff, reason = classify(beat["bpm"], beat["confidence"] if tempo_ready else 0,
                                     beat["energy"], beat["harshness"], density, self._tags)
        with self._lyrics_lock:
            if self.current_track is not selected_track or self.runtime["mood_source"] == "you":
                return
            self._mood_final = tempo_ready or self.settings.mock_mode or not self.audio.available
            self.runtime.update(mood=mood, mood_bpm=round(eff), mood_reason=reason, mood_source="auto")
        log.info("Mood for %s: %s (%s)", track.title, mood, reason)
        self.push()
        self._emit_status()

    def set_song_mood(self, mood: str, track_id: Optional[str] = None):
        """Your choice of mood for the song that's playing ("" = automatic)."""
        mood = (mood or "").upper()
        if mood and mood not in MOODS:
            raise ValueError("mood")
        with self._lyrics_lock:
            t = self.current_track
            if track_id is not None and (not t or t.track_id != track_id):
                return {"error": "The song changed before the mood could be saved."}
            if t and self.config:
                self.config.set_song_mood(t.title, t.artist, mood)
            if mood:
                self.runtime.update(mood=mood, mood_source="you", mood_reason="", mood_bpm=0)
            else:
                self.runtime.update(mood="", mood_source="", mood_reason="", mood_bpm=0)
                self._mood_final = False
                self._mood_started = time.time() - 10        # re-decide straight away
        self.push()
        return self.settings_payload()

    # ------------------------------------------------------------------ hotkeys
    def _start_hotkeys(self):
        if self.hotkeys or self.screensaver:
            return
        self.hotkeys = system.HotkeyListener({
            "toggle": self.toggle_dnd,
            "next_style": self.next_style,
            "settings": self.open_settings_window,
            "earlier": lambda: self.adjust_song_offset(100),
            "later": lambda: self.adjust_song_offset(-100),
        })
        self.hotkeys.start()

    def _stop_hotkeys(self):
        if self.hotkeys:
            self.hotkeys.stop()
            self.hotkeys = None

    # ------------------------------------------------------------------ status / hiding
    def _emit_status(self):
        if not self.on_status:
            return
        t, doc = self.current_track, self.current_doc
        if not t:
            self.on_status("WordPulse — waiting for music")
            return
        src = getattr(doc, "source", "") if doc else ""
        kind = ("your taps" if src == "Tapped" else "loading…" if src == "Loading" else "offline" if src == "Offline"
                else "not found" if src == "None" else "word timing" if doc and doc.has_word_sync
                else "estimated timing" if doc and doc.is_synced else "no timing")
        text = f"{t.title} — {t.artist}"
        mood = self.runtime.get("mood")
        extra = f" · {MOOD_LABELS.get(mood, mood)}" + (f" {self.runtime['mood_bpm']} BPM" if self.runtime.get("mood_bpm") else "") if mood else ""
        self.on_status(f"WordPulse\n{text[:70]}\nLyrics: {kind}{extra}")

    _KEEP = object()

    def _update_hidden(self, track=_KEEP):
        """track: the latest poll (None = nothing playing at all); omitted = re-check without new playback info."""
        s, now = self.settings, time.time()
        if track is not AppCoordinator._KEEP:
            # paused, stopped and "no music app" all count as not playing for the hide timer
            playing = bool(track and track.status == PlaybackStatus.PLAYING)
            self._paused_since = None if playing else (self._paused_since or now)
        hidden = self.dnd
        if s.hide_on_fullscreen and s.display_mode != DisplayMode.FULLSCREEN_AMBIENT and not self.screensaver \
                and system.fullscreen_app_running():
            hidden = True
        if s.hide_when_paused_s and self._paused_since and now - self._paused_since > s.hide_when_paused_s:
            hidden = True
        if hidden != self.runtime["hidden"]:
            self.runtime["hidden"] = hidden
            self.push()

    def _refresh_palette(self):
        t = self.current_track
        if self.settings.auto_theme and t and t.thumbnail_base64:
            self.current_palette = self.palette_extractor.extract_from_base64(t.thumbnail_base64)
        else:
            self.current_palette = PaletteTheme.default_theme()
        self._snapshot()

    # ------------------------------------------------------------------ media loop
    async def tick_media_update(self) -> Optional[TrackInfo]:
        """Polls current media state, checks for track changes, and updates UI."""
        provider = self.media_provider
        track = await provider.get_current_track()
        if provider is not self.media_provider:
            return None

        self._has_media_track = track is not None
        if not track:
            if self.power_manager.is_inhibited:
                self.power_manager.prevent_sleep(False)
            # the music app closed or ended its session: tell the page it's stopped so the words
            # stop moving (otherwise its clock would carry on as if the song were still playing)
            if self.current_track is not None and self.bridge._current_status != "STOPPED":
                self.bridge.update_playback_position(self.bridge._current_position, "STOPPED",
                                                     self.current_track.track_id)
            return None

        if self.settings.keep_awake and track.status == PlaybackStatus.PLAYING:
            if not self.power_manager.is_inhibited:
                self.power_manager.prevent_sleep(True)
        elif self.power_manager.is_inhibited:
            self.power_manager.prevent_sleep(False)

        is_new_track = (
            self.current_track is None or
            self.current_track.title != track.title or
            self.current_track.artist != track.artist or
            self.current_track.album != track.album or
            self.current_track.app_name != track.app_name
        )

        self.bridge.update_playback_position(track.position, track.status.value, track.track_id,
                                             can_seek=track.status != PlaybackStatus.STOPPED
                                             and (self.settings.mock_mode or track.can_seek),
                                             playback_rate=track.playback_rate)
        if is_new_track:
            with self._lyrics_lock:
                self.current_track = track
                self.current_doc = None
                self.runtime["song_offset_ms"] = self.config.get_song_offset(track.title, track.artist) if self.config else 0
            self._start_mood(track)
            self._fetch_artwork(track)

            if self.settings.auto_theme and track.thumbnail_base64:
                self.current_palette = self.palette_extractor.extract_from_base64(track.thumbnail_base64)
            else:
                self.current_palette = PaletteTheme.default_theme()

            cached_doc = self.lyrics_service.get_cached_lyrics(track.title, track.artist, track.album)
            if cached_doc:
                self._publish_lyrics(track, cached_doc, expected_doc=None)
            else:
                placeholder_line = LyricLine(text="", start_time=0.0, end_time=999.0,
                                             words=[LyricWord(text="…", start_time=0.0, end_time=999.0)])
                loading_doc = LyricsDocument(track_title=track.title, artist=track.artist,
                                             lines=[placeholder_line], is_synced=False,
                                             has_word_sync=False, source="Loading")
                if not self._publish_lyrics(track, loading_doc, expected_doc=None):
                    return track

                def _bg_fetch():
                    try:
                        doc = self.lyrics_service.get_lyrics(track.title, track.artist, track.duration, track.album)
                    except Exception:
                        log.exception("Lyrics fetch failed")
                        doc = self.lyrics_service.create_empty_or_placeholder_doc(track.title, track.artist)
                    self._publish_lyrics(track, doc, expected_doc=loading_doc)

                threading.Thread(target=_bg_fetch, daemon=True).start()

        return track

    async def _dispatch_media_commands(self, has_session: bool):
        while True:
            try:
                target, command, position = self._commands.get_nowait()
            except queue.Empty:
                return
            if not has_session or self.settings.mock_mode or target is not self.current_track:
                continue
            try:
                if position is None:
                    await self.gsmtc_provider.control(command)
                else:
                    await self.gsmtc_provider.seek(position)
            except Exception:
                log.exception("Media control failed")

    def _polling_worker(self):
        """Background thread: media every 0.25s, housekeeping less often."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        last_slow = last_battery = 0.0
        while self.is_running:
            track = None
            try:
                track = loop.run_until_complete(self.tick_media_update())
            except Exception:
                log.exception("Media poll failed")
            try:
                self._auto_timing_tick(track)
            except Exception:
                log.exception("Automatic lyric timing failed")
            loop.run_until_complete(self._dispatch_media_commands(track is not None))
            now = time.time()
            if now - last_slow > 1.0:
                last_slow = now
                try:
                    self._update_hidden(track)
                    self._mood_tick(track)
                    self._retry_if_offline(now)
                    self._check_display(now)
                    self._watchdog(now)
                    if self.settings.display_mode == DisplayMode.DESKTOP_WALLPAPER and not self.pinner.is_healthy():
                        log.warning("Desktop host changed (Explorer restarted?); reattaching")
                        self.pinner.reattach()
                    self._wallpaper_tick(now)
                    # the app list only feeds the settings window; refresh it every 10 s
                    if not self.settings.mock_mode and (now - self._players_at > 10 or self.settings_window is not None and now - self._players_at > 2):
                        self._players_at = now
                        self.known_players = loop.run_until_complete(self.gsmtc_provider.list_players())
                except Exception:
                    log.exception("Housekeeping failed")
            if now - last_battery > 30:
                last_battery = now
                batt = system.on_battery()
                if batt != self.runtime["on_battery"]:
                    self.runtime["on_battery"] = batt
                    self.push()
            # A paused session can resume at any moment; idle only when there's no active session.
            time.sleep(0.25 if track and track.status != PlaybackStatus.STOPPED else 0.6)
        loop.close()

    def start(self):
        if not self.is_running:
            self.is_running = True
            self._started_mono = time.monotonic()
            self._poll_thread = threading.Thread(target=self._polling_worker, daemon=True)
            self._poll_thread.start()
            if self.settings.hotkeys_enabled:
                self._start_hotkeys()
            self.audio.start()
            threading.Thread(target=self.lyrics_service.prune_cache, daemon=True).start()
            if not self.screensaver:
                timer = threading.Timer(20, self._daily_update_check)
                timer.daemon = True
                timer.start()

    def stop(self):
        self.is_running = False
        self._stop_hotkeys()
        self.audio.stop()
        if self.power_manager.is_inhibited:
            self.power_manager.prevent_sleep(False)

    def quit(self):
        self.stop()
        if self.config:
            try:
                self.config.save(self.settings)
            except Exception:
                log.exception("Saving settings on exit failed")
        try:
            self.pinner.detach()
            for win, pin in self.extra_windows:
                pin.detach()
        except Exception:
            pass
        for w in [self.settings_window, self._sync_window, self.window] + [win for win, _ in self.extra_windows]:
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
        os._exit(0)

    def launch_window(self):
        """Launches the WebView2 window and starts application."""
        if not HAS_WEBVIEW:
            print("pywebview is required to launch the UI window.")
            return

        mode = self.settings.display_mode
        is_fullscreen = (mode == DisplayMode.FULLSCREEN_AMBIENT)
        on_desktop = (mode == DisplayMode.DESKTOP_WALLPAPER)
        screen_w, screen_h = primary_screen_size()
        if on_desktop:
            size = dict(width=screen_w, height=screen_h, x=0, y=0)
        elif is_fullscreen:
            size = dict(width=1280, height=720)
        else:
            size = dict(width=1000, height=520)
        self.window = webview.create_window(
            title="WordPulse",
            url=self._ui("index.html"),
            js_api=self.bridge,
            fullscreen=is_fullscreen,
            on_top=self.screensaver or (self.settings.always_on_top and not on_desktop),  # screensaver covers the taskbar
            frameless=True,
            easy_drag=not on_desktop,
            resizable=True,
            # see-through only for the floating window; it costs smoothness elsewhere
            transparent=(mode == DisplayMode.DESKTOP_OVERLAY),
            background_color="#000000",
            **size,
        )

        def _on_shown():
            if self.settings.display_mode == DisplayMode.DESKTOP_WALLPAPER:
                if not self.pinner.attach(self._window_hwnd(), self._monitor_rect()):
                    log.warning("Could not attach to the desktop; falling back to a fullscreen window.")
                    self.set_display_mode(DisplayMode.FULLSCREEN_AMBIENT)
                else:
                    self._sync_extra_windows()
            elif self.settings.display_mode == DisplayMode.FULLSCREEN_AMBIENT:
                # pywebview's fullscreen stops at the taskbar; cover the whole monitor ourselves
                from src.core.desktop import cover_monitor
                cover_monitor(self._window_hwnd(), self._monitor_rect(), topmost=self.screensaver)
            elif self.settings.monitor:
                self._reposition()
            if self.settings.display_mode == DisplayMode.DESKTOP_OVERLAY:
                self._sync_overlay_input()

        self.window.events.shown += _on_shown
        self.window.events.closed += lambda: self.pinner.detach()
        self.bridge.set_window(self.window)

        self.start()
        webview.start(debug=False)
