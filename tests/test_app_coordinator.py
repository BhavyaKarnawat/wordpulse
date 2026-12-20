import pytest
import asyncio
from src.core.bridge import UIBridge
from src.core.app import AppCoordinator
from src.models.settings import AppSettings, DisplayStyle, DisplayMode
from src.models.track import PlaybackStatus

def test_ui_bridge_state_and_playback():
    bridge = UIBridge()
    from src.models.track import TrackInfo, PlaybackStatus
    from src.models.lyrics import LyricsDocument, LyricLine, LyricWord
    from src.models.theme import PaletteTheme
    from src.models.settings import AppSettings

    track = TrackInfo(title="Test Song", artist="Artist", status=PlaybackStatus.PLAYING, duration=200, position=50)
    line = LyricLine(text="Hello", start_time=1.0, end_time=2.0, words=[LyricWord(text="Hello", start_time=1.0, end_time=2.0)])
    doc = LyricsDocument(track_title="Test Song", artist="Artist", lines=[line])
    theme = PaletteTheme.default_theme()
    settings = AppSettings()

    bridge.update_snapshot(track, doc, theme, settings)
    state = bridge.get_state()
    assert state["track"]["title"] == "Test Song"
    assert state["lyrics"]["track_title"] == "Test Song"
    assert state["version"] == 1

    pb = bridge.get_playback()
    assert pb["position"] == 50
    assert pb["status"] == "PLAYING"


def test_timing_sample_uses_both_offsets_without_touching_playback_watchdog(monkeypatch):
    from src.models.track import TrackInfo
    from src.models.lyrics import LyricsDocument, LyricLine, LyricWord
    from src.models.theme import PaletteTheme

    monkeypatch.setattr("src.core.bridge.time.monotonic", lambda: 10.0)
    bridge = UIBridge()
    track = TrackInfo(title="Test", artist="Artist", duration=30, position=2.8, status=PlaybackStatus.PAUSED)
    doc = LyricsDocument(track_title=track.title, artist=track.artist, has_word_sync=True, lines=[
        LyricLine("One two", 2, 8, [LyricWord("One", 2, 3), LyricWord("two", 3, 4)]),
        LyricLine("Three", 9, 10),
    ])
    settings = AppSettings(timing_offset_ms=100)
    bridge.update_snapshot(track, doc, PaletteTheme.default_theme(), settings)
    assert bridge.get_timing_preview(track.track_id)["active"] == 0
    bridge.push_settings(settings, {"song_offset_ms": 125})
    assert bridge.get_timing_preview(track.track_id) == {"status": "line", "words": ["One", "two"], "active": 1}
    bridge.update_playback_position(6, "PAUSED", track.track_id)
    assert bridge.get_timing_preview(track.track_id) == {"status": "gap"}
    bridge.update_playback_position(8.6, "PAUSED", track.track_id)
    assert bridge.get_timing_preview(track.track_id) == {"status": "gap"}
    bridge.update_playback_position(17, "PAUSED", track.track_id)
    assert bridge.get_timing_preview(track.track_id) == {"status": "outro"}
    bridge.update_playback_position(0, "PLAYING", "another")
    assert bridge.get_timing_preview(track.track_id) == {"status": "unavailable"}
    bridge.get_playback(False)
    assert bridge.last_poll == 0

def test_app_coordinator_initialization():
    settings = AppSettings(mock_mode=True)
    coordinator = AppCoordinator(settings=settings)
    
    assert coordinator.settings.mock_mode is True
    assert coordinator.media_provider is not None
    assert coordinator.lyrics_service is not None
    assert coordinator.palette_extractor is not None

def test_app_coordinator_cycle_mock():
    async def _test():
        settings = AppSettings(mock_mode=True)
        coordinator = AppCoordinator(settings=settings)
        
        # Test one tick of the update loop
        track = await coordinator.tick_media_update()
        assert track is not None
        assert track.title == "Neon Tide"
        assert coordinator.current_doc is not None
        assert coordinator.current_doc.track_title == "Neon Tide"
    
    asyncio.run(_test())


def test_lyrics_refresh_keeps_current_playback_position(tmp_path):
    from src.lyrics.service import LyricsService

    coordinator = AppCoordinator(settings=AppSettings(mock_mode=True))
    coordinator.lyrics_service = LyricsService(cache_dir=str(tmp_path))
    track = asyncio.run(coordinator.tick_media_update())
    coordinator.bridge.update_playback_position(38.5, "PAUSED", track.track_id)
    assert coordinator.import_lyrics("[00:01.00] Replacement lyrics")
    playback = coordinator.bridge.get_playback()
    assert (playback["position"], playback["status"]) == (38.5, "PAUSED")


def test_bridge_extrapolates_at_player_speed(monkeypatch):
    now = 20.0
    monkeypatch.setattr("src.core.bridge.time.monotonic", lambda: now)
    bridge = UIBridge()
    bridge.update_playback_position(4.0, "PLAYING", "song", playback_rate=1.5)
    now = 22.0
    playback = bridge.get_playback()
    assert playback["position"] == 7.0
    assert playback["playback_rate"] == 1.5


def test_seek_waits_for_a_media_position_and_rejects_invalid_requests():
    coordinator = AppCoordinator(settings=AppSettings(mock_mode=True))
    track = asyncio.run(coordinator.tick_media_update())
    bridge = coordinator.bridge
    bridge.update_playback_position(track.position, "PAUSED", track.track_id)
    assert not bridge.seek("bad")
    assert bridge.seek(12.5)
    assert bridge.get_playback()["position"] == track.position
    updated = asyncio.run(coordinator.tick_media_update())
    assert updated.position >= 12.5


def test_queued_controls_do_not_follow_the_same_song_to_another_player():
    from unittest.mock import AsyncMock
    from src.models.track import TrackInfo

    coordinator = AppCoordinator(settings=AppSettings(mock_mode=False))
    first = TrackInfo("Test Song", "Artist", app_name="FirstPlayer", duration=60)
    second = TrackInfo("Test Song", "Artist", app_name="SecondPlayer", duration=60)
    coordinator.current_track = first
    coordinator.bridge.update_playback_position(4, "PLAYING", first.track_id, can_seek=True)
    coordinator.gsmtc_provider.control = AsyncMock(return_value=True)
    coordinator.gsmtc_provider.seek = AsyncMock(return_value=True)
    assert coordinator.toggle_playback()
    assert coordinator.seek(12)

    coordinator.current_track = second
    assert coordinator.next_track()
    asyncio.run(coordinator._dispatch_media_commands(has_session=True))
    coordinator.gsmtc_provider.control.assert_awaited_once_with("next")
    coordinator.gsmtc_provider.seek.assert_not_awaited()

    assert coordinator.seek(120)
    asyncio.run(coordinator._dispatch_media_commands(has_session=True))
    coordinator.gsmtc_provider.seek.assert_awaited_once_with(60)

    assert coordinator.prev_track()
    asyncio.run(coordinator._dispatch_media_commands(has_session=False))
    coordinator.gsmtc_provider.control.assert_awaited_once()


def test_live_style_is_shared_only_for_the_current_track():
    coordinator = AppCoordinator(settings=AppSettings(display_style=DisplayStyle.SHIP))
    bridge = coordinator.bridge
    bridge.update_playback_position(1, "PLAYING", "first")
    assert bridge.report_active_style("first", "DISPATCH")
    assert bridge.get_playback()["active_style"] == "DISPATCH"
    assert coordinator.settings_payload()["runtime"]["active_style"] == "DISPATCH"
    assert coordinator.settings.display_style == DisplayStyle.SHIP

    bridge.update_playback_position(0, "PLAYING", "second")
    assert not bridge.report_active_style("first", "DISPATCH")
    assert not bridge.report_active_style("second", "unknown")
    assert bridge.get_playback()["active_style"] == ""


def test_windows_wallpaper_cache_is_scoped_to_each_display(monkeypatch):
    primary = (0, 0, 1920, 1080)
    secondary = (-1280, 0, 1280, 720)
    paths = {primary: "primary.jpg", secondary: "secondary.jpg"}
    coordinator = AppCoordinator(settings=AppSettings(monitor=-1))
    monkeypatch.setattr(coordinator, "_monitor_rect", lambda: primary)
    monkeypatch.setattr(coordinator, "_extra_monitor_rects", lambda: [secondary])
    monkeypatch.setattr("src.core.desktop.monitor_wallpapers", lambda: dict(paths))
    monkeypatch.setattr("src.core.desktop.wallpaper_data_url", lambda *, path: path)

    assert coordinator.bridge.get_wallpaper() == "primary.jpg"
    assert coordinator.bridge.get_wallpaper(1) == "secondary.jpg"
    paths[secondary] = "next.jpg"
    coordinator.bridge.forget_wallpaper()
    assert coordinator.bridge.get_wallpaper(1) == "next.jpg"
    assert coordinator.bridge.get_wallpaper() == "primary.jpg"


def test_local_wallpaper_removal_and_replacement_refresh_without_clearing_selection(monkeypatch, tmp_path):
    from unittest.mock import Mock

    media = tmp_path / "wallpaper.png"
    media.write_bytes(b"original")
    app = AppCoordinator(settings=AppSettings(
        display_mode=DisplayMode.FULLSCREEN_AMBIENT, fullscreen_bg="wallpaper", wallpaper_media=str(media),
    ))
    app.window = Mock()
    monkeypatch.setattr("src.core.app.HAS_WEBVIEW", True)
    monkeypatch.setattr("src.core.desktop.wallpaper_signature", lambda: ("windows-wallpaper",))
    app._wallpaper_tick(10)
    media.unlink()
    app._wallpaper_tick(12)
    app._wallpaper_tick(14)
    assert app.wallpaper_media() == {}
    assert app.runtime["wallpaper_media_rev"] == 1

    media.write_bytes(b"replacement")
    app._wallpaper_tick(16)
    app._wallpaper_tick(18)
    assert app.wallpaper_media() == {"kind": "image", "url": media.as_uri()}
    assert app.runtime["wallpaper_media_rev"] == 2


def test_wallpaper_folder_rotates_supported_files_and_wraps(tmp_path, monkeypatch):
    now = 100.0
    monkeypatch.setattr("src.core.app.time.time", lambda: now)
    first = tmp_path / "a.png"
    second = tmp_path / "b.webm"
    first.touch()
    second.touch()
    (tmp_path / "notes.txt").touch()
    (tmp_path / "subfolder.png").mkdir()
    app = AppCoordinator(AppSettings(wallpaper_folder=str(tmp_path), wallpaper_interval_s=60))

    assert app.wallpaper_media() == {"kind": "image", "url": first.as_uri()}
    now += 60
    assert app.wallpaper_media() == {"kind": "video", "url": second.as_uri()}
    now += 60
    assert app.wallpaper_media() == {"kind": "image", "url": first.as_uri()}
    first.unlink()
    assert app.wallpaper_media() == {"kind": "video", "url": second.as_uri()}
    second.unlink()
    assert app.wallpaper_media() == {}

    app.set_setting("wallpaper_media", "")
    assert not app.settings.wallpaper_folder


def test_unplugging_secondary_display_resyncs_windows_with_same_primary(monkeypatch):
    from unittest.mock import Mock

    coordinator = AppCoordinator(settings=AppSettings(display_mode=DisplayMode.DESKTOP_WALLPAPER, monitor=-1))
    primary = (0, 0, 1920, 1080)
    secondary = (1920, 0, 1920, 1080)
    coordinator.window = Mock()
    coordinator.pinner = Mock(attached=True, rect=primary)
    coordinator.extra_windows = [(Mock(), Mock(rect=secondary))]
    monkeypatch.setattr("src.core.app.HAS_WEBVIEW", True)
    monkeypatch.setattr(coordinator, "_monitor_rect", lambda: primary)
    monkeypatch.setattr(coordinator, "_extra_monitor_rects", lambda: [])
    sync = Mock()
    monkeypatch.setattr(coordinator, "_sync_extra_windows", sync)

    coordinator._check_display(10)

    coordinator.pinner.attach.assert_not_called()
    sync.assert_called_once()


def test_background_lyrics_cannot_replace_a_newer_edit(tmp_path):
    from src.lyrics.service import LyricsService

    coordinator = AppCoordinator(settings=AppSettings(mock_mode=True))
    coordinator.lyrics_service = LyricsService(cache_dir=str(tmp_path))
    track = asyncio.run(coordinator.tick_media_update())
    original = coordinator.current_doc
    assert coordinator.import_lyrics("[00:01.00] Replacement lyrics")
    assert not coordinator._publish_lyrics(track, original, expected_doc=original)
    assert coordinator.current_doc.source == "Imported"


def test_sync_window_rejects_edits_for_previous_song(monkeypatch):
    coordinator = AppCoordinator(settings=AppSettings(mock_mode=True))
    asyncio.run(coordinator.tick_media_update())

    def unexpected_write(*args):
        pytest.fail("Stale sync action modified the lyrics cache")

    monkeypatch.setattr(coordinator.lyrics_service, "save_tapped_lrc", unexpected_write)
    monkeypatch.setattr(coordinator.lyrics_service, "delete_tapped", unexpected_write)
    lines = [{"words": [{"text": "word", "start_time": 1, "tapped": True}]}]
    assert not coordinator.bridge.save_word_timings(lines, "previous-song")
    assert not coordinator.bridge.reset_word_timings("previous-song")


def test_song_controls_reject_edits_for_previous_song(tmp_path, monkeypatch):
    from src.core.config import ConfigStore

    coordinator = AppCoordinator(AppSettings(mock_mode=True), ConfigStore(tmp_path))
    previous = asyncio.run(coordinator.tick_media_update())
    coordinator.mock_provider.next_track()
    current = asyncio.run(coordinator.tick_media_update())
    assert coordinator.bridge.song_offset(100, current.track_id) == 100
    assert "error" in coordinator.bridge.song_offset(-100, previous.track_id)
    assert "error" in coordinator.bridge.reset_song_offset(previous.track_id)
    assert coordinator.runtime["song_offset_ms"] == 100

    def unexpected_write(*args):
        pytest.fail("A stale song control modified the lyrics cache")

    monkeypatch.setattr(coordinator.lyrics_service, "use_alternative", unexpected_write)
    monkeypatch.setattr(coordinator.lyrics_service, "import_lyrics", unexpected_write)
    assert not coordinator.bridge.use_lyrics(123, previous.track_id)
    assert not coordinator.bridge.import_lyrics("[00:01.00] Test", previous.track_id)


def test_mood_refines_once_when_tempo_becomes_reliable(monkeypatch):
    import time
    from src.core.mood import word_rate
    from src.models.track import TrackInfo

    coordinator = AppCoordinator()
    track = TrackInfo("Song", "Artist", status=PlaybackStatus.PLAYING)
    coordinator._mood_started = time.time() - 4
    coordinator._tags = []
    coordinator.audio.available = True
    coordinator.audio.status = "listening"
    assert word_rate(coordinator.current_doc) == 0
    beat = {"listened_s": 4, "bpm": 145, "confidence": 0.8, "energy": 0.65, "harshness": 0.1}
    monkeypatch.setattr(coordinator.audio, "snapshot", lambda: beat)
    coordinator._mood_tick(track)
    assert coordinator.runtime["mood"] == ""
    coordinator._tags = ["jazz"]
    coordinator._mood_tick(track)
    assert coordinator.runtime["mood"] == "SMOOTH"
    coordinator._tags = []
    beat["listened_s"] = 12
    coordinator._mood_tick(track)
    assert coordinator.runtime["mood"] == "NEON"
    beat["bpm"] = 71
    coordinator._mood_tick(track)
    assert coordinator.runtime["mood"] == "NEON"

