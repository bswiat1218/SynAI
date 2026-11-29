"""Await bounded synchronous worker calls without abandoning their ownership."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import TypeVar

from synai.intelligence.worker_protocol import WorkerError


_logger = logging.getLogger(__name__)
_T = TypeVar("_T")


async def run_worker_call(
    function: Callable[[], _T], cancellation: threading.Event | None,
) -> _T:
    worker = asyncio.create_task(asyncio.to_thread(function))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        if cancellation is not None:
            cancellation.set()
        while not worker.done():
            try:
                await asyncio.wait({worker})
            except asyncio.CancelledError:
                continue
        try:
            worker.result()
        except WorkerError as exc:
            if exc.code in {"worker_cleanup_unresolved", "worker_shutdown_unresolved"}:
                raise
            _logger.warning("Snapshot worker failed while cancellation was draining", exc_info=True)
        except Exception:
            _logger.warning("Snapshot worker failed while cancellation was draining", exc_info=True)
        raise
