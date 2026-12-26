from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram import ReplyKeyboardRemove
from telegram.ext import ApplicationHandlerStop

from geocode import GeoPoint
from messenger.contracts import CommonProductResult
from messenger.route_map_router import RouteMapMessengerRouter, route_map_payload
from messenger.router import RouterDependencies
from messenger.state import FlowState
from messenger.user_recipes import UserRecipeStore
from tests.test_telegram_icing import update, location_update
import telegram_route_map as tg


class TelegramRouteMapTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.origin = GeoPoint(55.75, 37.62, "Москва", "test")
        self.destination = GeoPoint(54.19, 37.62, "Тула", "test")
        self.built = []

        def builder(origin, destination, params, run, **kwargs):
            self.built.append((origin, destination, params, run))
            return CommonProductResult("route_map", "Карта готова", [], {"run_date": "20261210", "run_cycle": "00"})

        self.router = RouteMapMessengerRouter(RouterDependencies(geocode=lambda q, _: [self.destination if "Тула" in q else self.origin]),
            recipes=UserRecipeStore(Path(self.tmp.name) / "recipes.db"), route_map_builder=builder)
        self.bot = AsyncMock()
        self.bot.send_message.return_value = SimpleNamespace(message_id=20)
        self.context = SimpleNamespace(bot=self.bot, user_data={})

    async def asyncTearDown(self):
        await self.router.shutdown_route_maps()
        self.tmp.cleanup()

    async def test_direct_command_and_stateless_callback_reach_common_builder(self):
        with patch.object(tg, "_ROUTER", self.router), patch("telegram_bot._clear_pending"):
            with self.assertRaises(ApplicationHandlerStop):
                await tg.route_map_update(update("/route_map Москва -> Тула layer=icing context=750"), self.context)
            await self.router.route_map_wait_idle()
            self.assertEqual(self.built[-1][2]["layer"], "icing")
            self.assertEqual(self.built[-1][2]["context"], 750)
            event = tg._normalized(update("/route_map"))
            payload = route_map_payload("r", self.origin, self.destination, {"layer": "wind", "context": 250}, event=event)
            with self.assertRaises(ApplicationHandlerStop):
                await tg.route_map_update(update(payload=payload), self.context)
            await self.router.route_map_wait_idle()
        self.assertEqual(self.built[-1][2]["layer"], "wind")
        self.assertEqual(self.built[-1][2]["context"], 250)
        self.bot.answer_callback_query.assert_awaited_once()

    async def test_existing_route_callback_preserves_endpoints(self):
        from telegram_route import ROUTE_SESSION_KEY, _pack_point
        for lead in (48,97,100,119,384):
            with self.subTest(lead=lead):
                self.context.user_data[ROUTE_SESSION_KEY] = {
                    "step": "settings", "origin": _pack_point(self.origin),
                    "destination": _pack_point(self.destination), "lead": lead,
                }
                with patch.object(tg, "_ROUTER", self.router):
                    with self.assertRaises(ApplicationHandlerStop):
                        await tg.route_map_update(update(payload="route:weather"), self.context)
                state = self.router.sessions.get("telegram", "42", "7")
                self.assertEqual(state.product, "route_map")
                self.assertEqual(state.params["params"]["from"], lead)
                self.assertEqual(state.params["origin"], self.origin)
                self.assertNotIn(ROUTE_SESSION_KEY, self.context.user_data)
                self.assertEqual(self.built, [])

    async def test_location_only_captured_for_route_input_and_cancel_removes_keyboard(self):
        with patch.object(tg, "_ROUTER", self.router), patch("telegram_bot._clear_pending"):
            await tg.route_map_update(location_update(), self.context)
            self.bot.send_message.assert_not_awaited()
            with self.assertRaises(ApplicationHandlerStop):
                await tg.route_map_update(update("/route_map"), self.context)
            with self.assertRaises(ApplicationHandlerStop):
                await tg.route_map_update(location_update(), self.context)
            state = self.router.sessions.get("telegram", "42", "7")
            self.assertEqual(state.step, "await_destination")
            with self.assertRaises(ApplicationHandlerStop):
                await tg.route_map_update(update("↩ Отмена выбора пункта"), self.context)
        self.assertIsNone(self.router.sessions.get("telegram", "42", "7"))
        self.assertNotIn(tg.SESSION_KEY, self.context.user_data)
        self.assertTrue(any(isinstance(call.kwargs.get("reply_markup"), ReplyKeyboardRemove)
                            for call in self.bot.send_message.call_args_list))

    async def test_status_cancel_and_new_product_do_not_intercept_unrelated_flows(self):
        with patch.object(tg, "_ROUTER", self.router):
            await tg._command_guard(update("/status"), self.context)
            self.bot.send_message.assert_not_awaited()
            self.router.sessions.set("telegram", "42", "7", FlowState(product="route_map", step="await_route"))
            with self.assertRaises(ApplicationHandlerStop):
                await tg._command_guard(update("/status"), self.context)
            await tg._command_guard(update("/profile"), self.context)
            self.assertIsNone(self.router.sessions.get("telegram", "42", "7"))
            state = FlowState(product="profile", step="await_point")
            self.router.sessions.set("telegram", "42", "7", state)
            await tg._navigation_guard(update(payload="home:map"), self.context)
            self.assertIs(self.router.sessions.get("telegram", "42", "7"), state)

    async def test_animation_uses_native_transport(self):
        path = Path(self.tmp.name) / "route.mp4"
        path.write_bytes(b"test")
        self.bot.send_animation.return_value = SimpleNamespace(message_id=30)
        result = await tg.TelegramIcingGateway(self.bot).send_animation("7", path, caption="Облачность")
        self.assertEqual(result.message_id, "30")
        self.assertEqual(self.bot.send_animation.call_args.kwargs["caption"], "Облачность")


class TelegramRouteMapRegistrationTests(unittest.TestCase):
    def test_registered_before_existing_native_route_and_command_published(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456:TESTTOKEN", "ALL_PROXY": "", "HTTPS_PROXY": "", "HTTP_PROXY": "",
                                     "all_proxy": "", "https_proxy": "", "http_proxy": ""}):
            import telegram_bot
            application = telegram_bot.build_application()
        commands = {command for handlers in application.handlers.values() for handler in handlers
                    for command in getattr(handler, "commands", ())}
        self.assertIn("route_map", commands)
        self.assertIn("route", commands)
        self.assertTrue(any(getattr(handler, "callback", None) is tg.route_map_update
                            for handler in application.handlers[-32]))
        from messenger.commands import public_command_specs
        for platform in ("telegram", "max", "vk"):
            self.assertIn("route_map", [name for name, _ in public_command_specs(platform)])


if __name__ == "__main__":
    unittest.main()
