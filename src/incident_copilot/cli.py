"""Command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

from .compare import compare, find_start
from .draft import as_markdown, collect, draft
from .models import ModelError, make_model
from .parse import parse


def _lines(paths: Sequence[Path]) -> Iterator[str]:
    if not paths:
        yield from sys.stdin
    for path in paths:
        with path.open(encoding="utf-8", errors="replace") as file:
            yield from file


def _time(text: str) -> datetime:
    found = datetime.fromisoformat(text)
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def _event(text: str) -> tuple[datetime, str]:
    when, _, what = text.partition("=")
    if not what:
        raise argparse.ArgumentTypeError("use TIME=TEXT")
    return _time(when), what


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="incident", description="Finds what changed in logs when an incident started."
    )
    parser.add_argument("logs", nargs="*", type=Path, help="log files, or nothing for stdin")
    parser.add_argument("--start", type=_time, help="when it started. Default: found from errors")
    parser.add_argument(
        "--event", type=_event, action="append", default=[], metavar="TIME=TEXT",
        help="something else that happened, such as a deployment",
    )  # fmt: skip
    parser.add_argument("--summary", choices=["ollama", "claude"], help="let a model write it")
    parser.add_argument("--model", help="name of the model")
    parser.add_argument("--limit", type=int, default=10, help="how many findings to show")
    args = parser.parse_args(argv)
    try:
        entries = parse(_lines(args.logs))
        start = args.start or find_start(entries)
        evidence = collect(compare(entries, start), args.event, args.limit)
        model = make_model(args.summary, args.model) if args.summary else None
        print(as_markdown(draft(evidence, start, model)))
    except (OSError, ValueError, ModelError) as error:
        print(f"incident: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
