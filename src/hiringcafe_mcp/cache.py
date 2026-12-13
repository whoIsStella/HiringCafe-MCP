"""Bounded, process-local caching for read-only CLI calls."""

import json
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from copy import deepcopy
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Any

from .operations import metrics


class ReadCache:
    def __init__(
        self,
        max_bytes: int = 4 * 1024 * 1024,
        ttl: float = 60,
        error_ttl: float = 15,
        clock: Callable = monotonic,
    ):
        self.max_bytes, self.ttl, self.error_ttl = max_bytes, ttl, error_ttl
        self.clock = clock
        self.entries: OrderedDict = OrderedDict()
        self.pending: dict[tuple, Future] = {}
        self.size = 0
        self.lock = Lock()
        self.workers = BoundedSemaphore(2)

    def run(
        self,
        key: tuple,
        load: Callable[[], Any],
        *,
        bypass: bool = False,
        wait: float | None = None,
    ) -> Any:
        with self.lock:
            now = self.clock()
            for old in list(self.entries):
                expires, _, size = self.entries[old]
                if expires <= now:
                    del self.entries[old]
                    self.size -= size
            if not bypass and key in self.entries:
                metrics.add("cache_hits")
                self.entries.move_to_end(key)
                return deepcopy(self.entries[key][1])
            # A fresh read can join another fresh read, never a normal read.
            pending_key = (*key, bypass)
            future = self.pending.get(pending_key)
            owner = future is None
            if future is None:
                if not self.workers.acquire(blocking=False):
                    metrics.add("busy")
                    return {"ok": False, "error": "Server busy; retry later", "retry_after": 5}
                metrics.add("bypasses" if bypass else "cache_misses")
                future = self.pending[pending_key] = Future()
                if bypass:
                    if key in self.entries:
                        self.size -= self.entries.pop(key)[2]
                    # Existing waiters still get their result. Later callers must
                    # not join that older load or let it refill the cache.
                    self.pending.pop((*key, False), None)
        if not owner:
            metrics.add("coalesced")
            try:
                return deepcopy(future.result(timeout=wait))
            except TimeoutError:
                if future.done():
                    return deepcopy(future.result())
                return {"ok": False, "error": "HiringCafe command timed out"}
        try:
            value = load()
            size = len(json.dumps(value).encode()) + len(repr(key).encode())
            with self.lock:
                if (
                    not bypass
                    and self.pending.get(pending_key) is future
                    and size <= self.max_bytes
                    and not (isinstance(value, dict) and "retry_after" in value)
                ):
                    ttl = (
                        self.error_ttl
                        if isinstance(value, dict) and value.get("ok") is False
                        else self.ttl
                    )
                    while self.entries and (
                        self.size + size > self.max_bytes or len(self.entries) >= 128
                    ):
                        _, (_, _, removed_size) = self.entries.popitem(last=False)
                        self.size -= removed_size
                    self.entries[key] = (self.clock() + ttl, deepcopy(value), size)
                    self.size += size
            future.set_result(value)
            return deepcopy(value)
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self.lock:
                if self.pending.get(pending_key) is future:
                    del self.pending[pending_key]
                self.workers.release()
