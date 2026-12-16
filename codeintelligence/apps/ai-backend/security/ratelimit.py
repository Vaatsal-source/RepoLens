"""Sliding-window rate limiter on Postgres: advisory locks + time buckets.

Each (key, bucket) row counts requests in one fixed window. The effective count blends the previous bucket
(weighted by how much of it still overlaps the sliding window) with the current one, which smooths the
burst-at-the-boundary problem of plain fixed windows. A transaction-scoped advisory lock keyed on the limiter
key serialises concurrent checks across threads, workers and server instances without a Redis dependency.
"""
import math
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import text

from storage.models import RateLimitBucket
from storage.postgres_client import SessionLocal, engine

_local_lock = threading.Lock()  # SQLite (tests/dev) has no advisory locks; serialise in-process instead


@dataclass
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds, 0 when allowed


def _retry_after(prev: int, cur: int, frac: float, window: int, limit: int, cost: int, estimated: float) -> int:
    need = estimated + cost - limit  # how much of the window's weight must decay away
    if prev > 0:
        extra_fraction = need / prev
        if frac + extra_fraction <= 1:
            return max(1, math.ceil(extra_fraction * window))
    to_next_bucket = (1 - frac) * window
    overflow = max(0.0, cur + cost - limit)
    return max(1, math.ceil(to_next_bucket + (overflow / max(cur, 1)) * window))


def check_and_consume(key: str, limit: int, window_s: int, *, cost: int = 1, now: float = None) -> Decision:
    now = time.time() if now is None else now
    bucket = int(now // window_s)
    frac = (now % window_s) / window_s
    is_pg = engine.dialect.name == "postgresql"
    session = SessionLocal()
    if not is_pg:
        _local_lock.acquire()
    try:
        if is_pg:
            session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:k AS text), 0))"), {"k": key})
        rows = {
            r.window_start: r
            for r in session.query(RateLimitBucket).filter(
                RateLimitBucket.key == key, RateLimitBucket.window_start.in_([bucket - 1, bucket])
            )
        }
        prev = rows[bucket - 1].count if bucket - 1 in rows else 0
        current_row = rows.get(bucket)
        cur = current_row.count if current_row else 0
        estimated = prev * (1 - frac) + cur

        if estimated + cost > limit + 1e-9:
            retry = _retry_after(prev, cur, frac, window_s, limit, cost, estimated)
            session.commit()  # ends the transaction and releases the advisory lock
            return Decision(False, limit, 0, retry)

        if current_row:
            current_row.count += cost
        else:
            session.add(RateLimitBucket(key=key, window_start=bucket, count=cost))
        session.query(RateLimitBucket).filter(
            RateLimitBucket.key == key, RateLimitBucket.window_start < bucket - 1
        ).delete(synchronize_session=False)
        session.commit()
        return Decision(True, limit, max(0, int(limit - (estimated + cost))), 0)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        if not is_pg:
            _local_lock.release()


def acquire_blocking(key: str, limit: int, window_s: int, max_wait: float, *, sleep=time.sleep) -> bool:
    """Wait (up to max_wait seconds) for capacity. Used for shared budgets like the global Gemini quota."""
    waited = 0.0
    while True:
        decision = check_and_consume(key, limit, window_s)
        if decision.allowed:
            return True
        pause = min(decision.retry_after, 5)
        if waited + pause > max_wait:
            return False
        sleep(pause)
        waited += pause


def client_ip(request: Request) -> str:
    import os

    if os.getenv("TRUST_PROXY", "1" if os.getenv("RENDER") else "0") == "1":
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def enforce(key: str, limit: int, window_s: int, message: str):
    decision = check_and_consume(key, limit, window_s)
    if not decision.allowed:
        minutes = max(1, math.ceil(decision.retry_after / 60))
        wait = f"{decision.retry_after} seconds" if decision.retry_after < 90 else f"about {minutes} minutes"
        raise HTTPException(
            status_code=429,
            detail=f"{message} Try again in {wait}.",
            headers={"Retry-After": str(decision.retry_after)},
        )
    return decision
