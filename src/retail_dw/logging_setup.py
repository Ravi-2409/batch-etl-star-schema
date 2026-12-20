"""Structured-enough logging: timestamp, level, module, message. One place to configure."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

FORMAT = "%(asctime)s %(levelname)-7s %(name)-22s %(message)s"


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=FORMAT,
                        force=True)


@contextmanager
def timed_step(log: logging.Logger, name: str) -> Iterator[None]:
    """Log the duration of a pipeline step; durations are the first thing you check when
    'the job is 3x slower today'."""
    start = time.perf_counter()
    log.info("step %s: start", name)
    try:
        yield
    finally:
        log.info("step %s: done in %.3fs", name, time.perf_counter() - start)
