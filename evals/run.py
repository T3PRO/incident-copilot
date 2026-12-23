"""Is the true cause near the top of the list?

uv run python evals/run.py                     # a few seconds, no model
uv run python evals/run.py --model ollama      # also: does the summary name the cause?
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from scenarios import SCENARIOS, build

from incident_copilot import Finding, compare, draft, find_start, parse
from incident_copilot.draft import collect
from incident_copilot.models import make_model
from incident_copilot.patterns import find_patterns


def rank(texts: Sequence[str], marker: str) -> int:
    return next((n for n, text in enumerate(texts, 1) if marker in text), 99)


def shown(finding: Finding) -> str:
    return finding.text + " " + " ".join(finding.details)


def without_model(seeds: int) -> None:
    totals: dict[str, Counter[str]] = {"tool": Counter(), "frequent": Counter(), "first": Counter()}
    wrong_start = 0
    print("| Cause | Rank | Rank by most frequent error | Rank by first error |\n|---|---|---|---|")
    for name in SCENARIOS:
        ranks: dict[str, list[int]] = {way: [] for way in totals}
        for seed in range(seeds):
            lines, start, marker = build(name, seed)
            entries = parse(lines)
            try:
                found = find_start(entries)
            except ValueError:
                found = None
            if found is None or abs(found - start) > timedelta(minutes=3):
                wrong_start += 1
            ranks["tool"].append(rank([shown(f) for f in compare(entries, start)], marker))
            bad = [
                p for p in find_patterns(e for e in entries if e.at >= start) if p.level != "INFO"
            ]
            by_count = sorted(bad, key=lambda p: -len(p.entries))
            ranks["frequent"].append(rank([p.text for p in by_count], marker))
            by_time = sorted(bad, key=lambda p: p.entries[0].at)
            ranks["first"].append(rank([p.text for p in by_time], marker))
        cells = []
        for way, values in ranks.items():
            totals[way]["top 1"] += sum(value == 1 for value in values)
            totals[way]["top 3"] += sum(value <= 3 for value in values)
            middle = sorted(values)[len(values) // 2]
            cells.append(str(middle) if middle < 99 else "not found")
        print(f"| {name} | {' | '.join(cells)} |")
    runs = seeds * len(SCENARIOS)
    for way, counts in totals.items():
        print(f"{way}: first place {counts['top 1']}/{runs}, first three {counts['top 3']}/{runs}")
    print(f"start found within 3 minutes: {runs - wrong_start}/{runs}")


def with_model(kind: str, model_name: str | None, output: Path) -> None:
    model = make_model(kind, model_name)
    rows, right = [], 0
    for name in SCENARIOS:
        lines, start, marker = build(name, 0)
        evidence = collect(compare(parse(lines), start))
        started = time.perf_counter()
        report = draft(evidence, start, model)
        cited = [evidence[n - 1] for n in report.cause.evidence] if report.cause else []
        ok = any(marker in line for line in cited)
        right += ok
        rows.append(
            {
                "scenario": name,
                "cause_is_cited": ok,
                "cause_in_evidence": any(marker in line for line in evidence),
                "cause": report.cause.text if report.cause else None,
                "cause_evidence": cited,
                "timeline": [s.text for s in report.timeline],
                "checks": list(report.checks),
                "removed": list(report.removed),
                "note": report.note,
                "seconds": round(time.perf_counter() - started, 1),
            }
        )
        print(ok, name, rows[-1]["cause"], len(report.removed), report.note, flush=True)
    result = {"model": model.name, "right": right, "of": len(rows), "rows": rows}
    output.write_text(json.dumps(result, indent=1) + "\n")
    print(f"the cause is cited: {right}/{len(rows)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--model", choices=["ollama", "claude"])
    parser.add_argument("--model-name")
    parser.add_argument("--output", type=Path, default=Path("evals/results/model.json"))
    args = parser.parse_args()
    if args.model:
        with_model(args.model, args.model_name, args.output)
    else:
        without_model(args.seeds)


if __name__ == "__main__":
    main()
