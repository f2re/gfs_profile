"""Operator settings for radial GFS sections, shared by all messengers."""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass, replace
import json
import math
import os
from pathlib import Path
import sqlite3

HAZARDS = {
    "cb": "Cb", "showers": "ливень", "turbulence": "болтанка", "thunder": "гроза",
    "severe": "ОЯП", "icing": "обледенение", "fog": "туман", "mist": "дымка",
    "blizzard": "метель",
}
# "severe" combines surface gust, precipitation rate and freezing rain.
# Its flag has no information on the vertical extent of the hazard.
SURFACE_HAZARDS = ("severe", "fog", "mist", "blizzard")
SURFACE_ONLY = frozenset(("ceiling", *SURFACE_HAZARDS))

# Low and high boundary in physical units. Both boundaries belong to yellow.
LIMITS = {
    "head": ("встречный", "м/с", 0, 150),
    "cross": ("боковой", "м/с", 0, 150),
    "ceiling": ("ВНГО", "м", 0, 5000),
    "temp": ("холод", "°C", -100, 60),
}


@dataclass(frozen=True)
class Settings:
    radius: int = 300
    height: int = 1000
    head: tuple[float, float] = (10, 15)
    cross: tuple[float, float] = (4, 7)
    ceiling: tuple[float, float] = (200, 400)
    temp: tuple[float, float] = (-35, -25)
    disabled: tuple[str, ...] = ()

    speed: int = 360
    climb: float = 5
    descent: float = 5
    sector: int = 0
    start: int = 0
    finish: int = 0
    timed: bool = True

    def aloft(self) -> Settings:
        """The height grid ends above ground, even at the centre of the map."""
        return replace(self, disabled=tuple(sorted(SURFACE_ONLY.union(self.disabled))))

    def edit(self, argument: str) -> Settings:
        if argument.strip().lower() in {"reset", "сброс"}:
            return Settings()
        values = asdict(self)
        disabled = set(self.disabled)
        for token in argument.lower().replace("−", "-").split():
            key, sep, value = token.partition("=")
            if not sep or not value:
                raise ValueError("Пример команды /approach_settings radius=300 head=10:15")
            if key == "timed":
                if value not in ("on", "off"):
                    raise ValueError("Используйте timed=on или timed=off.")
                values[key] = value == "on"
            elif key in ("speed", "sector", "start", "finish"):
                if not value.isdecimal() or len(value) > 4:
                    raise ValueError(f"Параметр {key} задаётся целым числом.")
                n = int(value)
                if key == "speed" and not 100 <= n <= 1000:
                    raise ValueError("Путевая скорость 100…1000 км/ч.")
                if key == "sector" and not 0 <= n <= 12:
                    raise ValueError("Сектор 1…12 или 0 для автоматического выбора.")
                if key in ("start", "finish") and (n > 5000 or n % 250):
                    raise ValueError("Высота 250…5000 м через 250 м, 0 для автоматического выбора.")
                values[key] = n
            elif key in ("climb", "descent"):
                try:
                    rate = float(value.replace(",", "."))
                    if not 0 <= rate <= 50:
                        raise ValueError
                except ValueError:
                    raise ValueError("Набор и снижение 0…50 м/с.") from None
                values[key] = rate
            elif key == "height":
                if not value.isdecimal() or len(value) > 4 or int(value) not in (10, *range(250, 5001, 250)):
                    raise ValueError("Высота карты — 10 м или 250…5000 м с шагом 250 м.")
                values[key] = int(value)
            elif key == "radius":
                if not value.isdecimal() or len(value) > 3 or not 50 <= int(value) <= 500 or int(value) % 10:
                    raise ValueError("Радиус от 50 до 500 км с шагом 10 км.")
                values[key] = int(value)
            elif key in HAZARDS or key in LIMITS:
                if value in ("off", "выкл"):
                    disabled.add(key)
                    continue
                disabled.discard(key)
                if value in ("on", "вкл"):
                    continue
                if key not in LIMITS:
                    raise ValueError(f"Для {key} допустимы on и off.")
                label, unit, low, high = LIMITS[key]
                try:
                    a, b = map(float, value.replace(",", ".").split(":"))
                    if not low <= a < b <= high or not all(map(math.isfinite, (a, b))):
                        raise ValueError
                except ValueError:
                    raise ValueError(f"{label} • укажите две границы по возрастанию в пределах "
                                     f"{low}…{high} {unit} через знак «:».") from None
                values[key] = a, b
            else:
                raise ValueError("Неизвестный параметр. Список доступен в /approach_settings")
        if disabled.issuperset(LIMITS.keys() | HAZARDS.keys()):
            raise ValueError("Оставьте включённым хотя бы одно условие.")
        return Settings(**{**values, "disabled": tuple(sorted(disabled))})

    def parameters(self) -> str:
        result = [f"radius={self.radius}", f"height={self.height}"]
        result.extend([f"timed={'on' if self.timed else 'off'}", f"speed={self.speed}",
                       f"climb={self.climb}", f"descent={self.descent}", f"sector={self.sector}",
                       f"start={self.start}", f"finish={self.finish}"])
        for key in LIMITS:
            a, b = getattr(self, key)
            result.append(f"{key}={a:g}:{b:g}")
        result.extend(f"{key}=off" for key in self.disabled)
        return " ".join(result)


def operator_settings(platform, user_id, argument="") -> Settings:
    path = Path(os.getenv("MESSENGER_PREFERENCES_DB", ".cache_gfs/messenger_preferences.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    identity = (str(platform), str(user_id))
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS approach_settings (
            platform TEXT NOT NULL, user_id TEXT NOT NULL, prefs TEXT NOT NULL,
            PRIMARY KEY(platform, user_id))""")
        if argument:
            db.execute("BEGIN IMMEDIATE")
        record = db.execute("SELECT prefs FROM approach_settings WHERE platform=? AND user_id=?",
                            identity).fetchone()
        prefs = Settings()
        if record:
            stored = json.loads(record[0])
            prefs = Settings(**{k: tuple(v) if isinstance(v, list) else v for k, v in stored.items()})
        if argument:
            prefs = prefs.edit(argument)
            db.execute("INSERT OR REPLACE INTO approach_settings VALUES (?, ?, ?)",
                       (*identity, json.dumps(asdict(prefs), allow_nan=False)))
        return prefs


def settings_text(platform, user_id, argument="") -> str:
    try:
        prefs = operator_settings(platform, user_id, argument.strip())
    except ValueError as exc:
        return f"Изменения не сохранены. {exc}"
    except (OSError, sqlite3.Error):
        return "Настройки сейчас недоступны. Повторите попытку позже."
    lines = ["🧭 Направления подлёта" + (" • сохранено" if argument.strip() else ""),
             f"Радиус {prefs.radius} км • карта {prefs.height} м над землёй",
             "Срез карты • height=10 или 250…5000 с шагом 250 м",
             f"⏱ Все 12 секторов × 20 высот входа • timed={'on' if prefs.timed else 'off'}",
             f"Путевая speed={prefs.speed} км/ч • набор climb={prefs.climb:g} и снижение descent={prefs.descent:g} м/с",
             f"Открыть в HTML • сектор sector={prefs.sector}, вход start={prefs.start} м",
             f"Высота у центра для всей матрицы • finish={prefs.finish} м над землёй",
             "0 в секторе и высотах — автоматический выбор. Выбранный срок задаёт время входа.",
             "ВНГО, туман, дымка и метель влияют только на приземный срез.",
             "🟡 Диапазоны с границами включительно"]
    for key, (label, unit, _, _) in LIMITS.items():
        a, b = getattr(prefs, key)
        lines.append(f"{label.capitalize()} {key}={a:g}:{b:g} {unit}" +
                     (" • выкл" if key in prefs.disabled else ""))
    lines.append("🟢 Выше диапазона ветра, ниже ВНГО или температуры, либо есть сигнал явления.")
    lines.extend(f"{label} {key}={'off' if key in prefs.disabled else 'on'}" for key, label in HAZARDS.items())
    lines.extend(["🔴 Все включённые условия ниже порога срабатывания. Серый • неполные данные.",
                  "", "Изменить один или несколько параметров",
                  "/approach_settings radius=200 height=750 cross=5:8",
                  "/approach_settings speed=300 climb=4 descent=3 sector=2 start=3000 finish=2000",
                  "Для любого условия доступны on и off.",
                  "Вернуть исходные значения /approach_settings reset"])
    return "\n".join(lines)
