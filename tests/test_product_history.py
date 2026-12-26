"""Exercise real selection handlers and SQLite without downloading model data."""
from __future__ import annotations
from contextlib import ExitStack

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import telegram_route
import telegram_user_state
from geocode import GeoPoint
from gfs_core import GfsRun
from messenger.callback_codec import encode_callback
from messenger.contracts import Location, NormalizedEvent
from messenger.location_history import recent_points, remember_point
from messenger.router import RouterDependencies
from messenger.schedule_router import ScheduleMessengerRouter
from messenger.user_locations import MessengerLocationStore
from tests.test_messenger_menu_walkthrough import Gateway

PLATFORMS = ("telegram", "max", "vk")
POINT_PRODUCTS = ("profile", "aero", "windgram", "cloudgram", "map", "meteogram")
MOSCOW = GeoPoint(55.75, 37.62, "Москва", "test")
TVER = GeoPoint(56.86, 35.91, "Тверь", "test")


class ProductHistory(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db = Path(directory.name) / "messengers.db"
        self.stack.enter_context(patch.object(telegram_user_state, "DEFAULT_DB_PATH", self.db.with_name("telegram.db")))
        self.stack.enter_context(patch.dict(os.environ, {"WEATHERNEXT3_ENABLED": "1"}))
        self.geocode = Mock(side_effect=lambda q, limit: [MOSCOW, TVER] if q == "Выбор" else [MOSCOW])
        self.restart()

    def restart(self, cls=ScheduleMessengerRouter):
        run = GfsRun("20261226", "00")
        self.router = cls(
            RouterDependencies(geocode=self.geocode, latest_run_for_lead=lambda _: run),
            locations=MessengerLocationStore(self.db),
            icing_run_selector=lambda req: (req.run or run, ""),
        )
        self.addAsyncCleanup(self.router.shutdown_icing)
        self.addAsyncCleanup(self.router.shutdown_route_maps)
        self.addAsyncCleanup(self.router.approaches.shutdown)

    async def send(self, platform, text=None, *, payload=None, location=None, user="42", chat=None):
        command = text[1:].split()[0] if text and text.startswith("/") else None
        kind = "CALLBACK" if payload else "LOCATION" if location else "COMMAND" if command else "TEXT"
        gateway = Gateway(platform)
        event = NormalizedEvent(platform, "evt", kind, user, chat or user, message_id="90",
                                command=command, text=text, callback_payload=payload, callback_id="cb", location=location)
        await self.router.handle(event, gateway)
        if payload:
            self.assertEqual(gateway.calls[0][0], "answer")
        return gateway

    @staticmethod
    def buttons(gateway):
        return [b for row in gateway.keyboard().rows for b in row]

    async def choose(self, gateway, label):
        button = next(b for b in self.buttons(gateway) if b.text.startswith("🕘 ") and label in b.text)
        if button.action == "text":
            self.assertEqual(gateway.platform, "telegram")
            from telegram_icing import telegram_markup
            markup = telegram_markup(gateway.keyboard())
            self.assertIn(button.text, [b.text for row in markup.keyboard for b in row])
            return await self.send(gateway.platform, button.text)
        self.assertLessEqual(len(button.payload.encode()), 64)
        return await self.send(gateway.platform, payload=button.payload)

    async def test_home_utilities_and_settings_navigation(self):
        for platform in ("max", "vk"):
            with self.subTest(platform=platform):
                remember_point(self.router, platform, "42", MOSCOW)
                remember_point(self.router, platform, "42", TVER)
                home = await self.send(platform, "/start")
                payloads = {b.payload for b in self.buttons(home)}
                for scope, action in (("flow", "help"), ("schedule", "open"), ("settings", "open")):
                    payload = encode_callback(scope, action)
                    self.assertIn(payload, payloads)
                    view = await self.send(platform, payload=payload)
                    self.assertTrue(any(b.text == "🏠 Меню" for b in self.buttons(view)))
                    await self.send(platform, payload=encode_callback("flow", "home"))
                points = await self.send(platform, payload=encode_callback("settings", "locations"))
                button = next(b for b in self.buttons(points) if "Москва" in b.text)
                await self.send(platform, payload=button.payload)
                self.restart()
                self.assertEqual(self.router.locations.active(platform, "42").label, MOSCOW.label)
                for action in ("recipes", "clearp", "cleara", "back"):
                    card = await self.send(platform, payload=encode_callback("settings", action))
                    self.assertTrue(self.buttons(card))
                for command in ("/help", "/schedule", "/settings", "/status", "/cancel"):
                    answer = await self.send(platform, command)
                    self.assertTrue(any(text for kind, text, _ in answer.calls if kind == "text"), command)

    async def test_all_point_products_save_before_build_and_reopen_after_restart(self):
        for platform in PLATFORMS:
            for n, product in enumerate(POINT_PRODUCTS):
                with self.subTest(platform=platform, product=product):
                    await self.send(platform, payload=encode_callback("product", "open", product))
                    location = Location(55.1 + n, 37.62)
                    await self.send(platform, location=location)
                    await self.send(platform, "/cancel")
                    self.restart()
                    self.assertAlmostEqual(recent_points(self.router, platform, "42")[0]["lat"], location.lat)
                    prompt = await self.send(platform, "/" + product)
                    await self.choose(prompt, f"{location.lat:.4f}")
                    state = self.router.sessions.get(platform, "42", "42")
                    self.assertEqual((state.product, state.point.lat), (product, location.lat))
                    self.assertIn(state.step, ("choose_lead", "params"))
        self.geocode.assert_not_called()

    async def test_confirmed_candidate_only_no_cross_owner_or_group_recall(self):
        for platform in ("max", "vk"):
            for n, product in enumerate(POINT_PRODUCTS):
                with self.subTest(platform=platform, product=product):
                    owner = str(n + 101)
                    await self.send(platform, "/" + product, user=owner)
                    result = await self.send(platform, "Выбор", user=owner)
                    self.assertEqual(recent_points(self.router, platform, owner), [])
                    button = next(b for b in self.buttons(result) if "Тверь" in b.text)
                    await self.send(platform, payload=button.payload, user=owner)
                    point, = recent_points(self.router, platform, owner)
                    self.assertAlmostEqual(point["lat"], TVER.lat)
            prompt = await self.send(platform, "/map", user=owner)
            button = next(b for b in self.buttons(prompt) if "Тверь" in b.text)
            await self.send(platform, "/map")
            await self.send(platform, payload=button.payload)
            self.assertEqual(recent_points(self.router, platform, "42"), [])
            group = "chat:1" if platform == "max" else "2000000001"
            prompt = await self.send(platform, "/map", user=owner, chat=group)
            self.assertFalse(any(b.text.startswith("🕘 ") for b in self.buttons(prompt)))
            await self.send(platform, payload=button.payload, user=owner, chat=group)
            self.assertIsNone(self.router.sessions.get(platform, owner, group).point)

    async def test_routes_remember_both_endpoints_without_replacing_active_point(self):
        for platform in PLATFORMS:
            remember_point(self.router, platform, "42", MOSCOW)
            for product in ("route", "route_map"):
                with self.subTest(platform=platform, product=product):
                    await self.send(platform, "/" + product)
                    await self.send(platform, location=Location(56.86, 35.91))
                    await self.send(platform, location=Location(59.94, 30.31))
                    self.restart()
                    self.assertEqual({p["lat"] for p in recent_points(self.router, platform, "42")},
                                     {55.75, 56.86, 59.94})
                    prompt = await self.send(platform, "/" + product)
                    destination = await self.choose(prompt, "56.8600")
                    self.assertFalse(any("56.8600" in b.text for b in self.buttons(destination)))
                    await self.choose(destination, "Москва")
                    state = self.router.sessions.get(platform, "42", "42")
                    self.assertEqual((state.product, state.step), (product, "params"))
                    for role, lat in (("origin", 56.86), ("destination", 55.75)):
                        point = state.params[role]
                        self.assertAlmostEqual(point["lat"] if isinstance(point, dict) else point.lat, lat)
                    active = (telegram_user_state.get_active_location(42) if platform == "telegram"
                              else self.router.locations.active(platform, "42"))
                    self.assertEqual(active.label, MOSCOW.label)
        self.geocode.assert_not_called()

    async def test_icing_picker_saves_marker_and_restores_it(self):
        async def prompt(platform):
            menu = await self.send(platform, "/icing")
            card = await self.send(platform, payload=menu.keyboard().rows[0][0].payload)
            pick = next(b for b in self.buttons(card) if "Пункт на карте" in b.text)
            return await self.send(platform, payload=pick.payload)

        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                await prompt(platform)
                await self.send(platform, "Москва")
                self.restart()
                await self.choose(await prompt(platform), "Москва")
                state = self.router.sessions.get(platform, "42", "42")
                self.assertEqual(state.params["request"].point, (55.75, 37.62))

    async def test_optional_wn3_reuses_history_without_geocoder(self):
        from messenger.weathernext3_router import WeatherNext3MessengerRouter
        from telegram_weathernext3 import telegram_markup

        self.restart(WeatherNext3MessengerRouter)
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                remember_point(self.router, platform, "42", TVER, activate=False)
                prompt = await self.send(platform, "/wn3")
                if platform == "telegram":
                    labels = [b.text for row in telegram_markup(prompt.keyboard()).keyboard for b in row]
                    self.assertIn("🕘 Тверь", labels)
                await self.choose(prompt, "Тверь")
                state = self.router.sessions.get(platform, "42", "42")
                self.assertEqual((state.product, state.point.lat), ("weathernext3", TVER.lat))
        self.geocode.assert_not_called()

    async def test_clear_locations_does_not_reimport_saved_recipes(self):
        for platform in ("max", "vk"):
            self.router.recipes.record_success(platform, "42", "profile", {"lead": 24}, MOSCOW)
            await self.send(platform, "/settings")
            await self.send(platform, payload=encode_callback("settings", "clearp"))
            await self.send(platform, payload=encode_callback("settings", "clearpy"))
            self.restart()
            await self.send(platform, "/start")
            await self.send(platform, "/settings")
            self.assertEqual(recent_points(self.router, platform, "42"), [])
            self.assertEqual(len(self.router.recipes.list(platform, "42")), 1)

    async def test_telegram_native_route_from_history(self):
        for point in (TVER, MOSCOW):
            remember_point(self.router, "telegram", "42", point)
        update = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=42),
                                 effective_message=SimpleNamespace(reply_text=AsyncMock()), callback_query=None)
        context = SimpleNamespace(user_data={}, args=[])
        with patch.object(telegram_route, "record_telegram_user"):
            await telegram_route.route_command(update, context)
            response = update.effective_message.reply_text
            for label in ("Тверь", "Москва"):
                markup = response.await_args.kwargs["reply_markup"]
                data = next(b.callback_data for row in markup.inline_keyboard for b in row if label in b.text)
                update.callback_query = SimpleNamespace(data=data, answer=AsyncMock(), edit_message_text=AsyncMock())
                await telegram_route.route_callback(update, context)
                response = update.callback_query.edit_message_text
            state = context.user_data[telegram_route.ROUTE_SESSION_KEY]
            self.assertEqual((state["step"], state["origin"]["lat"], state["destination"]["lat"]),
                             ("settings", TVER.lat, MOSCOW.lat))
            self.assertEqual(telegram_user_state.get_active_location(42).label, "Москва")

    async def test_native_route_buttons_distinguish_nearby_homonyms(self):
        for lat in (59.87499, 59.87501):
            remember_point(self.router, "telegram", 42, GeoPoint(lat, 30.31, "Площадка"))
        update = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_chat=SimpleNamespace(id=42))
        keyboard = await telegram_route.route_point_keyboard(update)
        buttons = [b for row in keyboard.inline_keyboard for b in row if "Старт" in b.text]
        self.assertEqual(len(buttons), 2)
        for button in buttons:
            key = int(button.callback_data.split(":")[-1])
            self.assertIn(str(telegram_user_state.get_location(42, key).lat), button.text)

    def test_telegram_homonyms_are_distinct_and_ambiguous_old_reply_is_ignored(self):
        from telegram_ui import location_keyboard
        from user_location_session import get_recent_locations, match_recent_location_button

        for lat in (54, 58):
            remember_point(self.router, "telegram", "42", GeoPoint(lat, 34, "Киров", "test"))
        rows = location_keyboard(get_recent_locations(42)).keyboard
        labels = [b.text for row in rows for b in row if b.text.startswith("🕘 ")]
        self.assertEqual({match_recent_location_button(42, label).lat for label in labels}, {54, 58})
        self.assertIsNone(match_recent_location_button(42, "🕘 Киров"))
