"""Supervisable single-process worker for deferred stationery quotations.

It is deliberately independent from the API server and every other worker.
It only claims stationery jobs through the lease-aware ``run_worker_once``
service.  Logs never include quotation, buyer, phone, or document content.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal

from sqlalchemy import text

from .database import SessionLocal, engine
from .services.stationery_quotation_processing import run_worker_once


logger = logging.getLogger("stationery.worker")
LOCK_KEY = 8_058_005


def _poll_seconds() -> float:
    value = float(os.getenv("STATIONERY_WORKER_POLL_SECONDS", "5"))
    if value <= 0:
        raise ValueError("STATIONERY_WORKER_POLL_SECONDS must be positive")
    return value


def _single_process_only() -> None:
    if os.getenv("STATIONERY_WORKER_CONCURRENCY", "1") != "1":
        raise ValueError("STATIONERY_WORKER_CONCURRENCY must be 1")


async def _run(*, once: bool) -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop() -> None:
        logger.info("stationery worker stopping")
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except NotImplementedError:  # pragma: no cover - non-POSIX fallback
            signal.signal(sig, lambda *_: request_stop())

    worker_id = os.getenv("STATIONERY_WORKER_ID", "stationery-worker")
    interval = _poll_seconds()
    lock_connection = engine.connect()
    try:
        if engine.dialect.name == "postgresql":
            locked = bool(lock_connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}))
            if not locked:
                logger.error("another stationery worker already holds the lease coordinator lock")
                return 2
        logger.info("stationery worker started")
        while not stop.is_set():
            try:
                processed = await run_worker_once(SessionLocal, worker_id=worker_id)
            except Exception:
                # Do not attach arbitrary exception text or a traceback here:
                # a downstream provider could include buyer or quotation content.
                logger.error("stationery worker iteration failed")
                processed = False
            if once:
                return 0
            if not processed:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
        return 0
    finally:
        if engine.dialect.name == "postgresql":
            try:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
            except Exception:
                logger.error("stationery worker advisory lock release failed")
        lock_connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the isolated stationery quotation worker")
    parser.add_argument("--once", action="store_true", help="Claim and process at most one job, then exit")
    args = parser.parse_args()
    try:
        _single_process_only()
        return asyncio.run(_run(once=args.once))
    except ValueError as exc:
        logger.error("invalid stationery worker configuration: %s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
