# ruff: noqa: E501
"""Twelve invented incidents in an invented shop. The true cause of each one is known."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

BEGIN = datetime(2027, 3, 1, 8, 0, tzinfo=UTC)
MINUTES, INCIDENT = 120, 90


@dataclass
class Shop:
    """Normal traffic for two hours, with the errors that every real system has."""

    rng: random.Random
    lines: list[tuple[datetime, str]] = field(default_factory=list)
    skip: str = ""

    def log(self, minute: float, level: str, service: str, text: str) -> None:
        at = BEGIN + timedelta(minutes=minute)
        self.lines.append(
            (at, f"{at:%Y-%m-%d %H:%M:%S}.{at.microsecond // 1000:03} {level} [{service}] {text}")
        )

    def many(
        self,
        count: int,
        start: float,
        end: float,
        level: str,
        service: str,
        make: Callable[[], str],
    ) -> None:
        for _ in range(count):
            self.log(self.rng.uniform(start, end), level, service, make())

    def normal(self) -> None:
        r = self.rng
        host = lambda: f"host=web-{r.randint(1, 3)}"  # noqa: E731
        page = lambda: r.choice(["/cart", "/search", "/item", "/login"])  # noqa: E731
        ip = lambda: f"client=10.0.{r.randint(0, 20)}.{r.randint(1, 250)}"  # noqa: E731
        ms = lambda: f"{r.randint(5, 90)}ms"  # noqa: E731
        self.many(
            3000, 0, MINUTES, "INFO", "web", lambda: f"GET {page()} 200 in {ms()} {ip()} {host()}"
        )
        self.many(
            500,
            0,
            MINUTES,
            "INFO",
            "orders",
            lambda: f"order {r.randint(1000, 9999)} created {host()}",
        )
        self.many(
            400,
            0,
            MINUTES,
            "INFO",
            "payments",
            lambda: f"charged order {r.randint(1000, 9999)} in {ms()}",
        )
        self.many(
            300, 0, MINUTES, "ERROR", "web", lambda: f"client closed connection {ip()} {host()}"
        )
        self.many(
            60, 0, MINUTES, "WARN", "orders", lambda: f"retry 1 for order {r.randint(1000, 9999)}"
        )
        self.many(
            40,
            0,
            MINUTES,
            "WARN",
            "db",
            lambda: f"slow query took {r.randint(200, 900)}ms table=item",
        )
        self.many(
            12,
            0,
            MINUTES,
            "ERROR",
            "payments",
            lambda: f"card declined order {r.randint(1000, 9999)}",
        )
        for n in range(MINUTES // 5):
            if self.skip != "prices" or 5 * n < INCIDENT:
                self.log(
                    5 * n + 0.1,
                    "INFO",
                    "jobs",
                    f"price update finished, {r.randint(80, 120)} items",
                )
            self.log(
                5 * n + 0.2,
                "INFO",
                "db",
                f"checkpoint complete, wrote {r.randint(100, 900)} buffers",
            )
        for n in range(4):
            self.log(20 * n + 3, "INFO", "payments", "config loaded pool_size=20 timeout=5s")

    def failing_orders(self, count: int = 250, start: float = INCIDENT + 0.5) -> None:
        r = self.rng
        self.many(
            count,
            start,
            MINUTES,
            "ERROR",
            "web",
            lambda: f"POST /order 500 in {r.randint(900, 5000)}ms host=web-{r.randint(1, 3)}",
        )
        self.many(
            count // 2,
            start,
            MINUTES,
            "ERROR",
            "orders",
            lambda: f"order {r.randint(1000, 9999)} failed: upstream error",
        )


def disk(s: Shop) -> str:
    s.many(
        4,
        INCIDENT,
        INCIDENT + 2,
        "ERROR",
        "db",
        lambda: "could not extend file base/16384: No space left on device",
    )
    s.failing_orders()
    return "No space left"


def small_pool(s: Shop) -> str:
    s.log(INCIDENT, "INFO", "payments", "config loaded pool_size=2 timeout=5s")
    s.many(
        150,
        INCIDENT + 1,
        MINUTES,
        "ERROR",
        "payments",
        lambda: "timeout waiting for a free connection",
    )
    s.failing_orders()
    return "pool_size"


def certificate(s: Shop) -> str:
    s.many(
        200,
        INCIDENT,
        MINUTES,
        "ERROR",
        "payments",
        lambda: "TLS handshake with bank.example failed: certificate has expired",
    )
    s.failing_orders()
    return "certificate has expired"


def silent_job(s: Shop) -> str:
    s.many(
        80,
        INCIDENT + 6,
        MINUTES,
        "WARN",
        "orders",
        lambda: f"price of item {s.rng.randint(10, 99)} is older than 10 minutes",
    )
    s.many(
        40,
        INCIDENT + 12,
        MINUTES,
        "ERROR",
        "orders",
        lambda: f"order {s.rng.randint(1000, 9999)} rejected: stale price",
    )
    return "price update finished"


def bad_host(s: Shop) -> str:
    s.many(
        180,
        INCIDENT,
        MINUTES,
        "ERROR",
        "cache",
        lambda: (
            f"read timeout after {s.rng.randint(1000, 1100)}ms node=cache-{2 if s.rng.random() < 0.95 else 1}"
        ),
    )
    s.failing_orders(120)
    return "node=cache-2"


def bad_release(s: Shop) -> str:
    s.log(INCIDENT - 0.2, "INFO", "orders", "starting version 4.8.0")
    s.many(
        160,
        INCIDENT,
        MINUTES,
        "ERROR",
        "orders",
        lambda: (
            "unhandled error in create_order\nTraceback (most recent call last):\n  File \"orders.py\", line 88\nKeyError: 'voucher'"
        ),
    )
    s.failing_orders(200)
    return "voucher"


def memory(s: Shop) -> str:
    for n in range(12):
        s.log(INCIDENT - 24 + 2 * n, "WARN", "search", f"heap usage {70 + 2 * n}%")
    s.many(5, INCIDENT, MINUTES, "ERROR", "search", lambda: "process killed: out of memory")
    s.many(
        220, INCIDENT, MINUTES, "ERROR", "web", lambda: "GET /search 502 bad gateway from search"
    )
    return "out of memory"


def names(s: Shop) -> str:
    for service in ("orders", "payments", "web"):
        s.many(
            90,
            INCIDENT,
            MINUTES,
            "ERROR",
            service,
            lambda: "cannot resolve db.internal: temporary failure in name resolution",
        )
    s.failing_orders(300)
    return "name resolution"


def lock(s: Shop) -> str:
    s.many(
        3,
        INCIDENT,
        INCIDENT + 3,
        "WARN",
        "db",
        lambda: "ALTER TABLE item is waiting for AccessExclusiveLock",
    )
    s.many(
        200,
        INCIDENT + 1,
        MINUTES,
        "ERROR",
        "orders",
        lambda: "statement timeout while reading item",
    )
    s.failing_orders()
    return "AccessExclusiveLock"


def flood(s: Shop) -> str:
    s.many(
        4500,
        INCIDENT,
        MINUTES,
        "INFO",
        "web",
        lambda: (
            f"GET /search 200 in {s.rng.randint(90, 900)}ms client=10.9.9.9 host=web-{s.rng.randint(1, 3)}"
        ),
    )
    s.many(
        150, INCIDENT + 2, MINUTES, "WARN", "web", lambda: "all workers are busy, request queued"
    )
    s.failing_orders(100, INCIDENT + 3)
    return "client=10.9.9.9"


def queue(s: Shop) -> str:
    s.log(INCIDENT, "INFO", "queue", "partition 3 moved to broker-2, leader election started")
    s.many(
        120,
        INCIDENT + 1,
        MINUTES,
        "WARN",
        "orders",
        lambda: f"queue lag is {s.rng.randint(1000, 90000)} messages",
    )
    s.many(
        60,
        INCIDENT + 2,
        MINUTES,
        "ERROR",
        "orders",
        lambda: f"order {s.rng.randint(1000, 9999)} not confirmed in time",
    )
    return "leader election"


def flag(s: Shop) -> str:
    s.log(INCIDENT, "INFO", "web", "feature new_checkout switched on for all users by=ops")
    s.failing_orders(320)
    return "new_checkout"


SCENARIOS: dict[str, Callable[[Shop], str]] = {
    "disk full": disk,
    "smaller pool": small_pool,
    "expired certificate": certificate,
    "job stopped": silent_job,
    "one bad cache node": bad_host,
    "bad release": bad_release,
    "out of memory": memory,
    "name resolution": names,
    "waiting lock": lock,
    "flood from one client": flood,
    "queue leader change": queue,
    "feature switch": flag,
}


def build(name: str, seed: int) -> tuple[list[str], datetime, str]:
    """Log lines, the true start, and a text that only the cause has."""
    shop = Shop(random.Random(f"{name}{seed}"), skip="prices" if name == "job stopped" else "")
    shop.normal()
    marker = SCENARIOS[name](shop)
    lines = [line for _, text in sorted(shop.lines) for line in text.split("\n")]
    return lines, BEGIN + timedelta(minutes=INCIDENT), marker
