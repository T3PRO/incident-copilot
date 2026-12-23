import io
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from incident_copilot import compare, draft, find_start, parse
from incident_copilot.cli import main
from incident_copilot.draft import Draft, Statement, as_markdown, collect
from incident_copilot.models import ModelError
from incident_copilot.patterns import find_patterns, mask

BEGIN = datetime(2027, 3, 1, 8, tzinfo=UTC)


def line(minute: float, text: str) -> str:
    return f"{BEGIN + timedelta(minutes=minute):%Y-%m-%dT%H:%M:%S}Z {text}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027-03-01T08:00:00Z ERROR [db] disk full", ("ERROR", "db", "disk full")),
        ("2027-03-01 08:00:00,000 [web] WARNING: slow", ("WARN", "web", "slow")),
        ("2027-03-01 09:00:00 +0100 orders: started", ("INFO", "orders", "started")),
        ("[2027-03-01T08:00:00.000+00:00] no level here", ("INFO", "", "no level here")),
        (
            '{"ts": "2027-03-01T08:00:00Z", "level": "FATAL", "logger": "a", "msg": "x", "i": 7}',
            ("ERROR", "a", "x i=7"),
        ),
        ('{"time": 1803888000000, "message": "ms"}', ("INFO", "", "ms")),
        ('{"time": 1803888000, "message": "s"}', ("INFO", "", "s")),
    ],
)
def test_formats(text: str, expected: tuple[str, str, str]) -> None:
    (entry,) = parse([text])
    assert entry.at == BEGIN
    assert (entry.level, entry.source, entry.message) == expected


def test_stack_traces_and_odd_lines() -> None:
    lines = [
        "a line before the first time",
        line(1, "ERROR [a] failed"),
        "Traceback (most recent call last):",
        '  File "x.py", line 1',
        "KeyError: 'voucher'",
        "",
        line(0, "INFO [a] earlier"),
        "{not json",
        '{"message": "no time"}',
    ]
    first, second = parse(lines)
    assert first.message.startswith("earlier")
    assert second.message == "failed | KeyError: 'voucher'"


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("31ms", "<n>ms"),
        ("time=31.5ms", "time=<n>ms"),
        ("/cart/77/items", "/cart/<n>/items"),
        ("10.0.3.7:5432", "<ip>"),
        ("ada@mail.example", "<email>"),
        ("9f1c2b7ad0", "<id>"),
        ("1b4e28ba-2fa1-11d2-883f-0016d3cca427", "<id>"),
        ("db-2", "db-<n>"),
        ("http2", "http2"),
        ("facade", "facade"),
    ],
)
def test_masks(word: str, expected: str) -> None:
    assert mask(word) == expected


def test_patterns() -> None:
    lines = [line(n, f"INFO [w] user {name} opened page {n}") for n, name in enumerate("abcd")]
    lines += [
        line(5, "INFO [w] cache is now full again"),
        line(6, "ERROR [w] user a opened page 3"),
    ]
    found = find_patterns(parse(lines))
    assert sorted((p.level, p.text, len(p.entries)) for p in found) == [
        ("ERROR", "user a opened page 3", 1),
        ("INFO", "cache is now full again", 1),
        ("INFO", "user <*> opened page <n>", 4),
    ]


def incident() -> list[str]:
    """100 quiet minutes, then 20 bad ones."""
    lines = [line(n, "INFO [jobs] heartbeat") for n in range(100)]
    lines += [line(n / 2, f"INFO [web] served in {n}ms node=n-{n % 3}") for n in range(240)]
    lines += [line(10 * n, "ERROR [web] client left") for n in range(12)]
    lines += [line(20 * n, "INFO [pay] loaded pool=20") for n in range(5)]
    lines += [line(100, "INFO [pay] loaded pool=2")]
    lines += [line(100 + n / 5, "ERROR [pay] no free connection") for n in range(100)]
    lines += [line(100 + n / 5, f"WARN [cache] timeout {n}ms node=n-2") for n in range(100)]
    lines += [line(n * 10, f"WARN [cache] timeout {n}ms node=n-{n % 3}") for n in range(10)]
    return lines


def test_compare() -> None:
    entries = parse(incident())
    start = find_start(entries)
    assert abs(start - BEGIN - timedelta(minutes=100)) <= timedelta(minutes=1)
    found = {(f.kind, f.source): f for f in compare(entries, BEGIN + timedelta(minutes=100))}
    assert {("new", "pay"), ("more", "cache"), ("gone", "jobs")} < set(found)
    assert len(found) == 4
    assert found["new", "pay"].during == 100
    assert found["more", "cache"].details == ("node=n-2 in 100% of these lines (30% before)",)
    assert found["gone", "jobs"].first == BEGIN + timedelta(minutes=99)
    changed = next(f for f in found.values() if "pool" in f.text)
    assert changed.details[0] == "pool=2, but always pool=20 before"


def test_quiet_logs_show_nothing() -> None:
    """Random but equal traffic. Findings here would be false alarms."""
    alarms = 0
    for seed in range(40):
        rng = random.Random(seed)
        lines = [
            line(
                rng.uniform(0, 120), f"{rng.choice(['ERROR', 'INFO', 'WARN'])} [s{n % 5}] step {n}"
            )
            for n in range(600)
        ]
        entries = parse(lines)
        alarms += len(compare(entries, BEGIN + timedelta(minutes=90)))
        with pytest.raises(ValueError, match="does not jump"):
            find_start(entries)
    # 40 runs with 15 patterns each.
    assert alarms <= 12


def test_bad_start() -> None:
    entries = parse(incident())
    with pytest.raises(ValueError, match="inside"):
        compare(entries, BEGIN - timedelta(minutes=1))
    with pytest.raises(ValueError, match="not enough"):
        find_start([])


class Fake:
    name = "fake"

    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.seen = ""

    def fill(self, system: str, text: str, schema: dict[str, Any]) -> str:
        self.seen = text
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


EVIDENCE = (
    "08:00:01 INFO [pay] loaded pool=<n> (new, 1 times; first in the incident at 08:00:01)",
    "08:00:05 ERROR [pay] no free connection (new, 150 times; first in the incident at 08:00:05)",
)


def test_each_sentence_is_checked() -> None:
    reply = Draft(
        timeline=[
            Statement(evidence=[1], text="At 08:00 the pool was loaded again [1]."),
            Statement(evidence=[2], text="150 requests found no connection."),
            Statement(evidence=[2], text="It started at 08:00:00."),
            Statement(evidence=[2], text="About 3,000 customers were affected."),
            Statement(evidence=[7], text="The network failed."),
            Statement(evidence=[], text="It was a Monday."),
            Statement(evidence=[1], text="150 requests failed."),
        ],
        cause=Statement(evidence=[1, 2], text="The new pool setting may be the cause."),
        checks=["Compare the pool setting"],
    )
    model = Fake(reply.model_dump_json())
    report = draft(EVIDENCE, BEGIN, model)
    assert "1. 08:00:01" in model.seen
    assert [s.text[:12] for s in report.timeline] == [
        "At 08:00 the",
        "150 requests",
        "It started a",
    ]
    assert report.cause == reply.cause
    assert [text.rsplit("(", 1)[1] for text in report.removed] == [
        "3,000 is not in the cited evidence)",
        "evidence that does not exist)",
        "no evidence)",
        "150 is not in the cited evidence)",
    ]
    text = as_markdown(report)
    assert "The new pool setting may be the cause. [1, 2]" in text
    assert "## Removed" in text


def test_an_invented_cause_is_removed_too() -> None:
    reply = Draft(
        timeline=[Statement(evidence=[2], text="No free connection.")],
        cause=Statement(evidence=[2], text="Version 4.8 is the cause."),
        checks=[],
    )
    report = draft(EVIDENCE, BEGIN, Fake(reply.model_dump_json()))
    assert (report.cause, len(report.timeline), len(report.removed)) == (None, 1, 1)


@pytest.mark.parametrize("reply", ["{}", "no json", ModelError("offline")])
def test_without_a_good_reply_the_evidence_stays(reply: str | Exception) -> None:
    report = draft(EVIDENCE, BEGIN, Fake(reply))
    assert report.note.startswith("No summary: ")
    assert report.evidence == EVIDENCE


def test_no_personal_values_in_the_evidence() -> None:
    lines = [line(n / 10, "INFO [w] ok") for n in range(1000)]
    lines += [line(90 + n / 5, "ERROR [w] login failed for ada@mail.example") for n in range(40)]
    evidence = collect(compare(parse(lines), BEGIN + timedelta(minutes=90)))
    assert "login failed for <email>" in evidence[-1]
    assert "ada" not in " ".join(evidence)


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any) -> None:
    logs = tmp_path / "app.log"
    logs.write_text("\n".join(incident()))
    assert main([str(logs), "--event", "2027-03-01T09:39:00=deploy of 4.8.0"]) == 0
    out = capsys.readouterr().out
    assert "09:39:00 EVENT deploy of 4.8.0" in out
    assert "pool=2, but always pool=20 before" in out
    monkeypatch.setattr("sys.stdin", io.StringIO(logs.read_text()))
    assert main(["--start", "2027-03-01T09:40:00"]) == 0
    assert "no free connection" in capsys.readouterr().out
    assert main([str(tmp_path / "missing.log")]) == 2
    with pytest.raises(SystemExit):
        main([str(logs), "--event", "nothing"])
