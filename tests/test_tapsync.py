import os
import shutil
import pytest
from src.core.parser import LRCParser
from src.lyrics.service import LyricsService
from src.lyrics.tapsync import build_enhanced_lrc, tapped_count

CACHE = "tests/test_cache_tap"

LINES = [
    {"text": "Lanterns drift across the bay", "start_time": 1.0, "words": [
        {"text": "Lanterns", "start_time": 1.05, "tapped": True},
        {"text": "drift", "start_time": 1.62, "tapped": True},
        {"text": "across", "start_time": 1.60, "tapped": True},   # late/duplicate tap
        {"text": "the", "start_time": 2.40},
        {"text": "bay", "start_time": 2.70},
    ]},
    {"text": "Every window holds a light", "start_time": 4.0, "words": [
        {"text": "Every", "start_time": 4.1}, {"text": "window", "start_time": 4.5},
        {"text": "holds", "start_time": 5.0}, {"text": "a", "start_time": 5.3}, {"text": "light", "start_time": 5.5},
    ]},
]


def test_build_enhanced_lrc_keeps_words_in_order():
    lrc = build_enhanced_lrc(LINES)
    first = lrc.splitlines()[0]
    assert first.startswith("[00:01.00] <00:01.05> Lanterns <00:01.62> drift")
    # the out-of-order tap is nudged forward instead of going backwards
    assert "<00:01.64> across" in first
    assert tapped_count(LINES) == 3


def test_tapped_timing_saved_and_preferred():
    shutil.rmtree(CACHE, ignore_errors=True)
    try:
        svc = LyricsService(cache_dir=CACHE)
        doc = svc.save_tapped_lrc("Unlisted Song", "Nobody In Particular", build_enhanced_lrc(LINES))
        assert doc.source == "Tapped" and doc.has_word_sync
        assert abs(doc.lines[0].words[1].start_time - 1.62) < 0.01
        again = svc.get_cached_lyrics("Unlisted Song", "Nobody In Particular")
        assert again.source == "Tapped"
        svc.delete_tapped("Unlisted Song", "Nobody In Particular")
        assert svc.get_cached_tapped("Unlisted Song", "Nobody In Particular") is None
    finally:
        shutil.rmtree(CACHE, ignore_errors=True)


def test_early_tap_moves_conflicting_estimates_instead_of_losing_tap():
    lines = [
        {"start_time": 1, "words": [{"text": "Hold", "start_time": 1, "tapped": True},
                                    {"text": "the", "start_time": 8}]},
        {"start_time": 4, "words": [{"text": "light", "start_time": 4, "tapped": True},
                                    {"text": "here", "start_time": 6}]},
    ]
    doc = LRCParser().parse(build_enhanced_lrc(lines))
    assert [[word.start_time for word in line.words] for line in doc.lines] == [[1, 2.5], [4, 6]]
    assert doc.lines[1].start_time == 4


def test_untimed_lines_need_an_anchor_and_keep_instrumental_gaps():
    lines = [
        {"words": [{"text": "Hold", "start_time": 2, "tapped": True}, {"text": "on"}]},
        {"words": [{"text": "Stay", "start_time": 12}, {"text": "here"}]},
    ]
    with pytest.raises(ValueError, match="every untimed line"):
        build_enhanced_lrc(lines, untimed=True)
    lines[1]["words"][0]["tapped"] = True
    doc = LRCParser().parse(build_enhanced_lrc(lines, untimed=True))
    assert [line.start_time for line in doc.lines] == [2, 12]
    assert [[word.start_time for word in line.words] for line in doc.lines] == [[2, 2.3], [12, 12.3]]


def test_timestamp_rounding_carries_into_next_minute():
    lines = [{"words": [{"text": "Now", "start_time": 59.999, "tapped": True}]}]
    assert "<01:00.00>" in build_enhanced_lrc(lines)


@pytest.mark.parametrize(("retap", "expected"), [(1.5, 1.5), (0.5, 1.02), (5.0, 2.98)])
def test_retapping_saved_word_preserves_its_neighbors(retap, expected):
    lines = [
        {"start_time": 1, "words": [
            {"text": "One", "start_time": 1},
            {"text": "two", "start_time": retap, "tapped": True},
        ]},
        {"start_time": 3, "words": [{"text": "Three", "start_time": 3}]},
    ]
    doc = LRCParser().parse(build_enhanced_lrc(lines, refine_saved=True))
    assert [[word.start_time for word in line.words] for line in doc.lines] == [[1, expected], [3]]
