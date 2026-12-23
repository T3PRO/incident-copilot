"""Puts similar log lines into one pattern, after the idea of Drain (He et al., 2017).

"took 31 ms for /cart/77" and "took 950 ms for /cart/12" are the same pattern with other values.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from .parse import Entry

ANY = "<*>"
MASKS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22}\b", re.IGNORECASE), "<id>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", re.IGNORECASE), "<id>"),
    (re.compile(r"(?<![A-Za-z<])[-+]?\d+(?:[.,:]\d+)*(?=[a-zA-Z%]{0,3}\b|\W|$)"), "<n>"),
]
SAME = 0.6
"""The share of equal words that two lines need to be one pattern."""


def mask(word: str) -> str:
    for pattern, name in MASKS:
        word = pattern.sub(name, word)
    return word


@dataclass
class Pattern:
    level: str
    source: str
    words: list[str]
    entries: list[Entry] = field(default_factory=list)

    @property
    def text(self) -> str:
        """The pattern. A place that always had the same value shows it, but never an address."""
        words = list(self.words)
        for place, value in self.values(self.entries[0]).items():
            same = all(self.values(entry)[place] == value for entry in self.entries)
            if same and "<email>" not in words[place]:
                words[place] = value
        return " ".join(words)

    def values(self, entry: Entry) -> dict[int, str]:
        """What stood at the variable places of this entry."""
        raw = entry.message.split()
        return {n: raw[n] for n, word in enumerate(self.words) if "<" in word and ">" in word}


def _likeness(pattern: list[str], words: list[str]) -> float:
    return sum(a == b for a, b in zip(pattern, words, strict=True)) / max(len(words), 1)


def find_patterns(entries: Iterable[Entry]) -> list[Pattern]:
    groups: dict[tuple[str, str, int, str], list[Pattern]] = defaultdict(list)
    for entry in entries:
        words = [mask(word) for word in entry.message.split()]
        first = words[0] if words and "<" not in words[0] else ANY
        group = groups[entry.level, entry.source, len(words), first]
        best = max(group, key=lambda p: _likeness(p.words, words), default=None)
        if best is None or _likeness(best.words, words) < SAME:
            best = Pattern(entry.level, entry.source, words)
            group.append(best)
        else:
            best.words = [a if a == b else ANY for a, b in zip(best.words, words, strict=True)]
        best.entries.append(entry)
    return [pattern for group in groups.values() for pattern in group]
