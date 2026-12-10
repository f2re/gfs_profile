# 🤖 Telegram-бот GFS + WeatherNext 3

## WeatherNext временно отключён

По умолчанию `WEATHERNEXT3_ENABLED=0` (отсутствующее или неизвестное значение также
означает отключение). Наличие старых Google credentials не включает источник.
WeatherNext не показывается в меню, справке, обычных и ансамблевых моделях Telegram,
MAX и VK. Старые команды, кнопки и прямые запросы не запускают расчёт. API WN3
не регистрируется; нет импорта его провайдеров, обработки кэша или задач WN3 при
старте службы. Обычные GFS-продукты и другие источники остаются доступны.

Сохранённые сценарии и расписания WN3 (включая `meteogram` с `source/source_id=wn3`)
скрыты и не исполняются. Записи, `.env`, `.venv` и кэш не удаляются. После обычного
обновления выполните `bash deploy_telegram_bot.sh`; одного `git pull` для копии в
`/opt/gfs_profile` недостаточно. Из старых сообщений кнопки нельзя убрать массово,
но нажатия блокируются; `/start` открывает чистое меню.

`requirements.txt` больше не устанавливает Google BigQuery, Zarr и obstore.
Ранее установленные пакеты могут оставаться на диске, но не импортируются этим
источником. Повторное включение — только администратором после получения доступа:
установить `requirements-weathernext3.txt`, настроить Google, явно задать
`WEATHERNEXT3_ENABLED=1` и перезапустить службу. Для текущей работы бота этого не нужно.


Telegram сохраняет native wizard/UI, но основные продукты используют messenger-neutral services — те же расчёты и результаты, что MAX/VK. WeatherNext 3 добавлен отдельным разделом поверх общего provider/service слоя.

Итоговый паритет: [`docs/MESSENGER_PARITY.md`](docs/MESSENGER_PARITY.md). WeatherNext 3: [`docs/WEATHERNEXT3.md`](docs/WEATHERNEXT3.md).

## Как читать прогноз

На PNG есть [подписи и шкалы](docs/FORECAST_READING.md#как-читать-изображения).
Высоты ярусов смотрите у названий строк. Условные знаки маршрута расшифрованы
над разрезом, пороги цветных ячеек — под таблицей.

[Общее руководство](docs/FORECAST_READING.md) одинаково для Telegram, MAX и VK;
краткое пояснение доступно в `/help`. Явления названы по-русски. «Расчёт GFS»
показывает цикл, «прогноз на» — дату и час условий UTC, а `+ч` — время от
расчёта. На маршруте прибытие по заданной скорости и срок данных GFS показаны
отдельно. `*` после балла отмечает неполную оценку, `н/д` — неизвестное
значение; пропуск не считается нулевым риском. Интервал осадков указан
отдельно от шага столбцов.

## Команды

```text
/start       главное меню
/help        краткая инструкция
/cancel      сброс текущего выбора
/cycle       последний цикл GFS
/status      доступность и кэш
/profile     вертикальный профиль GFS
/route       профиль по маршруту GFS
/aero        Skew-T log-P + годограф GFS
/windgram    срок × уровень GFS
/cloudgram   облака, осадки, видимость, риски GFS
/meteogram   модель/ансамбль, PNG/DOCX/PDF
/map         карта, серия, анимация GFS
/icing       региональные карты условий обледенения, PNG и пояснения
/wn3         WeatherNext 3: point/meteogram/cloud/precip maps
/schedule    автоматическая отправка
/settings    точки, параметры и recipes
/admin       скрытая административная команда
```

`/skewt` удалена: `/aero` всегда означает один согласованный Skew-T log-P.

## Common product layer

```text
/profile   → messenger/profile_service.py
/aero      → messenger/aero_service.py
/windgram  → messenger/windgram_service.py
/cloudgram → messenger/cloudgram_service.py
/map       → messenger/map_service.py
/icing     → messenger/icing_service.py
/meteogram → messenger/meteogram_service.py
/route     → messenger/route_service.py
/wn3       → messenger/weathernext3_service.py
```

Telegram handlers отвечают за native controls/status/media. GFS calculations, WeatherNext 3 BigQuery queries, actual run selection и result data не реализуются второй раз.

## WeatherNext 3 `/wn3`

Главное меню содержит кнопку `🛰 WeatherNext 3`. Если сохранена active point, раздел открывается сразу для неё; иначе бот запрашивает город, координаты или native Telegram location.

При входе раздел открывает карточку параметров point на +24 ч, без платного запроса до нажатия «Построить». Для карт default:

```text
WeatherNext 3 · combo
+1…+48 ч
step 3 ч
radius 150 км
animation MP4
```

Кнопки раздела:

```text
🌡 Прогноз +N ч
📊 Метеограмма
☁️ Облачность
☁️ Слои
🌧 WN3 native precip
🛰 IMERG precip
🧪 Experimental precip
🌦 Облака + осадки
период / step / radius / animation
```

Прямые команды:

```text
/wn3 Москва
/wn3 Москва +24
/wn3 Москва kind=clouds to=48 step=3 radius=150
/wn3 Москва kind=precip_imerg to=48 step=3
/wn3 Москва kind=combo to=72 step=6 radius=250
```

Во время BigQuery/render операции редактируется одно status message. Итог показывает фактический WN3 `Run ...Z`, valid UTC, requested point/grid и маркировку «модельный прогноз».

T/Td в point/meteogram используют station head 0.05° при наличии, остальные surface fields — 0.1°. Карты показывают выбранную статистику; число реально доступных членов BigQuery не сообщает. Метеограмма дополнительно использует p10/p25/p50/p75/p90.

Вертикальная WN3 подключена через GCS: `/wn3 Москва kind=profile +24`, `kind=aero`, `kind=windgram`. Обычные `/profile` и `/aero` остаются GFS.

## Персональное состояние

`/start` показывает стабильное меню, основную точку и до двух quick recipes.

Приоритет:

```text
явные параметры команды
→ текущий сохранённый выбор
→ последний успешный расчёт
→ default
```

Не сохраняются:

```text
run/cycle
GRIB file
geocoder candidates
message/progress ids
callback state
```

```env
TELEGRAM_PREFERENCES_DB=.cache_gfs/telegram_preferences.sqlite3
```

Route endpoints не заменяют active point.

## Defaults

```text
/profile     +24 ч
/aero        +24 ч, Skew-T
/windgram    wind, +0…+120, step 6, top 500 hPa
/cloudgram   Подробно, +0…+72, step 3
/map         MP4 +0…+48, step 3, radius 100, places
/icing       композит в облаках, +24, район ICING_BBOX
/meteogram   GFS, 5 суток, PNG
/wn3         point +24; карты: +1…+48, step 3, radius 150
/route       +24, 300 км/ч, simple, grid 50 км
```

## `/profile`

```text
/profile Москва +24
/profile 59.939 30.316 run=20260714/00 +12
```

CSV:

```text
p_hPa,Zg_m_MSL,T_C,Td_C,RH_pct,wind_from_deg,wind_speed_ms
```

T/Td — °C, Zg — MSL, ветер — направление «откуда» и м/с.

## `/aero`

Один Skew-T log-P + годограф. Включает CAPE/CIN, LCL, изотермы, облачные/icing/CAT model proxies. Фактический GFS run и valid UTC приходят из common service.

## `/windgram`

```text
/windgram Москва to=240 step=12 param=temp
```

Wind/temp/RH, горизонты до +384. Cycle проверяется по максимальному требуемому lead.

## `/cloudgram`

```text
/cloudgram Москва to=72 step=3 mode=pro
/cloudgram Москва to=120 step=6 mode=simple
```

UI: `Подробно/Кратко`. Hazard/thunder — модельная диагностика, не наблюдавшееся явление.

## `/map`

```text
/map Москва
/map Москва +24
/map Москва from=0 to=96 step=6 mode=gif
```

Default animation: +0…+48 ч, step 3, 17 кадров, radius 100 км. Для длинных диапазонов step автоматически приводится к лимиту кадров. Telegram отправляет silent H.264/MP4 с fallback при необходимости.

## `/icing`

Раздел «Обледенение» открывается из меню или командой `/icing`. Город не нужен:
используется `ICING_BBOX=12,85,40.5,70.5`: Берлин — Новосибирск, южный берег
Чёрного моря — Кольский полуостров. Точка профиля сохраняется. Общий router
обслуживает Telegram, MAX и VK; Telegram передаёт ему нормализованные события и
отправляет изображения/файлы.

Первый продукт — «❄️ Композит в облаках»: индекс SFIP 0–100 после проверки
T<0, изобарической TCDC>0 и жидкой воды ≥0,001 г/м³ на одной высоте.
Контур выделяет облачно-водные слои, где также выполнен Годске. Это индекс,
не вероятность в процентах. Все карты Годске используют пересечение с облаком
и водой, а водные продукты — ту же облачную маску. Пропуски и противоречия
входных полей отмечаются отдельно. Формулы и источники доступны в справке.

Основные группы: композит, вода на уровне, мощность по Годске, границы/число слоёв,
максимум содержания переохлаждённых облачных капель по высоте, высота максимума,
запас воды в столбе, сравнение методов.
Выбор сохраняет район и срок. Быстрые сроки +0/+3/+6/+12/+24/+48 и пагинация до
+384; уровень воды выбирается из 17 изобарических поверхностей 1000–300 гПа.
Высоты и мощности показаны в дам; изолинии — 10 или 50 дам. Поддерживаются
статус, отмена, просмотр карты и оригинал PNG. CSV не создаётся и не отправляется,
кнопка CSV убрана; старые кнопки открывают пояснение без численного файла.

В меню и карточке указаны фактический цикл GFS, заблаговременность и дата/час
действия UTC. На кнопке срока, например, `+24 · 19.11 00:00`. Перед показом
карточки проверяется `.idx` требуемого срока с полями обледенения. При переходе
к другому доступному циклу пользователь видит его до построения карты.
Кнопка «Как читать карту» открывает описание именно выбранного продукта, единиц,
условных обозначений и ссылки на источники. Большую часть PNG занимает карта:
водоёмы выделены голубым, города подписаны с учётом свободного места.

Действия имеют единые обозначения: «▶ Построить», «🕒 Срок»,
«📍 Пункт на карте», «ℹ Как читать карту», «⬇ PNG целиком», «← Назад».
Выбранный срок, уровень и шаг изолиний отмечены ✓. Действия располагаются
максимум по два в строке, короткий числовой выбор — максимум по три.
После отмены остаётся кнопка «Меню». Нативная клавиатура геолокации поддерживает
возврат к карте, удаление пункта и главное меню, включая прежние подписи кнопок.

«Пункт на карте» позволяет отметить запрошенный город или геопункт. Бот принимает
название, координаты либо native Telegram location; неоднозначный город выбирается
кнопкой. На карте остаётся только небольшой оранжевый кружок; координаты
перенесены в нижнюю строку, плашки поверх поля нет. Метка сохраняется при смене продукта/срока и повторе старой
кнопки после перезапуска. Можно убрать метку; точка вне района карты отклоняется
с понятным пояснением. В прямом запросе используется `point=широта,долгота`.

```text
/icing product=composite +24
/icing product=godske_sum +24 contours=10dam
/icing product=slw_level +12 level=850
/icing product=slwp +48
/icing product=agreement +24
```

Карта показывает модельные условия, не наблюдавшееся обледенение. Мощность
слоёв по Годске не является интенсивностью нарастания льда. WAFS и неготовые
продукты в меню не показываются. Описание формул, качества данных и ограничений:
[ICING_MAPS_SPEC.md](docs/specs/ICING_MAPS_SPEC.md).

## `/meteogram`

Wizard:

```text
точка → deterministic/ensemble → модель → период → PNG/DOCX/PDF → подтверждение
```

Доступны GFS, ECMWF IFS/AIFS, ICON, GEM, GEFS, ECMWF ENS/AIFS ENS, ICON-EPS, GEPS и WeatherNext 3 statistics. Разные ансамбли не смешиваются. Если upstream не сообщает model cycle, бот не выдумывает его. В `/wn3` WN3 init показывается явно.

## `/route`

В ветке `feat/agent-product-rework` подготовлен кандидат общего `/route`/`/cloudgram`: ВНГО остаётся AGL, `нет` — потолка нет, `?`/`—` — неизвестно, `*` — неполное покрытие. В маршрутном CSV добавлен завершающий `ceiling_status` (`present`, `absent`, `unknown`), прежний `ceiling_m` сохранён. Расчёт и рендер выбираются общим сервисом независимо от порядка импортов. Статус — кандидат, до прохождения независимой приёмки и CI не релиз. См. [контракт маршрута](docs/ROUTE_RISK_CONTRACT.md) и [отчёт](docs/agent-work/PILOT-001/REPORT.md).

```text
/route Москва -> Санкт-Петербург +24 speed=300 step=50 mode=pro
```

Run выбирается по max ETA lead. Result — PNG+CSV. `simple/pro` используют одинаковые данные/risk contract.

## Recipes

Successful result создаёт recipe `point + params`; `run/cycle` исключены. Действия адресуют конкретный recipe id, поэтому несколько вариантов одной карты/продукта не конфликтуют.

`/settings` позволяет выбирать active point, повторять/закреплять/удалять recipes и очищать персональные данные.

WN3 сохраняет owner-bound карточки, сценарии и расписания в общем SQLite. В native настройках/расписаниях есть переходы в WN3.

## Расписания

Telegram сохраняет native scheduler и storage:

```env
TELEGRAM_SCHEDULE_FILE=.cache_gfs/telegram_schedules.json
```

Доступны семь исходных продуктов и WN3; автоматическая WN3-отправка требует общего production runtime.

Route добавлен adapter-ом `telegram_schedule_route_compat.py`: native route wizard формирует immutable schedule spec, а automatic execution вызывает common route runner. Метеорологическая логика не копируется.

Scheduled snapshot не хранит `run/cycle`, не обновляет active point/preferences и при каждом запуске использует актуальные model data.

Подробно: [`docs/MESSENGER_SCHEDULES.md`](docs/MESSENGER_SCHEDULES.md).

## Platform isolation

```env
TELEGRAM_ENABLED=auto
```

Если Telegram polling/token сломан, FastAPI runtime остаётся доступен MAX/VK/web. `/health` показывает Telegram как `degraded`; соседние платформы продолжают работу.

Аварийно можно отключить только Telegram:

```env
TELEGRAM_ENABLED=0
```

## Production runtime

Systemd запускает:

```text
messenger_launcher.py
```

Общие process-wide limits:

```env
MAX_CONCURRENT_GFS=2
MAX_CONCURRENT_GEOCODE=2
MAX_CONCURRENT_METEOGRAM=2
MAX_CONCURRENT_WEATHERNEXT3=2
MAX_CONCURRENT_SCHEDULED=1
```

## WeatherNext 3 config

```env
WEATHERNEXT3_BIGQUERY_PROJECT=<project-with-linked-dataset>
WEATHERNEXT3_BIGQUERY_DATASET=<linked-dataset>
WEATHERNEXT3_BIGQUERY_BILLING_PROJECT=
WEATHERNEXT3_BQ_MAX_BYTES_BILLED=1000000000
WEATHERNEXT3_CACHE_TTL=1800
GOOGLE_APPLICATION_CREDENTIALS=/path/outside/repo/credentials.json
```

Подробно: [`docs/WEATHERNEXT3.md`](docs/WEATHERNEXT3.md).

## Deploy

```bash
git fetch origin refs/heads/main:refs/remotes/origin/main
git checkout main
git pull --ff-only origin main
python -m unittest discover -s tests
python runtime_check.py
sudo bash deploy_telegram_bot.sh --yes
```

MAX/VK регистрация: [`docs/MESSENGER_REGISTRATION.md`](docs/MESSENGER_REGISTRATION.md).

Production-таймер следит за `main`; рабочая ветка разработки — `telegram-bot`.
Обновление старых таймеров и критерии полного деплоя: [DEPLOY.md](DEPLOY.md).
Команды Telegram, включая `/icing`, синхронизируются автоматически после
готовности runtime, затем проверяются через Bot API. Ошибка этого этапа
останавливает выпуск и не записывает успешный `source_rev`.
Новый `/start` показывает актуальные кнопки. Старые inline-сообщения в истории
чата не переписываются автоматически.

## Подписи и методики

Главное меню и выбор продукции для расписания берут названия, эмодзи и порядок
из общего каталога. Основные продукты занимают четыре парных ряда. В строке —
до двух действий либо трёх коротких числовых вариантов; длинные подписи сценариев
получают всю строку. «🏠 Меню» и открытие нового продукта сбрасывают
предыдущий мастер. Полный обход и исправленные переходы:
[UI_MENU_ACCEPTANCE.md](docs/UI_MENU_ACCEPTANCE.md).

Возвращённые визуальные ориентиры, компактное меню и приёмка быстрых сценариев:
[MENU_ICONS_ACCEPTANCE_2026-11-19.md](docs/MENU_ICONS_ACCEPTANCE_2026-11-19.md).

Основная маркировка — `GFS data`. Результаты сохраняют фактические run/valid UTC,
срок, координаты и единицы. Другие модели подписываются своим именем. Повторяющиеся
оговорки убраны из меню и графиков; определения диагностик, их применимость и
ограничения описаны в [методиках](docs/METEOROLOGICAL_METHODS.md). Для обледенения
предусмотрена отдельная кнопка «Как читать карту» с пояснением выбранного продукта.

Выбор срока и сохранённые карточки GFS показывают цикл исходных данных и
абсолютное время действия UTC. Проверяется нужный срок, для диапазона — конечный.
При обновлении цикла перед запуском показываются новые даты. Отмена или переход
к другому продукту во время проверки прекращают старый запуск.


## WN3 RC: расширение 8 сентября 2026

Общий сценарий Telegram/MAX/VK: owner-bound кнопки после перезапуска, пагинация +1…+360, статус/отмена, защита от двойного запуска, сценарии/повтор/расписания. BigQuery: точка, метеограмма PNG/DOCX/PDF, облачность по времени, три варианта осадков, карты/MP4/GIF/CSV, T2, p90−p10, ветер 100 м и радиация. GCS: profile/aero/windgram на 13 уровнях, средний профиль или member=0..63.

Точные команды, подключение и ограничения: [WEATHERNEXT3.md](docs/WEATHERNEXT3.md). Google live-доступ и production-доставка не проверены этим RC. Маршрут WN3 и вероятности событий не заявляются реализованными.

Для GCS-профиля, аэродиаграммы и ветровой матрицы WN3 требуется Python 3.11+. Python 3.10 поддерживает GFS и поверхностную WN3 через BigQuery; неподдерживаемые зависимости Zarr на нём не устанавливаются.


## WN3: два вида метеограммы (RC2)

В обычном выборе моделей доступен **WeatherNext 3 · средний прогноз**,
в ансамблевом — среднее и квантили. В `/wn3` это отдельные кнопки
«Метеограмма» (`kind=meteogram`) и «Ансамбль / разброс» (`kind=ensemble`).
Это два представления одного ансамбля, не отдельная детерминированная модель.
Старый `source=weathernext3` сохранён; среднее доступно как `source=weathernext3_mean`.
Общий сценарий работает в Telegram, MAX и VK, включая PNG/DOCX/PDF/CSV.
Подробности и ограничения: [WeatherNext 3](docs/WEATHERNEXT3.md).

## Кандидат: единый высотный контракт

В `feat/agent-product-rework` нативные GFS /profile, /aero, /windgram и /route используют HGT/PRES поверхности из того же GRIB subset. Уровни с p > Ps или Zg < Zg поверхности исключаются; соседний уровень не подставляется. В /windgram «×» — под модельным рельефом, «—» — нет данных. В route CSV добавлены статус уровня, Zg над модельным рельефом (гп.м), Zg и давление поверхности; пропуски не превращаются в нулевой диагностический балл. В profile CSV добавлены координаты поверхности и относительная геопотенциальная высота; старые числовые колонки сохранены. Относительная Zg не является геометрическим клиренсом над фактическим рельефом. При отсутствии HGT/PRES продукт завершается понятной ошибкой. Действующие команды и меню не меняются, общий service используется во всех мессенджерах. Низковысотный portrait/detail — только исследовательский образец, не зарегистрированная команда. WN3 не получает подставную поверхность GFS. Карты обледенения сохраняют собственную ранее реализованную маску до отдельной унификации. Независимая приёмка критического изменения остаётся обязательной; это не production-релиз.

[ADR и протокол](docs/agent-work/PILOT-005/ADR.md).

### Маршрут: native-mobile v1 (кандидат)

`/route` — нативный слой 0–4000 гп.м над модельным рельефом + приземные поля. Simple: портретный лист ветер/диагностические дорожки/приземная таблица; pro: полный 0–4 км, увеличение 0–2 км и T/Td/RH. Не более 5 точек на листе; длинные маршруты — обзор и ZIP всех листов, полный CSV. Режимы используют одинаковые данные и риски; R относится к 0–4 км + surface. Верхний pressure-контекст до 300 гПа нужен для высоких гор, не расширяет область R/рисунка. Подробнее: [визуальный контракт](docs/ROUTE_PROFILE_VISUAL_REQUIREMENTS.md). Временной высотный портрет — эксперимент, команды не изменены. Production не затронут.
