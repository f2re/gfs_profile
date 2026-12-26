from __future__ import annotations

import asyncio
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from messenger.router import MessengerRouter, RouterDependencies
from messenger.runtime_resources import RuntimeResources


class RuntimeResourcesTests(unittest.IsolatedAsyncioTestCase):
    async def test_async_gfs_gate_is_shared_between_routers(self) -> None:
        resources = RuntimeResources.from_limits(gfs=1, geocode=2, meteogram=2, weathernext3=2)
        deps1 = RouterDependencies(geocode=lambda query, limit: [])
        deps2 = RouterDependencies(geocode=lambda query, limit: [])
        router1 = resources.configure_router(MessengerRouter(deps1))
        router2 = resources.configure_router(MessengerRouter(deps2))
        self.assertIs(router1.gfs_semaphore, router2.gfs_semaphore)
        self.assertIs(router1.runtime_resources, resources)
        self.assertEqual(resources.snapshot(), {"gfs": 1, "geocode": 2, "meteogram": 2})

        lock = threading.Lock()
        active = 0
        maximum = 0

        async def work(router) -> None:
            nonlocal active, maximum
            async with router.gfs_semaphore:
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                await asyncio.sleep(0.04)
                with lock:
                    active -= 1

        await asyncio.gather(work(router1), work(router2))
        self.assertEqual(maximum, 1)

    async def test_blocking_geocoder_uses_same_process_gate_for_all_routers(self) -> None:
        resources = RuntimeResources.from_limits(gfs=2, geocode=1, meteogram=2)
        lock = threading.Lock()
        active = 0
        maximum = 0

        def geocode(query, limit):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.04)
            with lock:
                active -= 1
            return []

        router1 = resources.configure_router(MessengerRouter(RouterDependencies(geocode=geocode)))
        router2 = resources.configure_router(MessengerRouter(RouterDependencies(geocode=geocode)))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda fn: fn("Москва", 5), [router1.deps.geocode, router2.deps.geocode]))
        self.assertEqual(maximum, 1)

    async def test_waiters_leave_executor_free_for_active_calculations(self):
        gate = RuntimeResources.from_limits(gfs=2).gfs_semaphore
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=4))
        entered = asyncio.Event()
        proceed = asyncio.Event()
        active = peak = 0

        async def worker(i):
            nonlocal active, peak
            async with gate:
                active += 1
                peak = max(active, peak)
                if active == 2:
                    entered.set()
                try:
                    await proceed.wait()
                    return await asyncio.to_thread(int, i)
                finally:
                    active -= 1

        jobs = [asyncio.create_task(worker(i)) for i in range(16)]
        try:
            await asyncio.wait_for(entered.wait(), 2)
            # A status probe also needs to run while 14 other requests wait.
            self.assertEqual(await asyncio.wait_for(asyncio.to_thread(int, 17), 2), 17)
        finally:
            proceed.set()
        self.assertEqual(await asyncio.wait_for(asyncio.gather(*jobs), 5), list(range(16)))
        self.assertEqual(peak, 2)

    async def test_cancel_on_either_side_of_the_handoff_does_not_leak_permits(self):
        gate = RuntimeResources.from_limits(gfs=1).gfs_semaphore

        async def queued():
            async with gate:
                self.fail("cancelled job started")

        async with gate:
            first, second = (asyncio.create_task(queued()) for _ in range(2))
            await asyncio.sleep(0)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
        # The permit has been transferred but the task has not resumed.
        second.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await second

        async def probe():
            async with gate:
                return True
        self.assertTrue(await asyncio.wait_for(probe(), 1))

    async def test_blocking_worker_releases_to_an_async_waiter(self):
        resources = RuntimeResources.from_limits(gfs=1)
        event = threading.Event()
        started = threading.Event()

        def blocking():
            started.set()
            event.wait(3)
        task = asyncio.create_task(asyncio.to_thread(resources.wrap_blocking_gfs(blocking)))
        self.assertTrue(await asyncio.to_thread(started.wait, 1))

        async def probe():
            async with resources.gfs_semaphore:
                return True
        waiter = asyncio.create_task(probe())
        await asyncio.sleep(0)
        self.assertFalse(waiter.done())
        event.set()
        await task
        self.assertTrue(await asyncio.wait_for(waiter, 1))

    async def test_meteogram_gate_has_its_own_limit(self) -> None:
        resources = RuntimeResources.from_limits(gfs=3, geocode=2, meteogram=1)
        active = 0
        maximum = 0

        async def work() -> None:
            nonlocal active, maximum
            async with resources.meteogram_semaphore:
                active += 1
                maximum = max(maximum, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(work(), work())
        self.assertEqual(maximum, 1)

    async def test_weathernext3_gate_has_its_own_limit(self) -> None:
        resources = RuntimeResources.from_limits(gfs=3, geocode=2, meteogram=2, weathernext3=1)
        active = 0
        maximum = 0

        async def work() -> None:
            nonlocal active, maximum
            async with resources.weathernext3_semaphore:
                active += 1
                maximum = max(maximum, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(work(), work())
        self.assertEqual(maximum, 1)


if __name__ == "__main__":
    unittest.main()
