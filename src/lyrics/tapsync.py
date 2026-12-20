"""Turn tap-to-sync results into word-timed (enhanced) LRC.

The sync window sends each word's estimated or tapped start time. Taps anchor
the timeline. Estimates that conflict with those anchors are adjusted before
the timings are written as enhanced LRC.
"""
from typing import Dict, List

MIN_STEP = 2  # centiseconds


def _ts(ticks: int) -> str:
    minutes, remainder = divmod(ticks, 6000)
    seconds, fraction = divmod(remainder, 100)
    return f"{minutes:02d}:{seconds:02d}.{fraction:02d}"


def _bound_saved_edits(estimates: list[int], words: List[Dict]) -> list[int] | None:
    """Fit new taps around untouched saved words, if the saved timings allow it."""
    upper: list[int | None] = [None] * len(words)
    limit = None
    for index in range(len(words) - 1, -1, -1):
        if not words[index].get("tapped"):
            if limit is not None and estimates[index] > limit:
                return None
            limit = estimates[index]
        upper[index] = limit
        if limit is not None:
            limit -= MIN_STEP
    if upper and upper[0] is not None and upper[0] < 0:
        return None
    result = []
    earliest = 0
    for index, estimate in enumerate(estimates):
        maximum = upper[index]
        time = max(earliest, estimate if maximum is None else min(estimate, maximum))
        result.append(time)
        earliest = time + MIN_STEP
    return result


def build_enhanced_lrc(lines: List[Dict], *, untimed: bool = False, refine_saved: bool = False) -> str:
    rows = []
    word_rows = []
    words = []
    for line in lines:
        row = [w for w in line.get("words", []) if str(w.get("text", "")).strip()]
        if not row:
            continue
        if untimed and not any(w.get("tapped") for w in row):
            raise ValueError("Tap at least one word in every untimed line")
        rows.append((len(words), len(words) + len(row), round(float(line.get("start_time", 0)) * 100)))
        words.extend(row)
        word_rows.extend([len(rows) - 1] * len(row))

    estimates = [max(0, round(float(w.get("start_time", 0)) * 100)) for w in words]
    times = _bound_saved_edits(estimates, words) if refine_saved and not untimed else None
    if times is None:
        times = _fit_estimates(estimates, words, word_rows, untimed)

    out = []
    for start, end, line_estimate in rows:
        earliest = times[start - 1] + MIN_STEP if start else 0
        line_start = max(earliest, min(line_estimate, times[start]))
        if untimed:
            line_start = times[start]
        parts = [f"[{_ts(line_start)}]"]
        parts += [f"<{_ts(times[i])}> {str(words[i]['text']).strip()}" for i in range(start, end)]
        out.append(" ".join(parts))
    return "\n".join(out) + "\n"


def _fit_estimates(estimates: list[int], words: List[Dict], word_rows: list[int], untimed: bool) -> list[int]:
    times = list(estimates)
    anchor_index, anchor_time = -1, -MIN_STEP
    for index, word in enumerate(words):
        if not word.get("tapped"):
            continue
        distance = index - anchor_index
        tap_time = max(estimates[index], anchor_time + distance * MIN_STEP)
        # Fit the estimates between two taps. If they won't fit, space them between the anchors.
        segment = [anchor_time, *estimates[anchor_index + 1:index], tap_time]
        if untimed and (anchor_index < 0 or word_rows[anchor_index] != word_rows[index]):
            for step in range(1, distance):
                current = anchor_index + step
                before_tap = distance - step
                if anchor_index >= 0 and word_rows[current] == word_rows[anchor_index]:
                    times[current] = min(anchor_time + 30 * step, tap_time - MIN_STEP * before_tap)
                else:
                    previous = times[current - 1] + MIN_STEP if current else 0
                    times[current] = max(previous, tap_time - 30 * before_tap)
        elif untimed or any(b - a < MIN_STEP for a, b in zip(segment, segment[1:])):
            for step in range(1, distance):
                times[anchor_index + step] = anchor_time + (tap_time - anchor_time) * step // distance
        times[index] = tap_time
        anchor_index, anchor_time = index, tap_time

    for index in range(anchor_index + 1, len(words)):
        minimum = 0 if index == 0 else times[index - 1] + MIN_STEP
        if untimed and index:
            times[index] = times[index - 1] + 30
        else:
            times[index] = max(estimates[index], minimum)

    return times


def tapped_count(lines: List[Dict]) -> int:
    return sum(1 for line in lines for w in line.get("words", []) if w.get("tapped"))
