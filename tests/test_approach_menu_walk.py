"""Walk the rendered approach keyboards with the router used by the bot."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from approach_settings import operator_settings
from gfs_core import GfsRun, canonical_leads
from messenger.approach import HEIGHTS_M, OPEN, RADII_KM, SPEEDS
from messenger.callback_codec import decode_callback, encode_callback
from messenger.contracts import Location, NormalizedEvent
from messenger.max.gateway import _keyboard_attachment
from messenger.router import LEAD_PAGE_SIZE, RouterDependencies
from messenger.schedule_router import ScheduleMessengerRouter
from messenger.user_recipes import UserRecipeStore
from telegram_icing import telegram_markup
from tests.test_messenger_menu_walkthrough import Gateway


class ApproachMenuWalk(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        db = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "prefs.db"
        stack.enter_context(patch.dict(os.environ, MESSENGER_PREFERENCES_DB=str(db), APPROACH_MINI_MODE="off"))
        self.router = ScheduleMessengerRouter(
            RouterDependencies(geocode=lambda *_: [], latest_run_for_lead=lambda _: GfsRun("20261226", "00")),
            recipes=UserRecipeStore(db),
        )

    async def open_point(self, platform):
        self.gateway = Gateway(platform)
        await self.router.handle(NormalizedEvent(platform, "1", "COMMAND", "42", "42",
                                                 command="approach", text="/approach"), self.gateway)
        await self.router.handle(NormalizedEvent(platform, "2", "LOCATION", "42", "42",
                                                 location=Location(60, 30.375)), self.gateway)

    def buttons(self):
        """Read returned callbacks, including Telegram's native home mapping."""
        keyboard = self.gateway.calls[-1][2]
        self.assertIsNotNone(keyboard, self.gateway.calls[-1])
        if self.gateway.platform == "telegram":
            rows = telegram_markup(keyboard).inline_keyboard
            buttons = [(b.callback_data, b.text) for row in rows for b in row]
        else:
            rows = _keyboard_attachment(keyboard)["payload"]["buttons"]
            buttons = [(b["payload"], b["text"]) for row in rows for b in row]
        for row in rows:
            self.assertLessEqual(len(row), 3)
        for payload, label in buttons:
            self.assertLessEqual(len(payload.encode()), 64, label)
        self.assertEqual(len(buttons), len(dict(buttons)))
        return dict(buttons)

    async def click(self, action, value=None):
        payload = OPEN if action == "open" else encode_callback("approach", action, value)
        buttons = self.buttons()
        if action == "leadpage":
            payload = encode_callback("approach", action, f"{self.token}.{value}")
        self.assertIn(payload, buttons)
        before = len(self.gateway.calls)
        event = NormalizedEvent(self.gateway.platform, "3", "CALLBACK", "42", "42", message_id="90",
                                callback_id="cb", callback_payload=payload)
        await self.router.handle(event, self.gateway)
        self.assertEqual(self.gateway.calls[before][0], "answer")
        self.assertEqual(sum(c[0] == "answer" for c in self.gateway.calls[before:]), 1)

    def leads(self):
        terms = []
        for payload, label in self.buttons().items():
            if payload.startswith("v1|approach|lead|"):
                token, term = decode_callback(payload).value.split(".")
                self.assertEqual(token, self.token)
                self.assertEqual(label.split()[0], f"+{term}")
                terms.append(int(term))
        return terms

    async def test_all_leads_both_directions_and_new_point(self):
        leads = canonical_leads()
        pages = (len(leads) + LEAD_PAGE_SIZE - 1) // LEAD_PAGE_SIZE
        for platform in ("telegram", "max"):
            with self.subTest(platform=platform):
                await self.open_point(platform)
                state = self.router.sessions.get(platform, "42", "42")
                self.token = state.params["_point_token"]
                quick = [0, 3, 6, 12, 24, 48]
                self.assertEqual(self.leads(), quick)
                self.assertIn("+24 · 27.12 00:00", self.buttons().values())
                for page in [*range(1, pages + 1), *range(pages - 1, 0, -1)]:
                    await self.click("leadpage", page)
                    self.assertEqual(self.leads(), leads[(page - 1) * LEAD_PAGE_SIZE:page * LEAD_PAGE_SIZE])
                await self.click("leadpage", 0)
                self.assertEqual(self.leads(), quick)
                await self.click("open")
                state = self.router.sessions.get(platform, "42", "42")
                self.assertEqual(state.step, "await_point")
                self.assertIsNone(state.point)

    async def test_every_setting_persists_and_returns_to_same_point(self):
        for platform in ("telegram", "max"):
            with self.subTest(platform=platform):
                await self.open_point(platform)
                self.token = self.router.sessions.get(platform, "42", "42").params["_point_token"]
                await self.click("settings")
                for key, choices in (("radius", RADII_KM), ("height", HEIGHTS_M)):
                    for value in choices:
                        await self.click(key, value)
                        self.assertEqual(getattr(operator_settings(platform, "42"), key), int(value))
                await self.click("panel", "motion")
                for speed in SPEEDS:
                    await self.click("speed", speed)
                    self.assertEqual(operator_settings(platform, "42").speed, int(speed))
                for mode in ("off", "on"):
                    await self.click("timed", mode)
                    self.assertEqual(operator_settings(platform, "42").timed, mode == "on")
                await self.click("panel", "sector")
                await self.click("panel", "main")
                for sector in (*range(1, 13), 0):
                    await self.click("panel", "sector")
                    await self.click("sector", sector)
                    self.assertEqual(operator_settings(platform, "42").sector, sector)
                await self.click("leadpage", 0)
                self.assertIn(24, self.leads())
                home = "prefs:home" if platform == "telegram" else encode_callback("flow", "home")
                self.assertIn(home, self.buttons())
