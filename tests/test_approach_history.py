"""Persistent point selection across independent chat routers and processes."""
from __future__ import annotations
from contextlib import ExitStack

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from telegram.ext import ApplicationHandlerStop

import telegram_approach
from geocode import GeoPoint, parse_coordinates
from gfs_core import GfsProfileError, GfsRun
from messenger.callback_codec import encode_callback
from messenger.contracts import Location, NormalizedEvent, PlatformMessage
from messenger.location_history import point_by_id, recent_points, remember_point
from messenger.router import RouterDependencies
from messenger.schedule_router import ScheduleMessengerRouter
from messenger.user_recipes import UserRecipeStore
import telegram_user_state as telegram
from telegram_icing import telegram_markup

PLATFORMS = ("telegram", "max", "vk")


class ApproachHistory(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db = Path(directory.name) / "messengers.db"
        self.telegram_db = Path(directory.name) / "telegram.db"
        self.stack.enter_context(patch.object(telegram, "DEFAULT_DB_PATH", self.telegram_db))
        self.stack.enter_context(patch.dict(os.environ, {
            "MESSENGER_PREFERENCES_DB": str(self.db), "TELEGRAM_PREFERENCES_DB": str(self.telegram_db),
            "APPROACH_MINI_MODE": "off",
        }))
        self.geocode = Mock(side_effect=self.geocoder)
        self.restart()

    @staticmethod
    def geocoder(query, limit):
        if query == "Киров":
            return [GeoPoint(58, 49, "Киров"), GeoPoint(54, 34, "Киров")]
        return [parse_coordinates(query) or GeoPoint(55.75, 37.62, query)]

    def restart(self):
        self.router = ScheduleMessengerRouter(
            RouterDependencies(geocode=self.geocode, latest_run_for_lead=lambda _: GfsRun("20261226", "00")),
            recipes=UserRecipeStore(self.db))
        self.addAsyncCleanup(self.router.approaches.shutdown)

    async def send(self, platform, text=None, *, payload=None, location=None, user="42", chat="42"):
        command = text[1:].split()[0] if text and text.startswith("/") else None
        kind = "CALLBACK" if payload else "LOCATION" if location else "COMMAND" if command else "TEXT"
        event = NormalizedEvent(platform, "1", kind, user, chat, message_id="90", command=command,
                                text=text, callback_payload=payload, callback_id="cb", location=location)
        gateway = AsyncMock()
        gateway.platform = platform
        gateway.edit_text.return_value = gateway.send_text.return_value = PlatformMessage(platform, chat, "90")
        await self.router.handle(event, gateway)
        if payload:
            gateway.answer_callback.assert_awaited_once()
        return gateway

    @staticmethod
    def buttons(gateway):
        return [b for row in gateway.send_text.call_args.kwargs["keyboard"].rows for b in row]

    async def test_city_and_geo_survive_new_process(self):
        for n, platform in enumerate(PLATFORMS):
            await self.send(platform, "/profile Москва")
            await self.send(platform, "/approach")
            await self.send(platform, location=Location(60 + n, 30))
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c",
            "import json; from messenger.location_history import recent_points; "
            "print(json.dumps([[p['lat'] for p in recent_points(None,k,42)] for k in ('telegram','max','vk')]))",
            stdout=asyncio.subprocess.PIPE, cwd=Path(__file__).resolve().parents[1],
        )
        stdout, _ = await process.communicate()
        self.assertEqual(process.returncode, 0)
        self.assertEqual(json.loads(stdout), [[60, 55.75], [61, 55.75], [62, 55.75]])
        self.restart()
        self.geocode.reset_mock()
        for platform in PLATFORMS:
            prompt = await self.send(platform, "/approach")
            button = next(b for b in self.buttons(prompt) if b.text == "🕘 Москва")
            if platform == "telegram":
                keyboard = telegram_markup(prompt.send_text.call_args.kwargs["keyboard"])
                self.assertIn(button.text, [b.text for row in keyboard.keyboard for b in row])
                await self.send(platform, button.text)
            else:
                self.restart()  # A still visible, owner-bound callback works after a restart.
                await self.send(platform, payload=button.payload)
            state = self.router.sessions.get(platform, "42", "42")
            self.assertEqual((state.product, state.step, state.point.label), ("approach", "choose_lead", "Москва"))
            self.assertEqual([p["lat"] for p in recent_points(self.router, platform, "42")], [55.75, 60 + PLATFORMS.index(platform)])
        self.geocode.assert_not_called()

    async def test_nearby_locations_keep_exact_ids_across_a_restart(self):
        first = GeoPoint(59.87499, 30.31, "Площадка")
        second = GeoPoint(59.87501, 30.31, "Площадка")
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                self.assertTrue(remember_point(self.router, platform, 42, first))
                first_id = recent_points(self.router, platform, 42)[0]["id"]
                self.assertTrue(remember_point(self.router, platform, 42, second, activate=False))
                self.restart()
                active = (telegram.get_active_location(42) if platform == "telegram"
                          else self.router.locations.active(platform, "42"))
                self.assertEqual((str(active.location_id), active.lat), (first_id, first.lat))
                self.assertEqual(point_by_id(self.router, platform, 42, first_id), first)
                self.assertIsNone(point_by_id(self.router, platform, 43, first_id))
                keyboard = await self.send(platform, "/approach")
                choices = [b for b in self.buttons(keyboard) if b.text.startswith("🕘 ")]
                self.assertEqual(len({b.text for b in choices}), 2)
                original = next(b for b in choices if "59.87499" in b.text)
                if platform == "telegram":
                    await self.send(platform, original.text)
                else:
                    await self.send(platform, payload=original.payload)
                state = self.router.sessions.get(platform, "42", "42")
                self.assertEqual(state.point, first)
                self.assertEqual(len(recent_points(self.router, platform, 42)), 2)
        self.geocode.assert_not_called()

    async def test_native_telegram_back_and_reopen(self):
        remember_point(self.router, "telegram", "42", GeoPoint(55.75, 37.62, "Москва"))
        self.restart()
        self.stack.enter_context(patch.object(telegram_approach, "_ROUTER", self.router))
        start = self.stack.enter_context(patch("telegram_bot.start", new_callable=AsyncMock))
        bot = AsyncMock()
        bot.send_message.return_value = SimpleNamespace(message_id=30)
        context = SimpleNamespace(user_data={}, bot=bot)

        async def dispatch(text):
            update = SimpleNamespace(update_id=1, effective_chat=SimpleNamespace(id=42),
                                     effective_user=SimpleNamespace(id=42),
                                     effective_message=SimpleNamespace(text=text, message_id=1), callback_query=None)
            with self.assertRaises(ApplicationHandlerStop):
                await telegram_approach.approach_update(update, context)

        await dispatch("/approach")
        markup = bot.send_message.call_args.kwargs["reply_markup"]
        back = next(b for row in markup.keyboard for b in row if "Отмена выбора" in b.text)
        await dispatch(back.text)
        start.assert_awaited_once()
        self.assertIsNone(self.router.sessions.get("telegram", "42", "42"))
        self.assertNotIn("icing_location_keyboard", context.user_data)
        await dispatch("/approach")
        markup = bot.send_message.call_args.kwargs["reply_markup"]
        recent = next(b for row in markup.keyboard for b in row if b.text.startswith("🕘"))
        await dispatch(recent.text)
        self.assertEqual(self.router.sessions.get("telegram", "42", "42").point.label, "Москва")
        self.assertNotIn("icing_location_keyboard", context.user_data)
        self.geocode.assert_not_called()

    async def test_explicit_clear_survives_recipe_import_and_restart(self):
        for platform in ("max", "vk"):
            self.router.recipes.record_success(platform, 42, "profile", {"lead": 24}, GeoPoint(55, 37, "Москва"))
            await self.send(platform, "/start")
            self.assertEqual(recent_points(self.router, platform, 42)[0]["label"], "Москва")
            self.router.locations.clear(platform, 42)
            self.restart()
            await self.send(platform, "/start")
            self.assertEqual(recent_points(self.router, platform, 42), [])
            self.assertTrue(self.router.recipes.list(platform, 42))
            self.assertFalse(self.router.locations.recipes_migrated(platform, 43))

    async def test_only_confirmed_candidates_and_stale_replies(self):
        for platform in PLATFORMS:
            prompt = await self.send(platform, "/approach Киров")
            self.assertEqual(recent_points(self.router, platform, "42"), [])
            await self.send(platform, payload=self.buttons(prompt)[1].payload)
            self.assertEqual(recent_points(self.router, platform, "42")[0]["lat"], 54)
            remember_point(self.router, platform, "42", GeoPoint(58, 49, "Киров"))
            prompt = await self.send(platform, "/approach")
            choices = [b for b in self.buttons(prompt) if b.text.startswith("🕘")]
            self.assertEqual(len({b.text for b in choices}), 2)
            if platform == "telegram":
                await self.send(platform, choices[1].text)
                self.assertEqual(recent_points(self.router, platform, "42")[0]["lat"], 54)
                telegram.clear_locations(42)
                stale = await self.send(platform, choices[0].text)
            else:
                self.router.locations.clear(platform, "42")
                stale = await self.send(platform, payload=choices[0].payload)
            self.assertIn("устарела", stale.send_text.call_args.args[1])
            self.assertEqual(recent_points(self.router, platform, "42"), [])

    async def test_saved_before_failed_gfs_and_not_recounted_on_retry(self):
        for platform in PLATFORMS:
            def fail(*args, **kwargs):
                persisted.append(recent_points(self.router, platform, "42"))
                raise GfsProfileError("Ошибка GFS")
            persisted = []
            with patch("approach_product.build_approach", side_effect=fail), self.assertLogs("messenger.approach", "ERROR"):
                gateway = await self.send(platform, "/approach 60.0 30.375 +24")
                await self.router.approaches.wait_idle()
                retry = gateway.edit_text.call_args.kwargs["keyboard"].rows[0][0]
                await self.send(platform, payload=retry.payload)
                await self.router.approaches.wait_idle()
            self.assertEqual([points[0]["lon"] for points in persisted], [30.375, 30.375])
            item = (telegram.get_active_location(42) if platform == "telegram"
                    else self.router.locations.active(platform, "42"))
            self.assertEqual(item.use_count, 1)

    async def test_owner_and_chat_isolation(self):
        for platform, group in (("telegram", "-400"), ("max", "chat:404"), ("vk", "2000000001")):
            remember_point(self.router, platform, "42", GeoPoint(60, 31, "Тест"))
            key = recent_points(self.router, platform, "42")[0]["id"]
            self.assertIsNone(point_by_id(self.router, platform, "42", "9" * 50))
            self.assertIsNone(point_by_id(self.router, platform, "43", key))
            prompt = await self.send(platform, "/approach", chat=group)
            self.assertFalse(any(b.text.startswith("🕘") for b in self.buttons(prompt)))
            for user, chat in (("42", group), ("43", "43")):
                response = await self.send(platform, user=user, chat=chat,
                                           payload=encode_callback("approach", "recent", key))
                self.assertIn("устарела", response.send_text.call_args.args[1])
                response.edit_text.assert_not_called()
            self.assertEqual(recent_points(self.router, platform, "43"), [])

    async def test_concurrent_confirmations_and_old_recipe_do_not_corrupt_history(self):
        point = GeoPoint(55.75, 37.62, "Москва")
        await asyncio.gather(*(asyncio.to_thread(remember_point, self.router, "telegram", 42, point)
                               for _ in range(6)))
        self.assertEqual([p.use_count for p in telegram.get_recent_locations(42)], [6])
        self.router.locations.remember("max", 42, point)
        self.router.locations.ensure("max", 42, GeoPoint(55.75, 37.62, "Старое название"),
                                     used_at="2001-01-01T00:00:00Z")
        self.assertEqual(recent_points(self.router, "max", 42)[0]["label"], "Москва")
