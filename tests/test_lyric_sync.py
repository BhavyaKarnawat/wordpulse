import numpy as np
import pytest

from src.audio.lyric_sync import estimate_lyric_offset
from src.core.bridge import UIBridge


@pytest.mark.parametrize("lag, expected", [(0.425, -425), (-0.325, 325), (0.04, 0)])
def test_audio_alignment_recovers_supported_shift(lag, expected):
    random = np.random.default_rng(62)
    times = np.arange(0, 33, 0.02)
    words = 3 + np.cumsum(random.uniform(0.44, 0.93, 38))
    energy = random.uniform(0, 0.085, len(times))
    for word in words:
        energy += np.exp(-((times - word - lag) / 0.04) ** 2)
    assert estimate_lyric_offset(times, energy, words) == pytest.approx(expected, abs=25)


def test_audio_alignment_abstains_on_repeating_hits_and_inconsistent_sections():
    times = np.arange(0, 34, 0.02)
    periodic = np.arange(3, 31, 0.5)
    energy = sum(np.exp(-((times - word - 0.3) / 0.04) ** 2) for word in periodic)
    assert estimate_lyric_offset(times, energy, periodic) is None
    random = np.random.default_rng(62)
    words = 3 + np.cumsum(random.uniform(0.44, 0.93, 38))
    energy = sum(np.exp(-((times - word - lag) / 0.04) ** 2)
                 for part, lag in zip(np.array_split(words, 2), [0.4, -0.45]) for word in part)
    assert estimate_lyric_offset(times, energy, words) is None
    assert estimate_lyric_offset(times[:200], energy[:200], words) is None


def test_auto_offset_yields_to_manual_offsets_and_can_be_disabled():
    cfg = {"auto_lyric_offset_ms": -250, "experimental_audio_alignment": True}
    assert UIBridge.lyric_offset_ms(cfg) == -250
    assert UIBridge.lyric_offset_ms(dict(cfg, experimental_audio_alignment=False)) == 0
    assert UIBridge.lyric_offset_ms(dict(cfg, song_offset_ms=100)) == 100
    assert UIBridge.lyric_offset_ms(dict(cfg, song_offset_ms=100, timing_offset_ms=-100)) == 0

def test_alignment_can_use_sparse_line_markers_without_estimated_words():
    random = np.random.default_rng(108)
    times = np.arange(0, 47, 0.02)
    lines = np.array([3, 6.3, 9.2, 13.5, 18, 21.8, 26.1, 30.4, 36.2, 41.1])
    energy = random.uniform(0, 0.04, len(times))
    for line in lines:
        energy += np.exp(-((times - line - 0.525) / 0.038) ** 2)
    assert estimate_lyric_offset(times, energy, lines, word_timed=False) == pytest.approx(-525, abs=25)
    assert estimate_lyric_offset(times, energy, lines) is None
