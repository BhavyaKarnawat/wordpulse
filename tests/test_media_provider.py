import pytest
import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from src.media.base import BaseMediaProvider
from src.media.mock_provider import MockMediaProvider
from src.models.track import PlaybackStatus
from src.media.gsmtc_provider import GSMTCMediaProvider


def test_windows_clock_extrapolates_an_unchanged_report_and_freezes_on_pause(monkeypatch):
    now = 100.0
    monkeypatch.setattr("src.media.gsmtc_provider.time.monotonic", lambda: now)
    provider = GSMTCMediaProvider()
    timeline = SimpleNamespace(
        position=timedelta(seconds=10), end_time=timedelta(seconds=200),
        last_updated_time=datetime.now(timezone.utc) - timedelta(minutes=2),
    )
    playing, paused = PlaybackStatus.PLAYING, PlaybackStatus.PAUSED
    assert provider._timeline_position(timeline, playing, 1.5, new_track=True) == (10, 200)
    now = 102
    assert provider._timeline_position(timeline, playing, 1.5, new_track=False) == (13, 200)
    now = 103
    assert provider._timeline_position(timeline, paused, 1.5, new_track=False) == (14.5, 200)
    now = 106
    assert provider._timeline_position(timeline, paused, 1.5, new_track=False) == (14.5, 200)
    timeline.position = timedelta(seconds=4)
    assert provider._timeline_position(timeline, paused, 1.5, new_track=False) == (4, 200)
    assert provider._timeline_position(timeline, playing, 2, new_track=False) == (4, 200)
    now = 107
    assert provider._timeline_position(timeline, playing, 2, new_track=False) == (6, 200)
    assert provider._timeline_position(timeline, paused, 2, new_track=False) == (6, 200)
    timeline.position = timedelta(seconds=5.85)
    assert provider._timeline_position(timeline, paused, 2, new_track=False) == (5.85, 200)


def test_windows_seek_uses_ticks_and_respects_session_capability():
    from unittest.mock import AsyncMock

    provider = GSMTCMediaProvider()
    controls = SimpleNamespace(is_playback_position_enabled=True)
    seek = AsyncMock(return_value=True)
    provider._session = SimpleNamespace(
        get_playback_info=lambda: SimpleNamespace(controls=controls),
        try_change_playback_position_async=seek,
    )
    assert asyncio.run(provider.seek(24.5))
    seek.assert_awaited_once_with(245_000_000)
    controls.is_playback_position_enabled = False
    assert not asyncio.run(provider.seek(25))
    assert not asyncio.run(provider.seek(float("nan")))
    assert seek.await_count == 1

def test_mock_media_provider_initial_state():
    async def _test():
        provider = MockMediaProvider()
        track = await provider.get_current_track()
        
        assert track is not None
        assert track.title == "Neon Tide"
        assert track.artist == "Low Harbor"
        assert track.status == PlaybackStatus.PLAYING
        assert track.duration > 60
    
    asyncio.run(_test())

def test_mock_media_provider_playback_controls():
    async def _test():
        provider = MockMediaProvider()
        
        # Pause
        provider.pause()
        track = await provider.get_current_track()
        assert track.status == PlaybackStatus.PAUSED
        pos1 = track.position
        
        await asyncio.sleep(0.05)
        track2 = await provider.get_current_track()
        assert track2.position == pos1
        
        # Resume play
        provider.play()
        track3 = await provider.get_current_track()
        assert track3.status == PlaybackStatus.PLAYING
    
    asyncio.run(_test())

def test_mock_media_provider_track_switch():
    async def _test():
        provider = MockMediaProvider()
        provider.next_track()
        track = await provider.get_current_track()
        assert track.title == "Paper Satellites"
        assert track.artist == "The Quiet Arcade"
        assert track.position == 0.0
    
    asyncio.run(_test())

def test_mock_media_provider_extrapolation():
    async def _test():
        provider = MockMediaProvider()
        provider.seek(10.0)
        provider.play()
        
        track1 = await provider.get_current_track()
        assert pytest.approx(track1.position, 0.1) == 10.0
        
        await asyncio.sleep(0.15)
        track2 = await provider.get_current_track()
        assert track2.position > track1.position
        assert pytest.approx(track2.position, 0.1) == 10.15
    
    asyncio.run(_test())

def test_windows_clock_pulls_toward_fresh_sub_seek_drift(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, tzinfo=timezone.utc)

    now = 100.0
    monkeypatch.setattr("src.media.gsmtc_provider.datetime", Clock)
    monkeypatch.setattr("src.media.gsmtc_provider.time.monotonic", lambda: now)
    provider = GSMTCMediaProvider()
    timeline = SimpleNamespace(
        position=timedelta(seconds=10), end_time=timedelta(seconds=200),
        last_updated_time=Clock.now(),
    )
    playing = PlaybackStatus.PLAYING
    assert provider._timeline_position(timeline, playing, 1, new_track=True) == (10, 200)
    now = 101
    timeline.position = timedelta(seconds=10.8)
    assert provider._timeline_position(timeline, playing, 1, new_track=False) == (10.9, 200)
    now = 102
    assert provider._timeline_position(timeline, playing, 1, new_track=False) == (11.9, 200)
