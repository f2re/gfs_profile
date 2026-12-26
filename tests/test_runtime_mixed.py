"""Regression for mixed Telegram and Mini App use of the same geocoder."""
import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor

from messenger.runtime_resources import RuntimeResources


class MixedRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_blocking_geocoders_cannot_starve_a_queued_async_geocoder(self):
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        resources = RuntimeResources.from_limits(geocode=1)
        gate = resources.geocode_semaphore
        geocode = resources.wrap_blocking_geocode(str)
        started = [asyncio.Event(), asyncio.Event()]

        def blocking(i):
            loop.call_soon_threadsafe(started[i].set)
            return geocode(i)

        async def native():
            async with gate:
                return await asyncio.to_thread(str, "Telegram")

        async with gate:
            queued = asyncio.create_task(native())
            await asyncio.sleep(0)  # The async request queues before the blocking calls.
            workers = [asyncio.create_task(asyncio.to_thread(blocking, i)) for i in range(2)]
            await asyncio.wait_for(asyncio.gather(*(s.wait() for s in started)), 2)
            self.assertFalse(any(task.done() for task in workers))

        # Both threads need the permit. Giving it to native() first would
        # strand it in to_thread() behind those same two threads.
        try:
            self.assertEqual(await asyncio.wait_for(asyncio.shield(queued), 2), "Telegram")
        finally:
            queued.cancel()  # Release the permit even if the regression returns.
            await asyncio.gather(queued, return_exceptions=True)
        self.assertEqual(await asyncio.wait_for(asyncio.gather(*workers), 2), ["0", "1"])

    async def test_cancelled_geocode_keeps_its_slot_until_worker_finishes(self):
        import threading
        from messenger.runtime_resources import run_geocode
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        resources = RuntimeResources.from_limits(geocode=1)
        started, release = asyncio.Event(), threading.Event()

        def lookup(query):
            if query == "first":
                loop.call_soon_threadsafe(started.set)
                release.wait(3)
            return query

        search = resources.wrap_blocking_geocode(lookup)
        first = asyncio.create_task(run_geocode(search, "first"))
        try:
            await asyncio.wait_for(started.wait(), 2)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            second = asyncio.create_task(run_geocode(search, "second"))
            await asyncio.sleep(0)
            # A second request must leave the remaining executor thread free.
            await asyncio.wait_for(asyncio.to_thread(str, "progress"), 1)
            self.assertFalse(second.done())
        finally:
            release.set()
        self.assertEqual(await asyncio.wait_for(second, 2), "second")
