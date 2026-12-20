"""Conservatively align existing word timestamps with playback onset evidence."""
import numpy as np


def estimate_lyric_offset(frame_times, onsets, lyric_starts, *, word_timed=True) -> int | None:
    """Return milliseconds to add to the lyric clock, or None for ambiguous audio.

    Frame and word times share the player's timebase. A word whose audio comes
    after its tag needs a negative correction, so the lyric clock runs behind.
    """
    times = np.asarray(frame_times, dtype=float)
    values = np.asarray(onsets, dtype=float)
    if len(times) < 250 or times[-1] - times[0] < 18:
        return None
    spacing = np.diff(times)
    if np.any(spacing <= 0) or spacing.max() > 0.2:
        return None
    anchors = np.unique(np.asarray(lyric_starts, dtype=float))
    shifts = np.arange(-1.5, 1.501, 0.025)
    anchors = anchors[(anchors > times[0] + 1.65) & (anchors < times[-1] - 1.65)]
    minimum, span = (16, 12) if word_timed else (8, 23)
    if len(anchors) < minimum or anchors[-1] - anchors[0] < span:
        return None
    # Compress extreme hits and integrate over a short neighborhood. A useful
    # match should be spread across words, rather than explained by a few drums.
    ceiling = np.quantile(values, 0.94)
    if ceiling <= 1e-6:
        return None
    evidence = np.clip(values / ceiling, 0, 1)
    evidence = np.convolve(evidence, [0.16, 0.25, 0.18, 0.25, 0.16], mode="same")
    scores = np.interp(anchors[:, None] + shifts, times, evidence)
    combined = scores.mean(axis=0)
    peak = int(np.argmax(combined))
    if abs(shifts[peak]) >= 1.42:
        return None
    rivals = np.abs(shifts - shifts[peak]) >= 0.19
    separation = 0.04 if word_timed else 0.075
    if combined[peak] - combined[rivals].max() < separation:
        return None
    for half in np.array_split(scores, 2):
        score = half.mean(axis=0)
        if abs(shifts[int(np.argmax(score))] - shifts[peak]) > 0.15:
            return None
        if score[peak] - np.median(score) < 0.065:
            return None
    offset = -round(float(shifts[peak]) * 1000)
    return 0 if abs(offset) <= 75 else offset
