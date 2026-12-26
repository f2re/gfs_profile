from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram_product_wizard import copy_command, params_keyboard, set_point, start_aero_wizard_state, start_cloudgram_wizard_state, start_map_wizard_state, start_windgram_wizard_state


def _button_texts(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


class ProductWizardTests(unittest.TestCase):
    def test_aero_copy_command_has_no_type_selector(self) -> None:
        state = start_aero_wizard_state(24, "stuve")
        state = set_point(state, {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        self.assertEqual(state["diagram_type"], "skewt")
        self.assertEqual(copy_command(state), "/aero 45.0000 39.0000 +24")
        texts = _button_texts(params_keyboard(state))
        self.assertFalse(any(text in {"STUVE", "EMAGRAM", "SKEWT"} or "STUVE" in text or "EMAGRAM" in text for text in texts))

    def test_windgram_copy_command_uses_coordinates_and_params(self) -> None:
        state = start_windgram_wizard_state()
        state = set_point(state, {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["to"] = 240
        state["time_step"] = 6
        state["param"] = "temp"
        self.assertEqual(copy_command(state), "/windgram 45.0000 39.0000 from=0 to=240 step=6 top=500 param=temp")

    def test_windgram_keyboard_does_not_show_fixed_top_selector(self) -> None:
        state = set_point(start_windgram_wizard_state(), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        texts = _button_texts(params_keyboard(state))
        self.assertNotIn("✓ top 500 гПа", texts)

    def test_cloudgram_copy_command_uses_coordinates_and_params(self) -> None:
        state = start_cloudgram_wizard_state()
        state = set_point(state, {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["to"] = 72
        state["time_step"] = 3
        self.assertEqual(copy_command(state), "/cloudgram 45.0000 39.0000 from=0 to=72 step=3 mode=pro")

    def test_cloudgram_copy_command_can_use_simple_mode(self) -> None:
        state = start_cloudgram_wizard_state()
        state = set_point(state, {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["mode"] = "simple"
        self.assertEqual(copy_command(state), "/cloudgram 45.0000 39.0000 from=0 to=72 step=3 mode=simple")

    def test_map_copy_command_defaults_to_static_lead(self) -> None:
        state = start_map_wizard_state(24)
        state = set_point(state, {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 +24")
        self.assertEqual(state["radius"], 500)

    def test_map_copy_command_keeps_explicit_old_and_regional_extent(self):
        from messenger.map_service import parse_map_input
        state = set_point(start_map_wizard_state(24), {"lat": 45., "lon": 39., "label": "Краснодар"})
        for radius in (50, 100, 500, 1000, 125.5):
            state["radius"] = radius
            repeated = parse_map_input(copy_command(state).split(" ", 1)[1])
            self.assertEqual(repeated.radius_km, radius)

    def test_map_keyboard_has_plus_96_and_two_basemap_modes(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        texts = _button_texts(params_keyboard(state))
        self.assertIn("+96ч", texts)
        self.assertNotIn("+12ч", texts)
        self.assertIn("✓ Полная", texts)
        self.assertIn("Базовая", texts)
        self.assertNotIn("Вода", texts)
        self.assertNotIn("Города", texts)
        self.assertNotIn("Дороги", texts)

    def test_map_animation_keyboard_reaches_plus_96_with_six_hour_step(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["mode"] = "gif"
        state["to"] = 96
        state["time_step"] = 6
        texts = _button_texts(params_keyboard(state))
        self.assertIn("✓ до +96", texts)
        self.assertIn("✓ шаг 6ч", texts)
        self.assertNotIn("шаг 1ч", texts)
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 from=0 to=96 step=6 mode=gif")

    def test_map_animation_keyboard_allows_one_hour_step_for_short_range(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["mode"] = "gif"
        state["to"] = 12
        texts = _button_texts(params_keyboard(state))
        self.assertIn("шаг 1ч", texts)
        state["time_step"] = 1
        texts = _button_texts(params_keyboard(state))
        self.assertIn("✓ шаг 1ч", texts)
        self.assertIn("✓ до +12", texts)
        self.assertNotIn("до +24", texts)
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 from=0 to=12 step=1 mode=gif")

    def test_map_copy_command_can_use_png_series(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["mode"] = "series"
        state["to"] = 48
        state["time_step"] = 6
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 from=0 to=48 step=6 mode=series")

    def test_map_copy_command_can_use_animation(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["mode"] = "gif"
        state["to"] = 48
        state["time_step"] = 6
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 from=0 to=48 step=6 mode=gif")

    def test_map_copy_command_can_set_basic_basemap(self) -> None:
        state = set_point(start_map_wizard_state(24), {"lat": 45.0, "lon": 39.0, "label": "Краснодар", "source": "test"})
        state["basemap"] = "basic"
        self.assertEqual(copy_command(state), "/map 45.0000 39.0000 +24 basemap=basic")


class TelegramMapRadiusCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_telegram_menu_callback_saved_selection_and_runner_keep_radius(self):
        import telegram_bot as bot
        import telegram_user_state
        from messenger.map_service import parse_map_input
        from gfs_core import GfsRun

        state = set_point(start_map_wizard_state(24),
                          {"lat": 55.75, "lon": 37.62, "label": "Москва", "source": "test"})
        context = SimpleNamespace(user_data={bot.PRODUCT_WIZARD_KEY: state})
        message = SimpleNamespace(reply_text=AsyncMock(), from_user=SimpleNamespace(id=41))
        query = SimpleNamespace(data="", message=message, answer=AsyncMock(), edit_message_text=AsyncMock())
        update = SimpleNamespace(callback_query=query, effective_user=message.from_user, effective_message=message)
        commands = []

        async def execute_tracked(message, product, city, request_text, runner, **kwargs):
            commands.append(request_text)
            return await runner()

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(telegram_user_state, "DEFAULT_DB_PATH", Path(tmp)/"preferences.sqlite3"), \
                patch.object(bot, "_prepare_wizard_forecast", new_callable=AsyncMock,
                             return_value=GfsRun("20261211", "00")) as forecast, \
                patch.object(bot, "_tracked_product", side_effect=execute_tracked), \
                patch.object(bot, "run_map_product", new_callable=AsyncMock, return_value=True) as runner:
            markup = bot.params_keyboard(state)
            rows = [[button for button in row if button.callback_data.startswith("wiz:map:radius:")]
                    for row in markup.inline_keyboard]
            offered = {int(button.callback_data.rsplit(":", 1)[1]) for row in rows for button in row}
            self.assertEqual(offered, {100, 250, 500, 750, 1000})
            self.assertTrue(all(len(row) <= 3 for row in rows))
            for radius in (100, 250, 500, 750, 1000):
                query.data = next(button.callback_data for row in bot.params_keyboard(context.user_data[bot.PRODUCT_WIZARD_KEY]).inline_keyboard
                                  for button in row if button.callback_data == f"wiz:map:radius:{radius}")
                await bot.product_wizard_callback(update, context)
                active = context.user_data[bot.PRODUCT_WIZARD_KEY]
                self.assertEqual(active["radius"], radius)
                saved = telegram_user_state.get_product_preference(41, "map")
                self.assertEqual(saved.params["radius"], radius)
                repeated = parse_map_input(copy_command(active).split(" ", 1)[1])
                self.assertEqual(repeated.radius_km, radius)
                latest_markup = query.edit_message_text.await_args.kwargs["reply_markup"]
                self.assertTrue(any(button.text == f"✓ {radius} км" for row in latest_markup.inline_keyboard for button in row))

            checked = forecast.await_count
            for value in ("1001", "nan", "invalid"):
                query.data = f"wiz:map:radius:{value}"
                await bot.product_wizard_callback(update, context)
                self.assertEqual(context.user_data[bot.PRODUCT_WIZARD_KEY]["radius"], 1000)
            self.assertEqual(forecast.await_count, checked)

            query.data = "wiz:run"
            await bot.product_wizard_callback(update, context)
            runner.assert_awaited_once()
            self.assertEqual(runner.await_args.args[2].radius_km, 1000)
            self.assertIn("radius=1000", commands[-1])


if __name__ == "__main__":
    unittest.main()
