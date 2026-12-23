"""Compares the time of the incident with the time before."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from .parse import Entry
from .patterns import Pattern, find_patterns

WEIGHT = {"ERROR": 2.0, "WARN": 1.5}
SHOW = 8.0
"""Smaller changes are not shown. In random logs, 1 of 70 unchanged patterns is above this."""


@dataclass(frozen=True)
class Finding:
    kind: str
    """new, more, less or gone"""
    level: str
    source: str
    text: str
    before: int
    during: int
    first: datetime
    """The first time during the incident. For "gone" and "less": the last time before the gap."""
    score: float
    details: tuple[str, ...]
    """Values that stand out, such as 'host=db-2 in 96% of the lines (33% before)'."""


def _surprise(count: float, expected: float) -> float:
    """How strange a count is, if `expected` was normal (likelihood ratio, Poisson)."""
    return 2 * ((count * math.log(count / expected) if count else 0) - (count - expected))


def find_start(entries: Sequence[Entry]) -> datetime:
    """The moment at which the number of errors and warnings changes the most."""
    if len(entries) < 2:
        raise ValueError("there are not enough log lines")
    first, last = entries[0].at, entries[-1].at
    bad = [e.at for e in entries if e.level in WEIGHT]
    step = max((last - first) / 120, timedelta(seconds=1))
    best, start = 0.0, None
    for n in range(6, 119):
        cut = first + n * step
        if cut >= last:
            break
        left = bisect_left(bad, cut)
        right = len(bad) - left
        share = (cut - first) / (last - first)
        gain = _surprise(left, len(bad) * share or 1) + _surprise(
            right, len(bad) * (1 - share) or 1
        )
        if right / (1 - share) > left / share and gain > best:
            best, start = gain, cut
    # 10.8 would be one false alarm in 1,000 for a single cut. We try many cuts.
    if start is None or best < 25:
        raise ValueError("the number of errors does not jump: give the start time yourself")
    return start


def _name(pattern: Pattern, place: int, value: str) -> str:
    return value if "=" in value or not place else f"{pattern.words[place - 1]} {value}"


def _changed(pattern: Pattern, start: datetime) -> list[tuple[datetime, str]]:
    """Places that always had one value, and now have another one, such as pool_size=2."""
    found = []
    before = [pattern.values(entry) for entry in pattern.entries if entry.at < start]
    for place in before[0] if len(before) >= 3 else ():
        old = {values[place] for values in before}
        if len(old) > 1:
            continue
        for entry in pattern.entries:
            value = pattern.values(entry)[place]
            if entry.at >= start and value not in old:
                text = f"{_name(pattern, place, value)}, but always {old.pop()} before"
                found.append((entry.at, text))
                break
    return found


def _details(pattern: Pattern, start: datetime) -> tuple[str, ...]:
    before: dict[int, Counter[str]] = {}
    during: dict[int, Counter[str]] = {}
    for entry in pattern.entries:
        for place, value in pattern.values(entry).items():
            side = before if entry.at < start else during
            side.setdefault(place, Counter())[value] += 1
    found = []
    for place, values in during.items():
        if "<email>" in pattern.words[place]:
            continue
        if len(values.keys() | before.get(place, Counter()).keys()) == 1:
            continue  # the text of the pattern shows it already
        value, count = values.most_common(1)[0]
        share = count / values.total()
        old = before.get(place, Counter())
        old_share = old[value] / old.total() if old else 0
        if values.total() >= 5 and share >= 0.7 and share - old_share >= 0.3:
            label = _name(pattern, place, value)
            then = f" ({old_share:.0%} before)" if old else ""
            found.append(f"{label} in {share:.0%} of these lines{then}")
    return tuple(found)


def _finding(pattern: Pattern, start: datetime, ratio: float) -> Finding | None:
    before = [entry.at for entry in pattern.entries if entry.at < start]
    during = [entry.at for entry in pattern.entries if entry.at >= start]
    # Half a line more than seen, because "never before" does not mean "impossible".
    expected = (len(before) + 0.5) * ratio
    surprise = _surprise(len(during), expected)
    kind = ("more" if before else "new") if len(during) > expected else "less" if during else "gone"
    changed = _changed(pattern, start)
    details = (*(text for _, text in changed), *_details(pattern, start))
    if changed:
        surprise = max(surprise, SHOW)
    if surprise < SHOW and not (kind == "new" or details):
        return None
    # Errors come first in the list, but they do not need less surprise to be shown.
    score = surprise * WEIGHT.get(pattern.level, 1.0)
    first = before[-1] if kind == "gone" else during[0]
    return Finding(
        kind,
        pattern.level,
        pattern.source,
        pattern.text,
        len(before),
        len(during),
        first,
        score,
        details,
    )


def compare(entries: Sequence[Entry], start: datetime) -> list[Finding]:
    """What changed at `start`, the most surprising first."""
    if not entries or not entries[0].at < start <= entries[-1].at:
        raise ValueError("the start must be inside the time of the logs")
    ratio = (entries[-1].at - start) / (start - entries[0].at)
    found = [_finding(pattern, start, ratio) for pattern in find_patterns(entries)]
    return sorted((f for f in found if f), key=lambda f: (-f.score, f.first))
