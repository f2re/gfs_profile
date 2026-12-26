"""Approach product through the full router and native Telegram transport."""
from contextlib import ExitStack
import asyncio
import os
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram import ReplyKeyboardMarkup
from telegram.ext import ApplicationHandlerStop

from approach_product import ApproachResult
from approach_settings import operator_settings
from geocode import GeoPoint, parse_coordinates
from gfs_core import GfsProfileError, GfsRun, canonical_leads
from messenger.approach import OPEN, SETTINGS_LABEL
from messenger.callback_codec import decode_callback, encode_callback
from messenger.contracts import Location, NormalizedEvent, PlatformMessage
from messenger.router import RouterDependencies
from messenger.schedule_router import ScheduleMessengerRouter
from messenger.user_recipes import UserRecipeStore
import telegram_approach


class ApproachMessengerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db = Path(self.tmp.name) / "prefs.db"
        self.stack.enter_context(patch.dict(os.environ, {"MESSENGER_PREFERENCES_DB": str(db), "APPROACH_MINI_MODE":"off"}))
        self.run = GfsRun("20261118", "00")
        self.router = ScheduleMessengerRouter(
            RouterDependencies(geocode=self.geocode, latest_run_for_lead=lambda lead: self.run),
            recipes=UserRecipeStore(db), progress_interval_seconds=0.25)
        self.build = self.stack.enter_context(patch("approach_product.build_approach",
                                            return_value=ApproachResult("готово", b"map", b"sections", b"csv", b"zip")))
        self.addAsyncCleanup(self.router.approaches.shutdown)

    @staticmethod
    def geocode(query, limit):
        if query == "Киров":
            return [GeoPoint(58, 49, "Киров"), GeoPoint(54, 34, "Киров, Калужская обл.")]
        return [parse_coordinates(query) or GeoPoint(55.75, 37.62, query)]

    def gateway(self, platform):
        gateway = AsyncMock()
        gateway.platform = platform
        gateway.send_text.return_value = PlatformMessage(platform, "7", "90")
        gateway.edit_text.return_value = PlatformMessage(platform, "7", "90")
        return gateway

    async def send(self, gateway, text=None, payload=None, location=None):
        command = text[1:].split()[0] if text and text.startswith("/") else None
        kind = "CALLBACK" if payload else "LOCATION" if location else "COMMAND" if command else "TEXT"
        event = NormalizedEvent(gateway.platform, "1", kind, "42", "7", message_id="90", command=command,
                                text=text, callback_payload=payload, callback_id="cb", location=location)
        before = gateway.answer_callback.await_count
        await self.router.handle(event, gateway)
        if payload:
            self.assertEqual(gateway.answer_callback.await_count, before + 1)

    def payload(self, gateway, action, number):
        call = gateway.send_text.call_args if action == "place" else gateway.edit_text.call_args
        for row in call.kwargs["keyboard"].rows:
            for button in row:
                if not button.payload:
                    continue
                self.assertLessEqual(len(button.payload.encode()), 64)
                cb = decode_callback(button.payload)
                if cb.scope == "approach" and cb.action == action and (cb.value or "").endswith(f".{number}"):
                    return button.payload
        self.fail(f"No {action} button for {number}")

    async def test_open_geo_pagination_and_delivery(self):
        for platform in ("max", "vk", "telegram"):
            with self.subTest(platform=platform):
                gateway = self.gateway(platform)
                await self.send(gateway, "/start")
                rows = gateway.send_text.call_args.kwargs["keyboard"].rows
                self.assertIn(OPEN, [b.payload for row in rows for b in row])
                await self.send(gateway, payload=OPEN)
                await self.send(gateway, location=Location(55.75, 37.62))
                self.payload(gateway, "lead", 24)
                for page in range(1, (len(canonical_leads()) - 1) // 12 + 2):
                    await self.send(gateway, payload=self.payload(gateway, "leadpage", page))
                payload = self.payload(gateway, "lead", 384)
                await self.send(gateway, payload=payload)
                await self.router.approaches.wait_idle()
                self.assertEqual(self.build.call_args.args[:3], (55.75, 37.62, 384))
                self.assertEqual(self.build.call_args.args[-2:], (platform, "42"))
                self.assertEqual(self.build.call_args.kwargs["run"], self.run)
                self.assertEqual(gateway.send_image.await_count, 2)
                self.assertEqual([a.kwargs["filename"] for a in gateway.send_file.await_args_list],
                                 ["approach.csv", "approach.zip"])
                self.assertFalse(gateway.send_file.call_args.args[1].exists())

    async def test_quick_image_pack_and_stale_point(self):
        self.build.return_value = ApproachResult("240", b"static", b"cuts", b"axis", b"zip", b"timed",
                                                 b"matrix", b"compare", b"overview", b"csv")
        for platform in ("telegram", "max"):
            gateway = self.gateway(platform)
            await self.send(gateway, "/approach Москва")
            stale = self.payload(gateway, "pack", 24)
            await self.send(gateway, "/approach 55.75 37.62")
            current = self.payload(gateway, "pack", 24)
            await self.send(gateway, payload=stale)
            self.assertEqual(gateway.send_image.await_count, 0)
            await self.send(gateway, payload=current)
            await self.router.approaches.wait_idle()
            self.assertTrue(self.build.call_args.kwargs["force_timed"])
            self.assertEqual([c.args[1].name for c in gateway.send_image.await_args_list],
                             ["matrix.png", "overview.png", "comparison.png", "time_section.png"])
            self.assertEqual(gateway.send_file.await_count, 2)

    async def test_download_error_retry_same_point_and_new_run(self):
        for platform in ("telegram", "max", "vk"):
            with self.subTest(platform=platform):
                gateway = self.gateway(platform)
                self.router.deps.latest_run_for_lead = lambda _: self.run
                await self.send(gateway, "/approach 60.0 30.375")
                action = "lead" if platform == "vk" else "pack"
                original = self.payload(gateway, action, 24)
                self.build.side_effect = GfsProfileError(
                    "Не удалось загрузить поля GFS: 500 Server Error for url: https://nomads.example/?file=f024")
                with self.assertLogs("messenger.approach", level="ERROR"):
                    await self.send(gateway, payload=original)
                    await self.router.approaches.wait_idle()
                failure = gateway.edit_text.call_args
                self.assertIn("+24 ч", failure.args[2])
                self.assertIn("30.375", failure.args[2])
                self.assertIn("GFS", failure.args[2])
                self.assertNotRegex(failure.args[2], r"nomads|https|file=|Server Error")
                self.assertIn([SETTINGS_LABEL], [[b.text for b in row] for row in failure.kwargs["keyboard"].rows])
                gateway.send_image.assert_not_awaited()
                retry = self.payload(gateway, action, 24)
                self.assertNotEqual(original, retry)
                self.build.side_effect = None
                fresh = GfsRun("20261226", "06")
                self.router.deps.latest_run_for_lead = lambda _: fresh
                await self.send(gateway, payload=retry)
                await self.router.approaches.wait_idle()
                self.assertEqual(self.build.call_args.args[:3], (60, 30.375, 24))
                self.assertEqual(self.build.call_args.kwargs["run"], fresh)
                self.assertEqual(self.build.call_args.kwargs.get("force_timed", False), action == "pack")
                self.assertEqual(gateway.send_image.await_count, 2)
                self.assertIsNone(self.router.sessions.get(platform, "42", "7"))

    async def test_direct_error_change_lead_keep_pinned_run(self):
        gateway = self.gateway("telegram")
        reason = "Недостаточно высотных или приземных полей GFS"
        self.build.side_effect = GfsProfileError(reason)
        with self.assertLogs("messenger.approach", level="ERROR"):
            await self.send(gateway, "/approach Москва run=20261226/00 +24")
            await self.router.approaches.wait_idle()
        self.assertIn(reason, gateway.edit_text.call_args.args[2])
        await self.send(gateway, payload=self.payload(gateway, "leadpage", 0))
        self.build.side_effect = None
        await self.send(gateway, payload=self.payload(gateway, "lead", 48))
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args[:4], (55.75, 37.62, 48, "Москва"))
        self.assertEqual(self.build.call_args.kwargs["run"], GfsRun("20261226", "00"))

    async def test_failed_idx_can_retry_before_work_starts(self):
        gateway = self.gateway("max")
        await self.send(gateway, "/approach Москва")
        with patch.object(self.router.deps, "latest_run_for_lead", side_effect=OSError("https://nomads.example/")):
            await self.send(gateway, payload=self.payload(gateway, "lead", 48))
        self.build.assert_not_called()
        failure = gateway.send_text.call_args
        self.assertNotIn("https", failure.args[1])
        retry = failure.kwargs["keyboard"].rows[0][0]
        self.assertIn("+48 ч", retry.text)
        await self.send(gateway, payload=retry.payload)
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args[:3], (55.75, 37.62, 48))

    async def test_geocoder_failure_and_bad_lead_are_actionable(self):
        gateway = self.gateway("max")
        with patch.object(self.router.deps, "geocode", side_effect=OSError("https://example.org/?q=city")):
            await self.send(gateway, "/approach Москва")
        message = gateway.send_text.call_args.args[1]
        self.assertNotIn("https", message)
        self.assertIn("координаты", message)
        await self.send(gateway, "Москва +121")
        self.assertIn("+384", gateway.send_text.call_args.args[1])
        self.build.assert_not_called()

    async def test_uneditable_status_does_not_hide_result_or_duplicate_media(self):
        gateway = self.gateway("telegram")
        gateway.edit_text.side_effect = RuntimeError("message deleted")
        with self.assertLogs("messenger.approach", level="WARNING"):
            await self.send(gateway, "/approach Москва +24")
            await self.router.approaches.wait_idle()
        self.assertEqual(gateway.send_text.call_args.args[1], "готово")
        self.assertEqual(gateway.send_image.await_count, 2)
        self.assertEqual(gateway.send_file.await_count, 2)

    async def test_failed_job_cannot_overwrite_newer_point(self):
        gateway = self.gateway("telegram")
        self.router.gfs_semaphore = asyncio.Semaphore(1)
        self.build.side_effect = ValueError("https://nomads.example/")
        with self.assertLogs("messenger.approach", level="ERROR"):
            async with self.router.gfs_semaphore:
                await self.send(gateway, "/approach Москва +24")
                await self.send(gateway, "/approach 60.0 30.375")
                current = self.payload(gateway, "lead", 3)
            await self.router.approaches.wait_idle()
        failure = gateway.edit_text.call_args
        self.assertNotIn("https", failure.args[2])
        self.assertFalse(any("Повторить" in b.text for row in failure.kwargs["keyboard"].rows for b in row))
        self.build.side_effect = None
        await self.send(gateway, payload=current)
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args[:3], (60, 30.375, 3))

    async def test_comparison_sends_three_images_matrix_and_bundle(self):
        self.build.return_value = ApproachResult("240", b"static", b"cuts", b"axis", b"zip", b"timed",
                                                 b"matrix", b"compare", b"overview", b"csv")
        for platform in ("telegram", "max", "vk"):
            gateway = self.gateway(platform)
            await self.send(gateway, "/approach Москва +24")
            await self.router.approaches.wait_idle()
            self.assertEqual([c.args[1].name for c in gateway.send_image.await_args_list],
                             ["matrix.png", "overview.png", "comparison.png"])
            self.assertEqual([c.kwargs["filename"] for c in gateway.send_file.await_args_list],
                             ["matrix.csv", "approach.zip"])

    async def test_time_controls_and_extra_image_on_all_gateways(self):
        self.build.return_value = ApproachResult("готово", b"map", b"sections", b"csv", b"zip", b"timed")
        for platform in ("telegram", "max", "vk"):
            gateway = self.gateway(platform)
            await self.send(gateway, "/approach_settings")
            for key, value in (("panel", "motion"), ("speed", 300), ("timed", "off"), ("timed", "on"),
                               ("panel", "sector"), ("sector", 12)):
                calls = gateway.edit_text if gateway.edit_text.called else gateway.send_text
                keys = calls.call_args.kwargs["keyboard"]
                payload = encode_callback("approach", key, value)
                self.assertIn(payload, [b.payload for row in keys.rows for b in row])
                await self.send(gateway, payload=payload)
            prefs = operator_settings(platform, "42")
            self.assertEqual((prefs.speed, prefs.timed, prefs.sector), (300, True, 12))
            await self.send(gateway, "/approach Москва +24")
            await self.router.approaches.wait_idle()
            self.assertEqual(gateway.send_image.await_count, 3)
            self.assertEqual(gateway.send_image.await_args_list[0].args[1].name, "time_section.png")

    async def test_direct_ambiguous_point_coords_and_settings(self):
        gateway = self.gateway("max")
        await self.send(gateway, "/approach Киров +24")
        await self.send(gateway, payload=self.payload(gateway, "place", 1))
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args[:3], (54, 34, 24))
        await self.send(gateway, "/approach 55 37")
        self.assertIn("55.0000, 37.0000", gateway.edit_text.call_args.args[2])
        await self.send(gateway, "/approach_settings cross=5:8")
        await self.send(gateway, payload=encode_callback("approach", "radius", 200))
        await self.send(gateway, payload=encode_callback("approach", "height", 2000))
        self.assertEqual(operator_settings("max", "42").height, 2000)
        self.assertEqual(operator_settings("max", "42").cross, (5, 8))
        self.assertEqual(operator_settings("max", "42").radius, 200)
        self.assertEqual(operator_settings("vk", "42").radius, 300)
        await self.send(gateway, payload=self.payload(gateway, "leadpage", 0))
        lead = self.payload(gateway, "lead", 24)
        await self.send(gateway, "/cancel")
        await self.send(gateway, payload=lead)
        self.assertEqual(self.build.call_count, 1)

    async def test_previous_point_cannot_launch_current_point_or_change_its_page(self):
        for platform in ("telegram", "max", "vk"):
            with self.subTest(platform=platform):
                self.build.reset_mock()
                gateway = self.gateway(platform)
                await self.send(gateway, "/approach 55.75 37.62")
                old_lead = self.payload(gateway, "lead", 24)
                old_page = self.payload(gateway, "leadpage", 1)
                await self.send(gateway, "/approach 43.58 39.72")
                current = self.payload(gateway, "lead", 24)
                edits = gateway.edit_text.await_count
                for stale in (old_lead, old_page, encode_callback("approach", "lead", 24)):
                    await self.send(gateway, payload=stale)
                    self.assertIn("устарела", gateway.send_text.call_args.args[1])
                await self.router.approaches.wait_idle()
                self.assertEqual(gateway.edit_text.await_count, edits)
                self.build.assert_not_called()
                await self.send(gateway, payload=current)
                await self.router.approaches.wait_idle()
                self.assertEqual(self.build.call_args.args[:3], (43.58, 39.72, 24))

    async def test_previous_ambiguous_place_cannot_launch_new_request(self):
        gateway = self.gateway("max")
        await self.send(gateway, "/approach Киров +24")
        old = self.payload(gateway, "place", 1)
        await self.send(gateway, "/approach Киров +48")
        current = self.payload(gateway, "place", 1)
        await self.send(gateway, payload=old)
        await self.router.approaches.wait_idle()
        self.build.assert_not_called()
        await self.send(gateway, payload=current)
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args[:3], (54, 34, 48))

    async def test_point_changed_during_run_check(self):
        gateway = self.gateway("vk")
        started, resumed = threading.Event(), threading.Event()

        def selector(lead):
            if lead == 48:
                started.set()
                resumed.wait(timeout=5)
            return self.run

        self.router.deps.latest_run_for_lead = selector
        await self.send(gateway, "/approach 55.75 37.62")
        pending = asyncio.create_task(self.send(gateway, payload=self.payload(gateway, "lead", 48)))
        self.assertTrue(await asyncio.to_thread(started.wait, 3))
        await self.send(gateway, "/approach 43.58 39.72")
        resumed.set()
        await pending
        await self.router.approaches.wait_idle()
        self.build.assert_not_called()
        self.assertEqual(self.router.sessions.get("vk", "42", "7").point.lat, 43.58)

    async def test_cancel_while_waiting_for_gfs_slot(self):
        gateway = self.gateway("vk")
        self.router.gfs_semaphore = asyncio.Semaphore(1)
        async with self.router.gfs_semaphore:
            await self.send(gateway, "/approach Москва +24")
            await self.send(gateway, "/status")
            await self.send(gateway, "/cancel")
            await asyncio.wait_for(self.router.approaches.wait_idle(), 2)
        self.build.assert_not_called()
        gateway.send_image.assert_not_awaited()
        self.assertIn("отменён", gateway.edit_text.call_args.args[2])

    async def test_active_worker_stops_at_progress_boundary(self):
        gateway = self.gateway("max")
        started = threading.Event()
        resumed = threading.Event()

        def build(*args, progress, **kwargs):
            started.set()
            resumed.wait(timeout=5)
            progress({"message": "Считаю"})
            raise AssertionError("Cancelled job should have exited")

        self.build.side_effect = build
        await self.send(gateway, "/approach Москва +24")
        self.assertTrue(await asyncio.to_thread(started.wait, 3))
        await self.send(gateway, payload=encode_callback("approach", "cancel"))
        resumed.set()
        await self.router.approaches.wait_idle()
        gateway.send_image.assert_not_awaited()
        self.assertIn("отменён", gateway.edit_text.call_args.args[2])

    async def test_late_geocoder_cannot_reopen_cancelled_selection(self):
        started, resumed = threading.Event(), threading.Event()
        gateway = self.gateway("vk")

        def delayed(query, limit):
            started.set()
            resumed.wait(timeout=5)
            return self.geocode(query, limit)

        self.router.deps.geocode = delayed
        task = asyncio.create_task(self.send(gateway, "/approach Москва +24"))
        self.assertTrue(await asyncio.to_thread(started.wait, 3))
        await self.send(gateway, "/cancel")
        resumed.set()
        await task
        await self.router.approaches.wait_idle()
        self.build.assert_not_called()
        self.assertIsNone(self.router.sessions.get("vk", "42", "7"))

    async def test_native_telegram_point_keyboard_and_media(self):
        bot = AsyncMock()
        bot.send_message.return_value = SimpleNamespace(message_id=30)
        context = SimpleNamespace(user_data={}, bot=bot)
        self.stack.enter_context(patch.object(telegram_approach, "_ROUTER", self.router))

        async def dispatch(text=None, payload=None):
            update = SimpleNamespace(update_id=1, effective_chat=SimpleNamespace(id=7),
                                     effective_user=SimpleNamespace(id=42),
                                     effective_message=SimpleNamespace(text=text, message_id=1),
                                     callback_query=SimpleNamespace(data=payload, id="cb") if payload else None)
            with self.assertRaises(ApplicationHandlerStop):
                await telegram_approach.approach_update(update, context)

        await dispatch(payload="home:approach")
        keyboard = bot.send_message.call_args.kwargs["reply_markup"]
        self.assertIsInstance(keyboard, ReplyKeyboardMarkup)
        self.assertTrue(keyboard.keyboard[0][0].request_location)
        self.assertIn(SETTINGS_LABEL, [b.text for row in keyboard.keyboard for b in row])
        await dispatch(SETTINGS_LABEL)
        self.assertIn("300 км", bot.send_message.call_args.kwargs["text"])
        await dispatch("Москва +24")
        await self.router.approaches.wait_idle()
        self.assertEqual(self.build.call_args.args, (55.75, 37.62, 24, "Москва", "telegram", "42"))
        self.assertEqual(bot.send_photo.await_count, 2)
        self.assertEqual([a.kwargs["filename"] for a in bot.send_document.await_args_list],
                         ["approach.csv", "approach.zip"])
