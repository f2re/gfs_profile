from __future__ import annotations

from feature_flags import require_weathernext3, weathernext3_enabled

"""Process-wide runtime limits shared by Telegram, MAX, VK and web/API."""

import asyncio
import os
import threading
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from functools import wraps
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class AsyncThreadGate:
    """One limit for blocking calls and tasks, including tasks on separate event loops.

    A task waiting for a slot must not occupy an executor thread. Those same
    threads are needed to start the work that releases the slots.
    """

    def __init__(self, semaphore: threading.BoundedSemaphore) -> None:
        self._semaphore = semaphore
        self._lock = threading.Lock()
        self._waiters: deque[Future[None]] = deque()
        self._blocking_waiters: deque[Future[None]] = deque()

    def _request(self, queue: deque[Future[None]]) -> Future[None] | None:
        with self._lock:
            if self._semaphore.acquire(blocking=False):
                return None
            waiter: Future[None] = Future()
            queue.append(waiter)
            return waiter

    async def __aenter__(self) -> "AsyncThreadGate":
        waiter = self._request(self._waiters)
        if waiter is None:
            return self
        try:
            await asyncio.wrap_future(waiter)
        except asyncio.CancelledError:
            # A release can have handed us a slot before the loop schedules us.
            if not waiter.cancel():
                self._release()
            else:
                with self._lock:
                    if waiter in self._waiters:
                        self._waiters.remove(waiter)
            raise
        return self

    def _release(self) -> None:
        with self._lock:
            # A blocking waiter already holds a thread needed by async jobs.
            while self._blocking_waiters or self._waiters:
                waiter = (self._blocking_waiters or self._waiters).popleft()
                if waiter.set_running_or_notify_cancel():
                    break
            else:
                self._semaphore.release()
                return
        waiter.set_result(None)

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._release()

    def __enter__(self) -> "AsyncThreadGate":
        waiter = self._request(self._blocking_waiters)
        if waiter is not None:
            waiter.result()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._release()


async def run_geocode(search: Callable[..., T], *args: Any) -> T:
    """Reserve a geocoding slot before submitting work to the shared executor."""
    gate = getattr(search, "__gfs_geocode_gate__", None)
    if not isinstance(gate, AsyncThreadGate):
        return await asyncio.to_thread(search, *args)
    original = getattr(search, "__gfs_runtime_original__")
    await gate.__aenter__()
    try:
        worker = asyncio.create_task(asyncio.to_thread(original, *args))
    except BaseException:
        gate._release()
        raise

    def finished(task: asyncio.Task[T]) -> None:
        gate._release()
        if not task.cancelled():
            task.exception()  # A timed-out caller may already have left.

    worker.add_done_callback(finished)
    return await asyncio.shield(worker)


@dataclass(slots=True)
class RuntimeResources:
    gfs_limit: int
    geocode_limit: int
    meteogram_limit: int
    weathernext3_limit: int
    gfs_semaphore: AsyncThreadGate
    geocode_semaphore: AsyncThreadGate
    meteogram_semaphore: AsyncThreadGate
    weathernext3_semaphore: AsyncThreadGate

    @classmethod
    def from_limits(
        cls,
        *,
        gfs: int = 2,
        geocode: int = 2,
        meteogram: int = 2,
        weathernext3: int = 2,
    ) -> "RuntimeResources":
        gfs_limit = max(1, int(gfs))
        geocode_limit = max(1, int(geocode))
        meteogram_limit = max(1, int(meteogram))
        weathernext3_limit = max(1, int(weathernext3))
        gfs_gate = threading.BoundedSemaphore(gfs_limit)
        geocode_gate = threading.BoundedSemaphore(geocode_limit)
        meteogram_gate = threading.BoundedSemaphore(meteogram_limit)
        weathernext3_gate = threading.BoundedSemaphore(weathernext3_limit)
        return cls(
            gfs_limit=gfs_limit,
            geocode_limit=geocode_limit,
            meteogram_limit=meteogram_limit,
            weathernext3_limit=weathernext3_limit,
            gfs_semaphore=AsyncThreadGate(gfs_gate),
            geocode_semaphore=AsyncThreadGate(geocode_gate),
            meteogram_semaphore=AsyncThreadGate(meteogram_gate),
            weathernext3_semaphore=AsyncThreadGate(weathernext3_gate),
        )

    @classmethod
    def from_env(cls) -> "RuntimeResources":
        return cls.from_limits(
            gfs=int(os.getenv("MAX_CONCURRENT_GFS", "2")),
            geocode=int(os.getenv("MAX_CONCURRENT_GEOCODE", "2")),
            meteogram=int(os.getenv("MAX_CONCURRENT_METEOGRAM", "2")),
            weathernext3=(int(os.getenv("MAX_CONCURRENT_WEATHERNEXT3", os.getenv("WEATHERNEXT3_MAX_CONCURRENT", "2")))
                          if weathernext3_enabled() else 1),
        )

    def snapshot(self) -> dict[str, int]:
        return {
            "gfs": self.gfs_limit,
            "geocode": self.geocode_limit,
            "meteogram": self.meteogram_limit,
            **({"weathernext3": self.weathernext3_limit} if weathernext3_enabled() else {}),
        }

    def _wrap_blocking(self, func: Callable[..., T], gate: AsyncThreadGate, kind: str) -> Callable[..., T]:
        marker = (kind, id(gate))
        if getattr(func, "__gfs_runtime_gate__", None) == marker:
            return func
        original = getattr(func, "__gfs_runtime_original__", func)

        @wraps(original)
        def limited(*args: Any, **kwargs: Any) -> T:
            with gate:
                return original(*args, **kwargs)

        setattr(limited, "__gfs_runtime_gate__", marker)
        setattr(limited, "__gfs_runtime_original__", original)
        if kind == "geocode":
            setattr(limited, "__gfs_geocode_gate__", gate)
        return limited

    def wrap_blocking_gfs(self, func: Callable[..., T]) -> Callable[..., T]:
        return self._wrap_blocking(func, self.gfs_semaphore, "gfs")

    def wrap_blocking_geocode(self, func: Callable[..., T]) -> Callable[..., T]:
        return self._wrap_blocking(func, self.geocode_semaphore, "geocode")

    def wrap_blocking_meteogram(self, func: Callable[..., T]) -> Callable[..., T]:
        return self._wrap_blocking(func, self.meteogram_semaphore, "meteogram")

    def wrap_blocking_weathernext3(self, func: Callable[..., T]) -> Callable[..., T]:
        require_weathernext3()
        return self._wrap_blocking(func, self.weathernext3_semaphore, "weathernext3")

    def configure_router(self, router: Any) -> Any:
        """Attach all process-wide gates to a common messenger router."""
        router.gfs_semaphore = self.gfs_semaphore
        router.meteogram_semaphore = self.meteogram_semaphore
        if hasattr(router, "wn3_semaphore"):
            router.wn3_semaphore = self.weathernext3_semaphore
        if hasattr(router, "deps") and getattr(router.deps, "geocode", None):
            router.deps.geocode = self.wrap_blocking_geocode(router.deps.geocode)
        router.runtime_resources = self
        return router


_SHARED_RESOURCES: RuntimeResources | None = None
_SHARED_LOCK = threading.Lock()


def get_runtime_resources() -> RuntimeResources:
    global _SHARED_RESOURCES
    if _SHARED_RESOURCES is None:
        with _SHARED_LOCK:
            if _SHARED_RESOURCES is None:
                _SHARED_RESOURCES = RuntimeResources.from_env()
    return _SHARED_RESOURCES


def set_runtime_resources_for_tests(resources: RuntimeResources | None) -> None:
    global _SHARED_RESOURCES
    with _SHARED_LOCK:
        _SHARED_RESOURCES = resources
