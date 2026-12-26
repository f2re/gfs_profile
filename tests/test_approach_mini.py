from contextlib import ExitStack
import asyncio
import base64
import gzip
import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI

from approach_settings import operator_settings
from geocode import GeoPoint
from gfs_core import GfsProfileError
from messenger.approach_mini import MiniApp
from messenger.contracts import NormalizedEvent, UiKeyboard
from messenger.max.gateway import MaxGateway, _keyboard_attachment
from messenger.mini_launch import launch_rows
from messenger.router import MessengerRouter, RouterDependencies
from telegram_icing import telegram_markup


def signed(platform, user=77, age=0, context=""):
    fields = dict(user=json.dumps(dict(id=user, first_name="Иван + Б")), auth_date=str(int(time.time()-age)))
    if context:
        fields["start_param"] = context
    key = hmac.digest(b"WebAppData", (platform+"-test").encode(), "sha256")
    message = "\n".join(k+"="+v for k, v in sorted(fields.items()))
    return urlencode({**fields, "hash": hmac.digest(key, message.encode(), "sha256").hex()})


class MiniTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch("telegram_user_state.DEFAULT_DB_PATH", Path(tmp)/"telegram.sqlite3"))
        self.stack.enter_context(patch("messenger.mini_launch.STATE", Path(tmp)/"receipt"))
        self.stack.enter_context(patch.dict(os.environ, dict(
            APPROACH_MINI_MODE="auto", MESSENGER_RUNTIME_ENABLED="1",
            MESSENGER_PREFERENCES_DB=tmp+"/prefs.db", APPROACH_MINI_URL="https://example.org/mini/approach",
            TELEGRAM_ENABLED="1", MAX_ENABLED="1", TELEGRAM_BOT_TOKEN="telegram-test", MAX_BOT_TOKEN="max-test",
            MAX_WEBHOOK_SECRET="secret", MAX_WEBHOOK_URL="https://example.org/hooks/max",
            MAX_MINI_BOT_USERNAME="@WeatherBot")))
        self.point = GeoPoint(55.75, 37.62, "Москва")
        self.router = MessengerRouter(RouterDependencies(geocode=lambda q, limit: [self.point]))
        self.mini = MiniApp(self.router)
        self.addAsyncCleanup(self.mini.shutdown)
        app = FastAPI()
        app.include_router(self.mini.api)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://example.org/mini/approach/")
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, platform, action, auth=None, **params):
        data = dict(initData=signed(platform) if auth is None else auth, **params)
        return await self.client.post(platform+"/"+action, json=data)

    async def test_native_buttons_and_pages(self):
        for platform in ("telegram", "max"):
            response = await self.client.get(platform)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(platform+"-test", response.text)
            self.assertIn("max-web-app.js" if platform=="max" else "telegram-web-app.js", response.text)
            self.assertIn("function crossTime", response.text)
            event = NormalizedEvent(platform, "x", "CALLBACK", "77", "77")
            keyboard = UiKeyboard.from_rows(launch_rows(event, self.point, 48))
            if platform == "telegram":
                native = telegram_markup(keyboard).inline_keyboard[0][0]
                self.assertIn("/telegram?point=", native.web_app.url)
                payload = native.web_app.url.split("=")[-1]
                self.assertIsNone(native.callback_data)
            else:
                native = _keyboard_attachment(keyboard)["payload"]["buttons"][0][0]
                self.assertEqual((native["type"], native["web_app"]), ("open_app", "WeatherBot"))
                payload = native["payload"]
                self.assertLessEqual(len(payload), 512)
                init = await self.post(platform, "init", signed(platform, context=payload))
                self.assertEqual(init.json()["start"], payload)
            self.assertEqual(json.loads(base64.urlsafe_b64decode(payload+"===")), [55.75, 37.62, "Москва", 48])
        self.assertFalse(launch_rows(NormalizedEvent("telegram", "x", "TEXT", "77", "-44")))
        with patch.dict(os.environ, APPROACH_MINI_URL="http://example.org/mini/approach"):
            self.assertFalse(launch_rows(event))
            self.assertEqual((await self.client.get("max")).status_code, 404)
            self.assertEqual((await self.post("telegram", "init")).status_code, 404)

    async def test_max_rejected_open_app_keeps_pack_without_duplicate_on_timeout(self):
        from messenger.contracts import UiButton
        from messenger.errors import PlatformPermanentError, PlatformTemporaryError
        event = NormalizedEvent("max", "x", "CALLBACK", "77", "user:77")
        keyboard = UiKeyboard.from_rows(launch_rows(event, self.point)+[[UiButton("PNG", "callback", "pack")]])
        client = Mock()
        client.edit_message.side_effect = [PlatformPermanentError("MAX HTTP 400: invalid button"), {}]
        gateway = MaxGateway(client)
        await gateway.edit_text("user:77", "34", "Выбор", keyboard=keyboard)
        buttons = client.edit_message.call_args.args[1]["attachments"][0]["payload"]["buttons"]
        self.assertEqual([[b["type"] for b in r] for r in buttons], [["callback"]])
        client.send_message.side_effect = PlatformTemporaryError("timeout")
        with self.assertRaises(PlatformTemporaryError):
            await gateway.send_text("user:77", "Выбор", keyboard=keyboard)
        self.assertEqual(client.send_message.call_count, 1)

    async def test_identity_and_size(self):
        for pf in ("max", "telegram"):
            raw = signed(pf)
            for bad in ("", "abc", raw+"&hash=bad", raw+"&user=a", raw.replace("77", "88"),
                        signed(pf, age=3605), signed(pf, age=-600), signed(pf, user=0),
                        signed("telegram" if pf=="max" else "max")):
                self.assertEqual((await self.post(pf, "init", bad)).status_code, 401)
            self.assertEqual((await self.post(pf, "init", raw, extra="x"*25000)).status_code, 413)
            self.assertEqual((await self.client.post(pf+"/init", content="{}")).status_code, 415)

    async def test_recalculate_and_owner_isolation(self):
        with patch("messenger.approach_mini.make_result", return_value=gzip.compress(b'{"rows":[]}')) as compute:
            for pf in ("telegram", "max"):
                operator_settings(pf, 77, "timed=off")
                point = (await self.post(pf, "find", query="Москва")).json()[0]
                for speed in [360, 220]:
                    result = await self.post(pf, "calculate", point=point, lead=24, user_id="88",
                                             settings=f"sector=3 start=500 speed={speed} icing=on head=8:14")
                    key = result.json()["id"]
                    await self.mini.jobs[pf, "77"].task
                    self.assertEqual((await self.post(pf, "status", id=key)).json()["state"], "done")
                    self.assertEqual((await self.post(pf, "result", id=key)).json(), {"rows": []})
                    self.assertEqual((await self.post(pf, "result", signed(pf, user=88), id=key)).status_code, 404)
                    self.assertEqual((await self.post(pf, "cancel", id="bad")).status_code, 404)
                    prefs = compute.call_args.args[2]
                    self.assertEqual((prefs.speed, prefs.sector, prefs.start, prefs.timed), (speed, 3, 500, True))
                    self.assertFalse(operator_settings(pf, 77).timed)
                    self.assertEqual(operator_settings(pf, 88).speed, 360)
                self.mini.expire((pf,"77"), key)
                self.assertEqual((await self.post(pf, "result", id=key)).status_code, 404)

    async def test_failed_download_does_not_expose_request(self):
        error = GfsProfileError("Ошибка GFS: 500 Server Error for url: https://nomads.example/?file=f024")
        with patch("messenger.approach_mini.make_result", side_effect=error):
            for platform in ("telegram", "max"):
                with self.assertLogs("messenger.approach_mini", level="ERROR"):
                    response = await self.post(platform, "calculate", lead=24, point=dict(lat=60, lon=30.375))
                    await self.mini.jobs[platform, "77"].task
                status = (await self.post(platform, "status", id=response.json()["id"])).json()
                self.assertEqual(status["state"], "error")
                self.assertIn("GFS", status["message"])
                self.assertNotRegex(status["message"], r"nomads|https|file=|Server Error")

    async def test_history_survives_restart_failure_and_has_owner_scoped_ids(self):
        from messenger.location_history import recent_points, remember_point

        for pf in ("telegram", "max"):
            self.assertEqual((await self.post(pf, "init")).json()["recent"], [])
            await self.post(pf, "find", query="Москва")
            self.assertEqual(recent_points(self.router, pf, 77), [])
            # Launch parameters and a failed geocoder search cannot populate recent history.
            point = dict(label="Казань", lat=55.79, lon=49.12)
            with patch("messenger.approach_mini.make_result", side_effect=GfsProfileError("нет данных")):
                with self.assertLogs("messenger.approach_mini", level="ERROR"):
                    response = await self.post(pf, "calculate", point=point, lead=24)
                    await self.mini.jobs[pf, "77"].task
            self.assertTrue(response.json()["remembered"])
            self.assertEqual(recent_points(self.router, pf, 77)[0]["label"], "Казань")
            self.assertTrue(remember_point(self.router, pf, 77, self.point))
            restarted = MiniApp(MessengerRouter(self.router.deps))
            self.addAsyncCleanup(restarted.shutdown)
            result = await restarted.dispatch((pf, "77"), "", "init", {})
            self.assertEqual({r["label"] for r in result["recent"]}, {"Казань", "Москва"})
            key = next(r["id"] for r in result["recent"] if r["label"] == "Казань")
            denied = await self.post(pf, "calculate", signed(pf, user=88), recent_id=key, lead=0)
            self.assertEqual(denied.status_code, 404)
            self.assertFalse((await self.post(pf, "init", signed(pf, user=88))).json()["recent"])
            with patch("messenger.approach_mini.make_result", return_value=gzip.compress(b"{}")) as compute:
                response = await self.post(pf, "calculate", recent_id=key, point=dict(lat=0, lon=0), lead=24)
                await self.mini.jobs[pf, "77"].task
                self.assertEqual(response.status_code, 200)
                self.assertEqual(compute.call_args.args[0], point)
                self.assertEqual(len(response.json()["recent"]), 2)
            self.assertEqual((await self.post(pf, "calculate", recent_id="bad", lead=24)).status_code, 404)

    async def test_signed_selection_still_uses_original_coordinates_after_another_nearby_choice(self):
        from gfs_core import snap_to_gfs_grid

        first = dict(lat=59.874, lon=30.31, label="Пункт А")
        second = dict(lat=59.876, lon=30.31, label="Пункт Б")
        self.assertNotEqual(snap_to_gfs_grid(first["lat"], first["lon"]),
                            snap_to_gfs_grid(second["lat"], second["lon"]))
        for platform in ("telegram", "max"):
            with self.subTest(platform=platform), patch(
                "messenger.approach_mini.make_result", return_value=gzip.compress(b"{}")
            ) as compute:
                async def submit(**args):
                    response = await self.post(platform, "calculate", lead=24, **args)
                    self.assertEqual(response.status_code, 200)
                    await self.mini.jobs[platform, "77"].task
                    return response.json()["recent"]

                key = (await submit(point=first))[0]["id"]
                self.assertEqual(len(await submit(point=second)), 2)
                denied = await self.post(platform, "calculate", signed(platform, user=78), recent_id=key, lead=24)
                self.assertEqual(denied.status_code, 404)
                for _ in range(2):
                    recent = await submit(recent_id=key)
                    self.assertEqual(compute.call_args.args[0], first)
                    self.assertEqual([p["lat"] for p in recent], [first["lat"], second["lat"]])
                    self.assertEqual(recent[0]["id"], key)

    async def test_concurrent_admission_fast_queue_cancel_and_isolated_results(self):
        from messenger.runtime_resources import RuntimeResources
        RuntimeResources.from_limits(gfs=2).configure_router(self.router)
        hold = threading.Event()
        started = threading.Event()
        calls = []
        lock = threading.Lock()

        def build(point, *args):
            with lock:
                calls.append(point["lat"])
                if len(calls) == 2:
                    started.set()
            hold.wait(10)
            return gzip.compress(json.dumps(point).encode())

        async def submit(i):
            pf = "max" if i % 2 else "telegram"
            res = await self.post(pf, "calculate", signed(pf, i), lead=24, point=dict(lat=i, lon=37))
            return pf, str(i), res

        with patch("messenger.approach_mini.make_result", side_effect=build):
            try:
                results = await asyncio.wait_for(asyncio.gather(*(submit(i) for i in range(1, 17))), 8)
                self.assertTrue(all(r.status_code == 200 for _, _, r in results))
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.assertEqual(len(calls), 2)
                self.assertEqual((await submit(17))[2].status_code, 429)
                self.assertEqual((await submit(1))[2].status_code, 409)
                pf, uid, resp = next(item for item in results if int(item[1]) not in calls)
                job = self.mini.jobs[pf, uid]
                await self.post(pf, "cancel", signed(pf, int(uid)), id=resp.json()["id"])
                await asyncio.wait_for(asyncio.shield(job.task), 2)
                self.assertEqual(job.state, "cancelled")
                self.assertNotIn(int(uid), calls)
                self.assertEqual((await submit(17))[2].status_code, 200)
            finally:
                hold.set()
            await asyncio.gather(*(j.task for j in self.mini.jobs.values()))
            for (_, owner), item in self.mini.jobs.items():
                self.assertEqual(item.state, "done")
                self.assertEqual(json.loads(gzip.decompress(item.result))["lat"], int(owner))
            self.assertEqual(len(set(calls)), 16)

    async def test_validation_and_stop(self):
        params = dict(lead=24, point=dict(lat=55, lon=37))
        for extra in (dict(lead=122), dict(lead=True), dict(point=dict(lat=95, lon=0)),
                      dict(settings="speed=150 radius=1"), dict(settings="timed=off"), dict(settings="temp=8:5")):
            resp = await self.post("max", "calculate", **{**params, **extra})
            self.assertEqual(resp.status_code, 422)
        self.assertEqual(operator_settings("max", 77).speed, 360)
        reached = threading.Event()

        def compute(point, lead, prefs, progress, cancel):
            progress(dict(message="Проверка"))
            reached.set()
            cancel.wait(3)
            return b""

        with patch("messenger.approach_mini.make_result", side_effect=compute):
            key = (await self.post("max", "calculate", **params)).json()["id"]
            self.assertTrue(await asyncio.to_thread(reached.wait, 2))
            self.assertEqual((await self.post("max", "init")).json()["active"], key)
            self.assertEqual((await self.post("max", "calculate", **params)).status_code, 409)
            await self.post("max", "cancel", id=key)
            await self.mini.jobs["max", "77"].task
            self.assertEqual((await self.post("max", "status", id=key)).json()["state"], "cancelled")
