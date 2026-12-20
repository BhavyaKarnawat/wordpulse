import pytest
import os
import shutil
from src.lyrics.service import LyricsService
from src.core.parser import LRCParser
from src.core.icon_mapper import LyricIconMapper

TEST_CACHE_DIR = "tests/test_cache"

@pytest.fixture(autouse=True)
def cleanup_cache():
    if os.path.exists(TEST_CACHE_DIR):
        shutil.rmtree(TEST_CACHE_DIR)
    yield
    if os.path.exists(TEST_CACHE_DIR):
        shutil.rmtree(TEST_CACHE_DIR)

def test_lyrics_service_mock_track():
    service = LyricsService(cache_dir=TEST_CACHE_DIR)
    doc = service.get_lyrics("Neon Tide", "Low Harbor")
    
    assert doc is not None
    assert doc.track_title == "Neon Tide"
    assert doc.is_synced is True
    assert len(doc.lines) > 0
    # Check that icons were enriched
    has_any_icon = any(w.icon is not None for line in doc.lines for w in line.words)
    assert has_any_icon is True

def test_lyrics_service_caching(monkeypatch):
    service = LyricsService(cache_dir=TEST_CACHE_DIR)
    calls = []

    def fake_fetch(title, artist, duration=0.0):
        calls.append(title)
        return "[00:01.00] <00:01.00> Lantern <00:01.60> in <00:01.90> the <00:02.20> rain", "LRCLIB"

    monkeypatch.setattr(service, "_fetch_online", fake_fetch)

    # First fetch goes to the network (stubbed) and populates the cache
    doc1 = service.get_lyrics("Unlisted Song", "Nobody In Particular")
    assert doc1.is_synced is True
    assert len(os.listdir(TEST_CACHE_DIR)) > 0

    # Second fetch is served from the cache without another network call
    doc2 = service.get_lyrics("Unlisted Song", "Nobody In Particular")
    assert len(calls) == 1
    assert doc2.track_title == doc1.track_title
    assert len(doc2.lines) == len(doc1.lines)

def test_lyrics_service_fallback_document():
    service = LyricsService(cache_dir=TEST_CACHE_DIR)
    # Unknown track with network disabled/mocked
    doc = service.create_empty_or_placeholder_doc("Random Track 123", "Unknown Artist")
    assert doc.track_title == "Random Track 123"
    assert doc.is_synced is False
    assert len(doc.lines) == 1
    assert "No synced lyrics" in doc.lines[0].text



def test_offline_is_not_mistaken_for_not_found(monkeypatch):
    import urllib.error, urllib.request
    service = LyricsService(cache_dir=TEST_CACHE_DIR)

    def no_network(*a, **k):
        raise urllib.error.URLError("no route to host")
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    monkeypatch.setattr(service, "_other_providers", lambda: [("Down", _Down())])
    doc = service.get_lyrics("Unlisted Song", "Nobody In Particular")
    assert doc.source == "Offline"
    assert not any(f.endswith(".none.json") for f in os.listdir(TEST_CACHE_DIR))   # nothing remembered


def test_not_found_is_remembered(monkeypatch):
    import io, urllib.error, urllib.request
    service = LyricsService(cache_dir=TEST_CACHE_DIR)
    calls = []

    def not_found(req, *a, **k):
        calls.append(1)
        raise urllib.error.HTTPError(getattr(req, "full_url", ""), 404, "Not Found", {}, io.BytesIO(b""))
    monkeypatch.setattr(urllib.request, "urlopen", not_found)
    monkeypatch.setattr("src.lyrics.service.HAS_SYNCEDLYRICS", False)
    first = service.get_lyrics("Unlisted Song", "Nobody In Particular")
    assert first.source != "Offline"
    n = len(calls)
    service.get_lyrics("Unlisted Song", "Nobody In Particular")
    assert len(calls) == n                       # the second play didn't touch the network


def test_prune_keeps_taps(tmp_path):
    import json
    service = LyricsService(cache_dir=str(tmp_path))
    for i in range(12):
        (tmp_path / f"song{i}.json").write_text(json.dumps({"raw_lrc": "x"}))
    (tmp_path / "mine.tapped.json").write_text(json.dumps({"raw_lrc": "x"}))
    assert service.prune_cache(max_files=5) == 7
    assert (tmp_path / "mine.tapped.json").exists()


# ---- fallback sources (all faked: no network) ----
from syncedlyrics.utils import Lyrics

SYNCED = "[00:01.00] Lantern in the rain\n[00:03.00] Second line"
PLAIN = "Lantern in the rain\nSecond line"


def test_import_takes_precedence_over_demo_lyrics(tmp_path):
    service = LyricsService(cache_dir=str(tmp_path))
    assert service.get_cached_lyrics("", "") is None
    assert service.get_cached_lyrics("Neon Tide", "") is None
    service.import_lyrics("Neon Tide", "Low Harbor", PLAIN)
    reopened = LyricsService(cache_dir=str(tmp_path))
    assert reopened.get_cached_lyrics("Neon Tide", "Low Harbor").source == "Imported"


def test_online_lookup_preserves_lyrics_imported_while_waiting(tmp_path, monkeypatch):
    service = LyricsService(cache_dir=str(tmp_path))

    def fetch(title, artist, duration):
        service.import_lyrics(title, artist, PLAIN)
        return SYNCED, "LRCLIB"

    monkeypatch.setattr(service, "_fetch_online", fetch)
    assert service.get_lyrics("Lantern", "Low Harbor").source == "Imported"
    assert service.get_cached_lyrics("Lantern", "Low Harbor").source == "Imported"


def test_prune_preserves_user_selected_lrclib_result(tmp_path, monkeypatch):
    service = LyricsService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_http_json", lambda *args, **kwargs: {"syncedLyrics": SYNCED})
    service.use_alternative("Lantern", "Low Harbor", 123)
    monkeypatch.setattr(service, "_fetch_online", lambda *args: (SYNCED, "LRCLIB"))
    service.get_lyrics("Other Song", "Low Harbor")
    assert service.prune_cache(max_files=0) == 1
    assert service.get_cached_lyrics("Lantern", "Low Harbor").source == "LRCLIB"


def test_lrclib_server_errors_are_not_cached_as_missing(tmp_path, monkeypatch):
    import urllib.error

    def unavailable(*args, **kwargs):
        raise urllib.error.HTTPError("https://lrclib.net", 503, "Unavailable", {}, None)

    service = LyricsService(cache_dir=str(tmp_path))
    monkeypatch.setattr(service, "_http_json", unavailable)
    monkeypatch.setattr(service, "_other_providers", lambda: [])
    assert service.get_lyrics("Lantern", "Low Harbor").source == "Offline"
    assert list(tmp_path.iterdir()) == []


class _Down:
    def get_lrc(self, term):
        raise ConnectionError("unreachable")


class _Has:
    def __init__(self, synced=None, plain=None):
        self.calls = 0
        self.lrc = Lyrics(synced=synced, unsynced=plain)

    def get_lrc(self, term):
        self.calls += 1
        return self.lrc


class _Empty:
    def get_lrc(self, term):
        return None


def _svc(tmp_path, monkeypatch, lrclib, providers):
    svc = LyricsService(cache_dir=str(tmp_path))
    monkeypatch.setattr(svc, "_fetch_lrclib", lambda *a, **k: lrclib)
    monkeypatch.setattr(svc, "_other_providers", lambda: providers)
    return svc


def test_lrclib_down_falls_back_to_other_sources(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, (None, None, False), [("Down", _Down()), ("NetEase", _Has(synced=SYNCED))])
    doc = svc.get_lyrics("Unlisted Song", "Nobody")
    assert doc.source == "NetEase" and doc.is_synced
    assert svc.get_cached_lyrics("Unlisted Song", "Nobody").source == "NetEase"   # source kept in the cache


def test_plain_lyrics_keep_the_search_going_for_synced(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, (None, PLAIN, True),
               [("Musixmatch", _Has(plain=PLAIN)), ("Megalobiz", _Has(synced=SYNCED))])
    doc = svc.get_lyrics("Unlisted Song", "Nobody")
    assert doc.source == "Megalobiz" and doc.is_synced


def test_plain_lyrics_used_when_no_source_has_timing(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, (None, None, True), [("Musixmatch", _Empty()), ("Genius", _Has(plain=PLAIN))])
    doc = svc.get_lyrics("Unlisted Song", "Nobody")
    assert doc.source == "Genius" and not doc.is_synced
    assert "Lantern" in doc.lines[0].text


def test_lrclib_synced_stops_the_search(tmp_path, monkeypatch):
    other = _Has(synced=SYNCED)
    svc = _svc(tmp_path, monkeypatch, (SYNCED, None, True), [("NetEase", other)])
    assert svc.get_lyrics("Unlisted Song", "Nobody").source == "LRCLIB"
    assert other.calls == 0


def test_offline_only_when_every_source_is_unreachable(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, (None, None, False), [("A", _Down()), ("B", _Down())])
    assert svc.get_lyrics("Unlisted Song", "Nobody").source == "Offline"

    svc = _svc(tmp_path, monkeypatch, (None, None, False), [("A", _Down()), ("B", _Empty())])
    doc = svc.get_lyrics("Unlisted Song", "Nobody")
    assert doc.source == "None"
    assert not any(f.name.endswith(".none.json") for f in tmp_path.iterdir())   # a source was down: ask again later


def test_not_found_everywhere_is_remembered(tmp_path, monkeypatch):
    svc = _svc(tmp_path, monkeypatch, (None, None, True), [("A", _Empty())])
    assert svc.get_lyrics("Unlisted Song", "Nobody").source == "None"
    assert any(f.name.endswith(".none.json") for f in tmp_path.iterdir())


def test_search_skips_results_for_other_songs(tmp_path, monkeypatch):
    import io, json as _json, urllib.error, urllib.request
    results = [
        {"trackName": "Rain", "artistName": "Someone Else", "duration": 200, "syncedLyrics": "[00:01.00] wrong artist"},
        {"trackName": "Lantern", "artistName": "Low Harbor", "duration": 400, "syncedLyrics": "[00:01.00] wrong length"},
        {"trackName": "Lantern (Live)", "artistName": "Low Harbor feat. Guest", "duration": 201,
         "syncedLyrics": "[00:01.00] right one"},
    ]

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, *a, **k):
        if "/api/get" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
        return Resp(_json.dumps(results).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    svc = LyricsService(cache_dir=str(tmp_path))
    synced, plain, reached = svc._fetch_lrclib("Lantern", "Low Harbor", 200)
    assert synced == "[00:01.00] right one" and reached

    results[:] = results[:2]                                   # only wrong songs: use none of them
    assert svc._fetch_lrclib("Lantern", "Low Harbor", 200) == (None, None, True)

def test_matching_album_can_use_published_timing_for_a_shortened_player_timeline(tmp_path, monkeypatch):
    svc = LyricsService(cache_dir=tmp_path)
    requests = []
    def fetch(url, **kwargs):
        requests.append(url)
        return {"trackName": "Lantern", "artistName": "Low Harbor", "albumName": "Harbor Record",
                "duration": 245, "syncedLyrics": "[00:12.00] Correct release"}
    monkeypatch.setattr(svc, "_http_json", fetch)
    # An old title-only download should not mask the selected release.
    svc._write_cache(svc._get_cache_path(svc._normalize_key("Lantern", "Low Harbor")),
                     {"source": "LRCLIB", "raw_lrc": "[00:11.00] Old source"})
    doc = svc.get_lyrics("Lantern", "Low Harbor", 239.885, "Harbor Record")
    assert doc.lines[0].start_time == 12
    assert len(requests) == 1 and "album_name=Harbor+Record" in requests[0]
    assert svc.get_cached_lyrics("Lantern", "Low Harbor", "Harbor Record").lines[0].start_time == 12
    assert svc.get_cached_lyrics("Lantern", "Low Harbor", "A Different Release") is None
    svc.import_lyrics("Lantern", "Low Harbor", "[00:13.00] My timing")
    assert svc.get_cached_lyrics("Lantern", "Low Harbor", "Harbor Record").lines[0].start_time == 13

def test_release_timing_prefers_corroborated_uploads_without_counting_duplicates(tmp_path, monkeypatch):
    svc = LyricsService(cache_dir=tmp_path)
    def upload(shift, artist="Low Harbor", duration=200):
        lyrics = "\n".join(f"[00:{i * 2 + 4 + shift:05.2f}] Original test cue {i}" for i in range(20))
        return {"trackName": "Lantern", "artistName": artist, "albumName": "Harbor Record",
                "duration": duration, "syncedLyrics": lyrics}

    release = upload(0.7)
    near = upload(0.08)
    wrong_artist = upload(0.72, artist="Someone Else")
    wrong_duration = upload(0.74, duration=203)
    rows = [near, near, near, wrong_artist, wrong_duration]
    monkeypatch.setattr(svc, "_http_json", lambda url, **kw: rows if "/search?" in url else release)
    assert svc._fetch_lrclib("Lantern", "Low Harbor", 200, "Harbor Record")[0] == release["syncedLyrics"]
    rows.extend([upload(0.04), upload(0.12)])
    assert svc._fetch_lrclib("Lantern", "Low Harbor", 200, "Harbor Record")[0] == near["syncedLyrics"]
