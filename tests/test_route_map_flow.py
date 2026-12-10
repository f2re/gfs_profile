from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event

from geocode import GeoPoint
from gfs_core import GfsRun
from messenger.callback_codec import decode_callback, encode_callback
from messenger.contracts import CommonProductResult, Location, NormalizedEvent, ProductAttachment, ProgressEvent
from messenger.route_map_router import RouteMapMessengerRouter, route_map_from_payload, route_map_payload
from messenger.route_router import RouteMessengerRouter
from messenger.router import RouterDependencies
from messenger.state import FlowState
from messenger.user_recipes import UserRecipeStore
from tests.test_messenger_route_router import Gateway as BaseGateway


class Gateway(BaseGateway):
    async def send_animation(self, chat_id, path, *, caption=""):
        self.calls.append(("animation", str(path), caption))
        return await super().send_animation(chat_id, path, caption=caption)


class RouteMapFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = UserRecipeStore(self.root / "recipes.db")
        self.origin = GeoPoint(55.75, 37.62, "Москва", "test")
        self.destination = GeoPoint(54.19, 37.62, "Тула", "test")
        self.built, self.paths = [], []
        self.router = self.new_router()
        self.gateway = Gateway("max")

    async def asyncTearDown(self):
        await self.router.shutdown_route_maps()
        self.tmp.cleanup()

    def new_router(self, builder=None, geocode=None):
        return RouteMapMessengerRouter(
            RouterDependencies(geocode=geocode or (lambda query, _limit: [self.destination if "Тула" in query else self.origin])),
            recipes=self.store, route_map_builder=builder or self.builder, progress_interval_seconds=.25)

    def event(self, platform="max", **kwargs):
        return NormalizedEvent(platform, None, kwargs.pop("event_type", "COMMAND"), "42", "7", **kwargs)

    def callback(self, payload, platform="max", **kwargs):
        return self.event(platform, event_type="CALLBACK", callback_payload=payload,
                          callback_id="answer", message_id="10", **kwargs)

    def builder(self, origin, destination, params, run, **kwargs):
        self.built.append((origin, destination, params, run))
        kwargs["progress_callback"](ProgressEvent("render", "Формирую анимацию"))
        outputs = []
        for kind, suffix, mime in (("image", "png", "image/png"), ("animation", "mp4", "video/mp4"), ("file", "html", "text/html")):
            path = self.root / f"map-{len(self.built)}.{suffix}"
            path.write_bytes(b"test")
            self.paths.append(path)
            outputs.append(ProductAttachment(kind, path, path.name, "Подпись", mime))
        return CommonProductResult("route_map", "Карта готова · 11.12.2026 00:00 UTC", outputs,
                                   {"run_date": "20261210", "run_cycle": "00"})

    def payload(self, action, params=None, platform="max", run=None):
        return route_map_payload(action, self.origin, self.destination, params or {},
                                 event=self.event(platform), run=run)

    def last_keyboard(self, gateway=None):
        return next(call[2] for call in reversed((gateway or self.gateway).calls)
                    if call[0] in {"send_text", "edit_text"} and call[2] is not None)

    async def test_same_request_delivers_png_animation_html_on_all_transports(self):
        for platform in ("telegram", "max", "vk"):
            with self.subTest(platform=platform):
                gateway = Gateway(platform)
                await self.router.handle(self.event(platform, text="/route_map Москва -> Тула layer=wind", command="route_map"), gateway)
                await self.router.route_map_wait_idle()
                self.assertEqual(self.built[-1][2]["layer"], "wind")
                self.assertEqual([call[0] for call in gateway.calls if call[0] in {"image", "animation", "file"}],
                                 ["image", "animation", "file"])
                repeat = next(button.payload for row in self.last_keyboard(gateway).rows for button in row if button.text == "↻ Этот расчёт")
                action, _origin, _destination, params, run = route_map_from_payload(repeat, self.event(platform))
                self.assertEqual((action, params["layer"], run), ("r", "wind", GfsRun("20261210", "00")))
        self.assertTrue(all(not path.exists() for path in self.paths))

    async def test_stateless_buttons_restore_request_after_restart_and_are_owner_bound(self):
        params = {"layer": "all", "from": 120, "to": 171, "step": 3, "wind_field": "gust", "wind": 17.5,
                  "corridor": 200, "level": 700}
        payload = self.payload("r", params, run=GfsRun("20261210", "06"))
        self.assertLessEqual(len(payload.encode()), 64)
        replacement = self.new_router()
        await replacement.handle(self.callback(payload), self.gateway)
        await replacement.route_map_wait_idle()
        self.assertEqual(self.built[-1][2]["wind"], 17.5)
        self.assertEqual(self.built[-1][3], GfsRun("20261210", "06"))
        for foreign in (replace(self.event(), user_id="43"), replace(self.event(), chat_id="8"), self.event("vk")):
            with self.subTest(foreign=foreign), self.assertRaisesRegex(ValueError, "другому"):
                route_map_from_payload(payload, foreign)

    async def test_ambiguous_origin_and_destination_require_explicit_selection(self):
        alternatives = [self.origin, GeoPoint(55, 38, "Москва, другой пункт", "test")]
        destinations = [self.destination, GeoPoint(54, 38, "Тула, другой пункт", "test")]
        self.router = self.new_router(geocode=lambda q, limit: destinations if q == "Тула" else alternatives)
        await self.router.handle(self.event(text="/route_map Москва -> Тула", command="route_map"), self.gateway)
        first = self.last_keyboard().rows[0][0].payload
        self.assertEqual(self.built, [])
        await self.router.handle(self.callback(first), self.gateway)
        second = self.last_keyboard().rows[0][0].payload
        self.assertNotEqual(first, second)
        await self.router.handle(self.callback(first), self.gateway)
        self.assertEqual(self.built, [])
        self.assertIn("устарел", self.gateway.calls[-1][1])
        await self.router.handle(self.callback(second), self.gateway)
        await self.router.route_map_wait_idle()
        self.assertEqual((self.built[-1][0].label, self.built[-1][1].label), ("Москва", "Тула"))

    async def test_location_start_and_text_destination_open_card_without_computing(self):
        await self.router.handle(self.event(command="route_map", text="/route_map"), self.gateway)
        await self.router.handle(self.event(event_type="LOCATION", location=Location(55.75, 37.62)), self.gateway)
        await self.router.handle(self.event(event_type="TEXT", text="Тула"), self.gateway)
        state = self.router.sessions.get("max", "42", "7")
        self.assertEqual((state.product, state.step), ("route_map", "params"))
        self.assertEqual(self.built, [])
        self.assertIn("Тула", self.gateway.calls[-1][1])
        self.assertTrue(all(len(button.payload.encode()) <= 64 for row in self.last_keyboard().rows
                            for button in row if button.action == "callback"))

    async def test_layer_parameters_and_all_384_leads_remain_usable(self):
        await self.router.handle(self.callback(self.payload("l")), self.gateway)
        labels = [button.text for row in self.last_keyboard().rows for button in row]
        for label in ("Облачность", "Осадки", "Обледенение", "Условия грозы", "Сильный ветер", "Все пять слоёв"):
            self.assertTrue(any(label in value for value in labels))
        await self.router.handle(self.callback(self.payload("o", {"from": 0, "to": 384, "step": 24})), self.gateway)
        labels = [button.text for row in self.last_keyboard().rows for button in row]
        self.assertIn("Шаг 24 ч", labels)
        self.assertNotIn("Шаг 3 ч", labels)
        await self.router.handle(self.callback(self.payload("t17", {"from": 24, "to": 48, "step": 3})), self.gateway)
        choice = next(button.payload for row in self.last_keyboard().rows for button in row if button.text == "+384 ч")
        _, _, _, params, _ = route_map_from_payload(choice, self.event())
        self.assertEqual(params["to"], 384)
        self.assertGreater(params["step"], 3)
        await self.router.handle(self.callback(choice), self.gateway)
        self.assertIn("+24…+384", self.gateway.calls[-1][1])

    async def test_duplicate_job_and_cancel_stop_delivery_and_clean_outputs(self):
        started = Event()

        def blocked(origin, destination, params, run, **kwargs):
            started.set()
            kwargs["cancel_event"].wait(2)
            return self.builder(origin, destination, params, run, **kwargs)

        self.router = self.new_router(builder=blocked)
        event = self.event(command="route_map", text="/route_map Москва -> Тула")
        await self.router.handle(event, self.gateway)
        self.assertTrue(await asyncio.to_thread(started.wait, 1))
        await self.router.handle(self.callback(self.payload("r")), self.gateway)
        self.assertIn("уже рассчитывается", self.gateway.calls[-1][1])
        await self.router.handle(self.event(command="status", text="/status"), self.gateway)
        self.assertTrue(any("Остановить" in button.text for row in self.last_keyboard().rows for button in row))
        await self.router.handle(self.event(command="cancel", text="/cancel"), self.gateway)
        await self.router.route_map_wait_idle()
        self.assertEqual(len(self.built), 1)
        self.assertFalse(any(call[0] in {"image", "animation", "file"} for call in self.gateway.calls))
        self.assertTrue(all(not path.exists() for path in self.paths))
        self.assertFalse(self.router.route_map_jobs)

    async def test_finished_job_does_not_override_new_profile_wizard(self):
        release = Event()

        def blocked(origin, destination, params, run, **kwargs):
            release.wait(2)
            return self.builder(origin, destination, params, run, **kwargs)

        self.router = self.new_router(builder=blocked)
        await self.router.handle(self.callback(self.payload("r")), self.gateway)
        state = FlowState(product="profile", step="await_point")
        self.router.sessions.set("max", "42", "7", state)
        release.set()
        await self.router.route_map_wait_idle()
        self.assertIs(self.router.sessions.get("max", "42", "7"), state)

    async def test_existing_route_card_opens_route_map_with_same_endpoints(self):
        router = RouteMessengerRouter(RouterDependencies(geocode=lambda *_: []), recipes=self.store)
        for lead in (48,97,100,119):
            with self.subTest(lead=lead):
                await router._send_route_card(self.event(), self.gateway, self.origin, self.destination, {"lead": lead})
                weather = next(button.payload for row in self.last_keyboard().rows for button in row
                               if button.text == "🗺️ Карта и анимация")
                self.assertEqual(decode_callback(weather).scope, "route")
                await router.handle(self.callback(weather), self.gateway)
                state = router.sessions.get("max", "42", "7")
                self.assertEqual(state.product, "route_map")
                self.assertEqual((state.params["origin"], state.params["destination"]), (self.origin, self.destination))
                self.assertEqual(state.params["params"]["from"], lead)


if __name__ == "__main__":
    unittest.main()
