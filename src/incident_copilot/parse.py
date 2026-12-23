"""Reads log lines: JSON, or text that starts with a time."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

TIME = re.compile(
    r"\[?(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d{1,9})?(?: ?(?:Z|[+-]\d\d:?\d\d))?)\]?\s*"
)
LEVEL = re.compile(
    r"[\[(]?\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|CRITICAL|FATAL)\b[\])]?:?\s*",
    re.IGNORECASE,
)
SOURCE = re.compile(r"(?:\[([\w./-]{1,60})\]|([\w./-]{1,60}):)\s+")
LEVELS = {"NOTICE": "INFO", "WARNING": "WARN", "CRITICAL": "ERROR", "FATAL": "ERROR"}
KEYS = {
    "at": ("ts", "time", "timestamp", "@timestamp", "datetime"),
    "level": ("level", "severity", "levelname", "lvl"),
    "source": ("service", "logger", "source", "component", "app"),
    "message": ("message", "msg", "event"),
}


@dataclass
class Entry:
    at: datetime
    level: str
    source: str
    message: str
    line: int


def _time(value: Any) -> datetime | None:
    try:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
        found = datetime.fromisoformat(str(value).replace(",", ".").replace(" +", "+"))
    except (ValueError, OverflowError, OSError):
        return None
    # A time without a zone is taken as UTC.
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def _level(text: str) -> str:
    return LEVELS.get(text.upper(), text.upper())


def _json(text: str, line: int) -> Entry | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    found = {name: next((k for k in keys if k in data), "") for name, keys in KEYS.items()}
    at = _time(data.get(found["at"]))
    if at is None:
        return None
    rest = {key: value for key, value in data.items() if key not in found.values()}
    message = str(data.get(found["message"], ""))
    # Other fields become part of the message, so that they can be compared too.
    message += "".join(f" {key}={str(value).replace(' ', '_')}" for key, value in rest.items())
    level = _level(str(data.get(found["level"], "INFO")))
    return Entry(at, level, str(data.get(found["source"], "")), message.strip(), line)


def _text(text: str, line: int) -> Entry | None:
    match = TIME.match(text)
    at = _time(match[1]) if match else None
    if match is None or at is None:
        return None
    rest, level, source = text[match.end() :], "INFO", ""
    # The level and the source can come in both orders.
    for _ in range(2):
        if found := LEVEL.match(rest):
            level, rest = _level(found[1]), rest[found.end() :]
        if not source and (found := SOURCE.match(rest)):
            source, rest = found[1] or found[2], rest[found.end() :]
    return Entry(at, level, source, rest.strip(), line)


def parse(lines: Iterable[str]) -> list[Entry]:
    """Entries in order of time. A line without a time belongs to the entry before it."""
    entries: list[Entry] = []
    last_of: dict[int, str] = {}
    for number, raw in enumerate(lines, 1):
        text = raw.rstrip()
        if not text:
            continue
        entry = _json(text, number) if text.startswith("{") else _text(text, number)
        if entry:
            entries.append(entry)
        elif entries and not text[0].isspace():
            # In a stack trace, the last line without spaces in front is the error itself.
            last_of[len(entries) - 1] = text
    for index, text in last_of.items():
        entries[index].message += f" | {text}"
    return sorted(entries, key=lambda entry: entry.at)
