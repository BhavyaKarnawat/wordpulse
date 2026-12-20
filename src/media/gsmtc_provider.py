"""Windows Global System Media Transport Controls (GSMTC) provider."""
import asyncio
import base64
import math
import time
from datetime import datetime, timezone
from typing import Callable, Optional
from src.media.base import BaseMediaProvider
from src.models.track import PlaybackStatus, TrackInfo

try:
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as GSMTCStatus,
    )
    from winsdk.windows.storage.streams import DataReader
    HAS_WINSDK = True
except ImportError:
    HAS_WINSDK = False


class GSMTCMediaProvider(BaseMediaProvider):
    """Tracks media playback from Spotify, Apple Music, and Windows media apps."""

    def __init__(self):
        self._manager = None
        self._last_track_id = None
        self._last_sample = None
        self._last_position = 0.0
        self._last_update_time = time.monotonic()
        self._last_rate = 1.0
        self._last_status = PlaybackStatus.STOPPED
        self._cached_thumbnail_b64 = ""
        self._on_track_change: Optional[Callable[[TrackInfo], None]] = None

    BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc")

    # set by the coordinator from settings
    preferred_player: str = "auto"
    ignore_browsers: bool = False

    @classmethod
    def is_browser(cls, app_id: str) -> bool:
        a = (app_id or "").lower()
        return any(b in a for b in cls.BROWSERS)

    def _sessions(self, manager) -> list:
        try:
            sessions = manager.get_sessions()
            return [sessions.get_at(i) for i in range(sessions.size)] if sessions else []
        except Exception:
            return []

    def _pick_session(self, manager):
        """The session to follow: your chosen app if it is open, else Windows' current one."""
        sessions = self._sessions(manager)
        pref = (self.preferred_player or "auto").lower()
        if pref != "auto":
            for sess in sessions:
                if pref in (sess.source_app_user_model_id or "").lower():
                    return sess
        current = manager.get_current_session()
        candidates = ([current] if current else []) + [x for x in sessions if x is not current]
        for sess in candidates:
            if self.ignore_browsers and self.is_browser(sess.source_app_user_model_id):
                continue
            return sess
        return None

    async def control(self, command: str) -> bool:
        """Play/pause, next or previous on the app we're following (through Windows' media controls)."""
        session = getattr(self, "_session", None)
        if not session:
            return False
        calls = {"play_pause": session.try_toggle_play_pause_async,
                 "next": session.try_skip_next_async,
                 "previous": session.try_skip_previous_async}
        fn = calls.get(command)
        if not fn:
            return False
        try:
            return bool(await asyncio.wait_for(fn(), timeout=2.0))
        except Exception:
            return False

    async def seek(self, position: float) -> bool:
        session = getattr(self, "_session", None)
        if not session or not math.isfinite(position) or position < 0:
            return False
        try:
            controls = session.get_playback_info().controls
            if not controls.is_playback_position_enabled:
                return False
            return bool(await asyncio.wait_for(
                session.try_change_playback_position_async(round(position * 10_000_000)), timeout=2.0
            ))
        except Exception:
            return False

    async def list_players(self) -> list:
        """App ids that currently have a media session (for the settings window)."""
        manager = await self._ensure_manager()
        if not manager:
            return []
        seen = []
        for sess in self._sessions(manager):
            app = sess.source_app_user_model_id or ""
            if app and app not in seen:
                seen.append(app)
        return seen

    def set_on_track_change(self, callback: Callable[[TrackInfo], None]) -> None:
        self._on_track_change = callback

    async def _ensure_manager(self):
        if not HAS_WINSDK:
            return None
        if self._manager is None:
            try:
                self._manager = await asyncio.wait_for(SessionManager.request_async(), timeout=2.0)
            except Exception:
                self._manager = None
        return self._manager

    async def _read_thumbnail_base64(self, thumbnail_ref) -> str:
        """Reads stream from thumbnail reference and returns base64 data URI."""
        if not thumbnail_ref:
            return ""
        try:
            stream = await asyncio.wait_for(thumbnail_ref.open_read_async(), timeout=1.5)
            size = stream.size
            if size == 0 or size > 5_000_000:
                return ""
            reader = DataReader(stream.get_input_stream_at(0))
            await asyncio.wait_for(reader.load_async(size), timeout=1.5)
            buffer = bytearray(size)
            reader.read_bytes(buffer)
            b64_str = base64.b64encode(buffer).decode("ascii")
            return f"data:image/jpeg;base64,{b64_str}"
        except Exception:
            return ""

    def _timeline_position(self, timeline, status: PlaybackStatus, rate: float,
                           new_track: bool) -> tuple[float, float]:
        now = time.monotonic()
        predicted = self._last_position
        if self._last_status == PlaybackStatus.PLAYING:
            predicted += (now - self._last_update_time) * self._last_rate

        position = 0.0 if new_track else predicted
        duration = 0.0
        if timeline is not None:
            duration = timeline.end_time.total_seconds()
            raw_position = timeline.position.total_seconds()
            stamp = timeline.last_updated_time
            sample = (stamp, raw_position)
            if new_track or sample != self._last_sample:
                reported = raw_position
                fresh = False
                if status == PlaybackStatus.PLAYING and isinstance(stamp, datetime):
                    stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                    age = (datetime.now(timezone.utc) - stamp).total_seconds()
                    if 0 <= age < 60:
                        reported += age * rate
                        fresh = age < 2
                drift = reported - position
                if new_track or status != PlaybackStatus.PLAYING or status != self._last_status or abs(drift) > 0.35:
                    position = reported
                elif fresh and abs(drift) >= 0.03:
                    position += drift * 0.5
            self._last_sample = sample
        elif new_track:
            self._last_sample = None

        position = max(0.0, min(position, duration) if duration > 0 else position)
        self._last_position = position
        self._last_update_time = now
        self._last_status = status
        self._last_rate = rate
        return round(position, 3), duration

    async def get_current_track(self) -> Optional[TrackInfo]:
        if not HAS_WINSDK:
            return None

        manager = await self._ensure_manager()
        if not manager:
            return None

        try:
            session = self._pick_session(manager)
            self._session = session

            if not session:
                self._last_status = PlaybackStatus.STOPPED
                self._last_track_id = None
                return None

            # Get media metadata
            props = await asyncio.wait_for(session.try_get_media_properties_async(), timeout=1.5)
            if not props or not props.title:
                return None

            title = props.title.strip()
            artist = props.artist.strip() if props.artist else "Unknown Artist"
            album = props.album_title.strip() if props.album_title else ""
            app_id = session.source_app_user_model_id or "Media Player"
            track_id = (app_id, artist, title, album)
            new_track = track_id != self._last_track_id
            if new_track:
                self._cached_thumbnail_b64 = await self._read_thumbnail_base64(props.thumbnail)

            # Parse playback state
            playback_info = session.get_playback_info()
            controls = getattr(playback_info, "controls", None)
            can_seek = bool(controls and controls.is_playback_position_enabled)
            if playback_info:
                gsm_status = playback_info.playback_status
                if gsm_status == GSMTCStatus.PLAYING:
                    status = PlaybackStatus.PLAYING
                elif gsm_status == GSMTCStatus.PAUSED:
                    status = PlaybackStatus.PAUSED
                else:
                    status = PlaybackStatus.STOPPED
            else:
                status = PlaybackStatus.STOPPED

            rate = getattr(playback_info, "playback_rate", None)
            rate = rate if rate is not None and math.isfinite(rate) and rate > 0 else 1.0
            position, duration = self._timeline_position(session.get_timeline_properties(), status, rate, new_track)
            self._last_track_id = track_id
            track = TrackInfo(
                title=title,
                artist=artist,
                album=album,
                duration=duration,
                position=position,
                status=status,
                app_name=app_id,
                thumbnail_base64=self._cached_thumbnail_b64,
                can_seek=can_seek,
                playback_rate=rate,
            )
            if new_track and self._on_track_change:
                self._on_track_change(track)
            return track
        except Exception:
            # Reset manager on COM / RPC disconnection so next poll reconnects cleanly
            self._manager = None
            self._session = None
            self._last_track_id = None
            return None

