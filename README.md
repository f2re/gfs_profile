# 🌦️ GFS Profile 0.25 + WeatherNext 3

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


Профессиональный multi-messenger бот и web/API для модельной продукции GFS 0.25° и WeatherNext 3. Один метеорологический слой обслуживает **Telegram, MAX и VK**: платформы различаются транспортом и native UI, но не расчётами, параметрами или результатами.

В меню и результатах используется короткая подпись **GFS data**. Для других
источников сохраняется их настоящее имя; фактические цикл, срок, время и единицы
указываются в результатах. Методики доступны отдельно от основных действий.

## Как читать результаты

На диаграммах расшифровка цвета и формы находится рядом с данными.
Облачность подписана отдельно по ярусам. Линия «Земля» показывает поверхность
модели. О значении ромбов, оттенков и единиц высоты читайте в
[легенде изображений](docs/FORECAST_READING.md#как-читать-изображения).

[Руководство по прогнозу](docs/FORECAST_READING.md) описывает единый для
Telegram, MAX и VK контракт. Явления подписаны по-русски. **Расчёт GFS** —
начало выбранного цикла, **прогноз на** — дата и время условий в UTC;
**+ч** отсчитывается от расчёта. Запрошенная точка и узел модели различаются.

На маршруте расчётное прибытие по расстоянию и заданной скорости показано
отдельно от ближайшего срока GFS. Осадки относятся к подписанному интервалу
до срока. **`*` после балла** означает неполные данные и оценку по доступным
полям; **`н/д`** — неизвестное значение. «Нет сигнала» не означает отсутствие
всех явлений. Эти правила общие для сообщений, изображений и справки `/help`.

## Продукция

| Продукт | Telegram | MAX | VK |
|---|:---:|:---:|:---:|
| 📈 `/profile` — вертикальный профиль GFS | ✅ | ✅ | ✅ |
| 🧾 `/aero` — Skew-T + годограф GFS | ✅ | ✅ | ✅ |
| 🟦 `/windgram` — срок × уровень GFS | ✅ | ✅ | ✅ |
| ☁️ `/cloudgram` — облака/осадки/риски GFS | ✅ | ✅ | ✅ |
| 🗺️ `/map` — PNG/серия/MP4 GFS | ✅ | ✅ | ✅ |
| ❄ `/icing` — региональные карты условий обледенения, PNG и пояснения | ✅ | ✅ | ✅ |
| 📊 `/meteogram` — модели/ансамбли, PNG/DOCX/PDF | ✅ | ✅ | ✅ |
| 🛰 `/wn3` — WeatherNext 3: point/meteogram/cloud/precip maps | ✅ | ✅ | ✅ |
| ✈️ `/route` — маршрутный разрез GFS PNG/CSV | ✅ | ✅ | ✅ |
| 🗺️ `/route_map` — карты и анимация погоды вдоль маршрута | ✅ | ✅ | ✅ |
| ⚙️ `/settings` | ✅ | ✅ | ✅ |
| 🕒 `/schedule` | ✅ | ✅ | ✅ |

Подробная итоговая матрица: [`docs/MESSENGER_PARITY.md`](docs/MESSENGER_PARITY.md). WeatherNext 3: [`docs/WEATHERNEXT3.md`](docs/WEATHERNEXT3.md).

## Единое меню

Telegram/MAX/VK используют общий каталог: четыре ряда по два продукта, смысловые
эмодзи, короткую шапку `🌦️ GFS data` и возврат «🏠 Меню». Персональный профиль
поддерживает быстрые сроки `+0,+3,+6,+12,+24,+48` и все сроки до `+384`.
Переход в другой продукт сбрасывает предыдущий выбор. Подробности обновления
и приёмки: [UI_MENU_ACCEPTANCE.md](docs/UI_MENU_ACCEPTANCE.md).
Доработка визуальных ориентиров и быстрых сценариев:
[MENU_ICONS_ACCEPTANCE_2026-11-19.md](docs/MENU_ICONS_ACCEPTANCE_2026-11-19.md).

Меню сроков GFS и карточки сохранённых профилей, аэрограмм, ветровых/облачных
разрезов и карт показывают проверенный цикл и абсолютное время действия UTC.
Доступность проверяется для выбранного срока либо конца диапазона. Свежая
карточка запускает показанный цикл; если при повторной проверке цикл изменился,
новые даты явно показываются перед расчётом.

## Архитектура

```text
Telegram polling ─┐
MAX webhook ──────┼→ normalized action
VK Callback API ──┘
                       ↓
               common router/use-case
                       ↓
       GFS services + WeatherNext 3 service
                       ↓
              CommonProductResult
                       ↓
           native platform gateway
```

Расчёты GFS, WeatherNext 3 provider/query logic, geocoder, выбор run, formatter, saved recipes и schedule snapshots не копируются между мессенджерами.

Production entrypoint:

```text
systemd → messenger_launcher.py
           ├─ Telegram polling
           ├─ FastAPI /webhooks/max
           ├─ FastAPI /webhooks/vk
           └─ web/API
```

Runtime остаётся single-process (`workers=1`), без Redis/Celery/внешней БД.

## Независимость платформ

```env
TELEGRAM_ENABLED=auto
MAX_ENABLED=auto
VK_ENABLED=auto
```

`auto` включает платформу при корректной конфигурации, `1` явно запрашивает её, `0` карантинирует только эту платформу.

Пример:

```text
Telegram ready
MAX      ready
VK       degraded
```

Telegram и MAX продолжают работать. `/ready` относится к общей runtime-инфраструктуре, а `/health` показывает `ready/degraded/off` по каждой платформе. Ошибка webhook/token/polling одного провайдера не должна выключать соседние.

## GFS/NOMADS

Нативные GFS-продукты используют subset, а не глобальный GRIB:

```text
NOMADS GRIB Filter
→ gfs.tHHz.pgrb2.0p25.fXXX
→ необходимые поля/уровни
→ bbox вокруг точки/маршрута
```

Перед выбором цикла проверяется публикация **максимального реально требуемого lead**. Если новый цикл содержит `f000`, но не содержит нужный `fXXX`, выбирается предыдущий опубликованный run.

Пользовательский результат показывает фактический run/cycle UTC, valid UTC, requested point и GFS grid point.

Метеорологические методы: [`docs/METEOROLOGICAL_METHODS.md`](docs/METEOROLOGICAL_METHODS.md).

## Карты условий обледенения

`/icing` открывает общий для Telegram/MAX/VK раздел без запроса города. Первый
продукт — **«Композит обледенения в облаках»**: адаптированный индекс SFIP 0–100
только там, где на одной высоте есть отрицательная температура, облачность
изобарического уровня и жидкая облачная вода. Контур отмечает совпадение
с Годске в таком же облачно-водном слое. Индекс не обозначает вероятность в %.
Все карты мощности/границ/числа слоёв по Годске также используют эту маску.
Загружаются TMP/SPFH/HGT/CLWMR/TCDC/ICMR/RWMR/VVEL; облачный лёд и дождевая
вода не смешиваются с облачной жидкостью. Подробные формулы и источники —
в [спецификации](docs/specs/ICING_MAPS_SPEC.md).

Район
по умолчанию — **12–85° в.д., 40,5–70,5° с.ш.**, срок +24 ч. Доступны вода
при T < 0 °C на уровне, сумма и максимум мощностей по Годске, границы и число
слоёв, максимум содержания переохлаждённых облачных капель по высоте и высота
этого максимума, запас воды в столбе и сравнение методов. В чат приходит карта
PNG; CSV не создаётся и не отправляется. Оригинал PNG доступен отдельной кнопкой.
«Как читать карту» объясняет выбранную величину и условные обозначения, содержит
ссылки на NOAA/NCEP, методику и Natural Earth.

До построения показывается фактически проверенный цикл GFS и срок действия:
например, «Данные GFS: 18.11.2026 00:00 UTC; прогноз +24 ч → 19.11.2026 00:00 UTC».
На кнопках сроков также указаны дата и время. Проверяется индекс именно нужного
срока; если нужен предыдущий доступный цикл, карточка показывает его до расчёта.

```text
/icing
/icing product=composite +24
/icing product=godske_sum +24 contours=10dam
/icing product=slw_level +12 level=850
/icing product=slwp +48
```

Через «📍 Пункт на карте» можно выбрать город, координаты или геолокацию: выбранная
точка отмечается небольшим оранжевым кружком, а координаты указаны под картой.
Плашки и выноски поверх расчётного поля нет. При неоднозначном названии
появляется выбор города. Точка сохраняется при смене продукта и срока; её можно
убрать. В прямой команде: `/icing product=slw_max +24 point=55.75,37.62`.
Пункт должен находиться внутри выбранного района; он не изменяет расчётное поле.

Результаты проверки карт, сценариев и времени:
[ICING_UX_ACCEPTANCE_2026-11-18.md](docs/ICING_UX_ACCEPTANCE_2026-11-18.md).
Выпуск облачного композита, новые формулы и приёмка 19 ноября:
[ICING_CLOUD_COMPOSITE_RELEASE_2026-11-19.md](docs/ICING_CLOUD_COMPOSITE_RELEASE_2026-11-19.md).
Уточнение района, компоновки и меню:
[ICING_FOCUSED_RELEASE_2026-11-18.md](docs/ICING_FOCUSED_RELEASE_2026-11-18.md).

Район задаётся `ICING_BBOX=12,85,40.5,70.5` или явным `bbox=west,east,south,north`.
По умолчанию охвачены Берлин — Новосибирск и южный берег Чёрного моря —
Кольский полуостров. Проекция и размер карты подстраиваются под район.
Действия меню обозначены значками; выбранные параметры — отметкой ✓.
Профильная точка при выборе района не меняется. Диагностика Годске использует
вариант M8D20 и Td над водой, восстановленную из SPFH. Высоты и мощность слоёв
на картах и в меню выражены в декаметрах: **1 дам = 10 м**. Изолинии — через
10/50 дам. Значения пересчитываются, исходные массивы GFS сохраняют свои единицы.
Старые команды `contours=100/500` совместимы; новые — `contours=10dam/50dam`.
Шаг изолиний не обозначает точность по высоте. WAFS, переохлаждённые осадки
и временные/маршрутные продукты обледенения в этот выпуск не входят.

Методика, меню, команды и ограничения:
[`docs/specs/ICING_MAPS_SPEC.md`](docs/specs/ICING_MAPS_SPEC.md).
Протокол численной, интерфейсной и визуальной проверки:
[`docs/ICING_ACCEPTANCE.md`](docs/ICING_ACCEPTANCE.md).

## WeatherNext 3 / BigQuery

`/wn3` использует WeatherNext 3 surface ensemble statistics из Google BigQuery Analytics Hub. Отдельный provider ищет последний **реально опубликованный** init с требуемым горизонтом и запрашивает только нужную точку/регион.

Реализованы:

```text
point forecast       T/Td, RH, wind, pressure, cloud, 3 precipitation products
meteogram            mean + p10/p25/p50/p75/p90
cloud maps           total + low/mid/high
precip maps          native / IMERG / experimental
combo                cloud + native precip
animation            H.264 MP4, GIF fallback
```

T/Td используют station head 0.05° при наличии; остальные surface fields — 0.1°. BigQuery `forecast.hours` начинается с +1 ч, поэтому WN3 map default — `+1…+48`.

Вертикальная продукция подключена через `/wn3 kind=profile|aero|windgram`: GCS Full Ensemble Zarr, 13 уровней 0.25°, только 00/06/12/18 UTC, без подмены BigQuery-полями. Подробно: [`docs/WEATHERNEXT3.md`](docs/WEATHERNEXT3.md).

## Defaults

```text
/profile     +24 ч
/aero        Skew-T, +24 ч
/windgram    ветер, +0…+120 ч, шаг 6 ч, до 500 гПа
/cloudgram   Подробно, +0…+72 ч, шаг 3 ч
/map         Анимация +0…+48 ч, шаг 3 ч, 17 кадров, radius 500 км, places
/icing       композит в облаках, +24 ч, заданный район
/meteogram   GFS, 5 суток, PNG
/wn3         point +24 ч; карты: +1…+48 ч, шаг 3 ч, radius 150 км
/route       +24 ч, 300 км/ч, simple, сетка 50 км
```

Явные параметры команды всегда имеют приоритет над saved defaults.

## Saved recipes и настройки

MAX/VK используют:

```env
MESSENGER_PREFERENCES_DB=.cache_gfs/messenger_preferences.sqlite3
```

Ключ состояния:

```text
platform + user_id
```

В SQLite хранятся active/recent locations, successful recipes и common schedules. `run/cycle`, callback/message ids и process-local wizard state не сохраняются.

Route endpoints записываются в историю, но **не заменяют active point**.

Telegram сохраняет совместимый native personal UX/storage, но все product results строятся теми же common services.

Документация: [`docs/MESSENGER_SETTINGS.md`](docs/MESSENGER_SETTINGS.md), [`docs/MESSENGER_SAVED_RECIPES.md`](docs/MESSENGER_SAVED_RECIPES.md).

## Расписания

Семь исходных продуктов и WN3 поддерживают автоматическую отправку; `run/cycle` выбирается заново. Telegram WN3 использует common scheduler; прежние GFS-расписания сохранены отдельно.

MAX/VK flow:

```text
/schedule
→ сохранённый успешный recipe
→ 1/2/3/7 дней или 1–30
→ местное время
→ IANA timezone точки
→ подтверждение
```

Snapshot не содержит старый `run/cycle`. Каждый запуск использует актуальный common service. Недоступный VK gateway помечает только VK schedule ошибкой и не блокирует MAX/Telegram.

Telegram сохраняет проверенный native scheduler UI; `/route` также поддержан через adapter к common route runner.

Подробно: [`docs/MESSENGER_SCHEDULES.md`](docs/MESSENGER_SCHEDULES.md).

## Shared runtime resources

Один process-wide pool ограничивает реальную нагрузку сервера:

```env
MAX_CONCURRENT_GFS=2
MAX_CONCURRENT_GEOCODE=2
MAX_CONCURRENT_METEOGRAM=2
MAX_CONCURRENT_WEATHERNEXT3=2
MAX_CONCURRENT_SCHEDULED=1
```

Например `MAX_CONCURRENT_GFS=2` означает суммарно два GFS-расчёта для Telegram+MAX+VK+web/API, а `MAX_CONCURRENT_WEATHERNEXT3=2` — суммарно два WN3 BigQuery/render job для всех мессенджеров.

## Установка

```bash
bash install_telegram_bot.sh
```

Базово нужны `TELEGRAM_BOT_TOKEN` и `DADATA_API_KEY`, если в `GEOCODER_PROVIDERS` включена DaData.

Неинтерактивно:

```bash
TELEGRAM_BOT_TOKEN='<BOT_TOKEN>' \
DADATA_API_KEY='<DADATA_API_KEY>' \
bash install_telegram_bot.sh --yes
```

### WeatherNext 3

После получения доступа к WeatherNext 3 Analytics Hub задайте linked dataset и ADC:

```env
WEATHERNEXT3_BIGQUERY_PROJECT=<project-with-linked-dataset>
WEATHERNEXT3_BIGQUERY_DATASET=<linked-dataset>
WEATHERNEXT3_BIGQUERY_BILLING_PROJECT=<billing-project-optional>
GOOGLE_APPLICATION_CREDENTIALS=/etc/gfs-profile/google-service-account.json
```

Зависимость `google-cloud-bigquery` устанавливается из `requirements.txt`. Секретный JSON credential в репозиторий не добавлять.

### MAX и VK

Пошагово, включая создание бота/сообщества и поля `.env`: [`docs/MESSENGER_REGISTRATION.md`](docs/MESSENGER_REGISTRATION.md).

После получения токенов:

```bash
sudo bash setup_messenger_bots.sh --max
sudo bash setup_messenger_bots.sh --vk
# или:
sudo bash setup_messenger_bots.sh --max --vk
```

Для MAX вручную нужны token + public HTTPS webhook URL. Для VK — community token + positive group id + public HTTPS Callback URL. Secrets генерируются локально; VK confirmation code получается через API.

Проверка:

```bash
curl -fsS http://127.0.0.1:8081/ready
curl -fsS http://127.0.0.1:8081/health
sudo bash setup_messenger_bots.sh --status
sudo systemctl status gfs-profile-bot.service
```

## Обновление и автоматический деплой

```bash
git fetch origin refs/heads/main:refs/remotes/origin/main
git checkout main
git pull --ff-only origin main
sudo bash deploy_telegram_bot.sh --yes
```

Deploy сохраняет:

```text
.env
.install-state
.venv/
.cache_gfs/
data/basemap/
```

Разработка ведётся в `telegram-bot`, production-обновления публикуются в `main`.
Установленный через `sudo bash install_auto_update.sh --yes` таймер опрашивает
`origin/main` и запускает тот же деплой. Legacy-таймер, следивший за
`telegram-bot`, переходит на `main` после получения нового скрипта и проверки,
что выпуск слит. Явно закреплённые тестовые ветки сохраняются.

После перезапуска проверяется `/ready`, затем обновляются команды Telegram/MAX
с проверкой чтением через API и регистрации webhook MAX/VK. Только завершённая
цепочка записывает успешный `source_rev`. При ошибке автообновлятор выполняет
откат; отключённые платформы не мешают работе включённых. `/start` после
обновления открывает новое меню, включая «Обледенение».

Состояние: `sudo bash install_auto_update.sh --status`.
Переход старой установки, ограничения и проверки описаны в [DEPLOY.md](DEPLOY.md).

Автообновление: [`docs/AUTO_UPDATE.md`](docs/AUTO_UPDATE.md).

## Карта `/map`

```text
/map Москва              сохранённый/default вариант
/map Москва +24          одна карта
/map Москва from=0 to=96 step=6 mode=gif
```

Длинная animation автоматически получает совместимый step, чтобы не превышать лимит кадров. MAX отправляет MP4 native video. VK использует native video upload с document fallback, если video API недоступен.

Подробно: [`docs/MESSENGER_MAP_SERVICE.md`](docs/MESSENGER_MAP_SERVICE.md).

## Метеограмма `/meteogram`

Детерминированные источники: GFS, ECMWF IFS/AIFS, ICON Global, GEM/GDPS. Ансамбли: GEFS, ECMWF ENS/AIFS ENS, ICON-EPS, GEPS и WeatherNext 3 statistics.

```text
/meteogram Москва source=gfs days=5
/meteogram Москва source=weathernext3 days=5
/meteogram Москва source=gfs days=5 format=pdf
/meteogram Москва ensemble=gefs days=10 format=docx
```

Open-Meteo не всегда сообщает исходный model cycle; бот в этом случае честно не указывает его, а не подставляет предполагаемый запуск. В разделе `/wn3` фактический WN3 init выводится явно.

## Маршрут `/route`

В ветке `feat/agent-product-rework` подготовлен кандидат общего `/route`/`/cloudgram`: ВНГО остаётся AGL, `нет` — потолка нет, `?`/`—` — неизвестно, `*` — неполное покрытие. В маршрутном CSV добавлен завершающий `ceiling_status` (`present`, `absent`, `unknown`), прежний `ceiling_m` сохранён. Расчёт и рендер выбираются общим сервисом независимо от порядка импортов. Статус — кандидат, до прохождения независимой приёмки и CI не релиз. См. [контракт маршрута](docs/ROUTE_RISK_CONTRACT.md) и [отчёт](docs/agent-work/PILOT-001/REPORT.md).

```text
/route Москва -> Санкт-Петербург +24 speed=300 step=50 mode=pro
```

Run выбирается по максимальному ETA lead, а не только по departure lead. `simple/pro` используют одинаковые данные и risk contract; различается presentation.

Подробно: [`docs/MESSENGER_ROUTE_SERVICE.md`](docs/MESSENGER_ROUTE_SERVICE.md).

## Документация

- [`docs/WEATHERNEXT3.md`](docs/WEATHERNEXT3.md) — BigQuery provider, продукты, env и ограничения WeatherNext 3.
- [`docs/MESSENGER_PARITY.md`](docs/MESSENGER_PARITY.md) — итоговый паритет Telegram/MAX/VK.
- [`docs/MESSENGER_RUNTIME.md`](docs/MESSENGER_RUNTIME.md) — production runtime и fault isolation.
- [`docs/MESSENGER_REGISTRATION.md`](docs/MESSENGER_REGISTRATION.md) — регистрация MAX/VK.
- [`docs/MESSENGER_SETTINGS.md`](docs/MESSENGER_SETTINGS.md) — locations/settings.
- [`docs/MESSENGER_SAVED_RECIPES.md`](docs/MESSENGER_SAVED_RECIPES.md) — recipes.
- [`docs/MESSENGER_SCHEDULES.md`](docs/MESSENGER_SCHEDULES.md) — schedules.
- [`docs/MESSENGER_MAP_SERVICE.md`](docs/MESSENGER_MAP_SERVICE.md) — `/map`.
- [`docs/MESSENGER_METEOGRAM_SERVICE.md`](docs/MESSENGER_METEOGRAM_SERVICE.md) — `/meteogram`.
- [`docs/MESSENGER_ROUTE_SERVICE.md`](docs/MESSENGER_ROUTE_SERVICE.md) — `/route`.
- [`docs/METEOROLOGICAL_METHODS.md`](docs/METEOROLOGICAL_METHODS.md) — поля, формулы, единицы и ограничения.
- [`TELEGRAM_BOT.md`](TELEGRAM_BOT.md), [`MAX_BOT.md`](MAX_BOT.md), [`VK_BOT.md`](VK_BOT.md) — платформенные инструкции.

## Проверка перед push/deploy

```bash
python -m unittest discover -s tests
python runtime_check.py
python -m gfs_core --lat 45.0355 --lon 38.9753 --lead 24
python -m gfs_core --lat 55.75 --lon 37.62 --lead 384
```

WN3 проверяется на fake BigQuery, настоящем локальном Zarr и рендерерах. Приёмка Google-проекта: `python weathernext3_check.py --live`; эта операция может тарифицироваться.

CI дополнительно выполняет live weather smoke.

## Важно

Все продукты являются модельными. Диагностические icing/CAT/hazard layers — модельные прокси. WeatherNext 3 — экспериментальная AI-система Google и не является официальным warning source. Продукция проекта не заменяет официальные METAR/TAF/SIGMET/GAMET, NOTAM и эксплуатационное решение специалиста/командира.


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

## Карты и анимация вдоль маршрута · PILOT-013

`/route_map` открывает общий сценарий Telegram, MAX и VK. Введите `Москва → Тула`, выберите слой и период. Из `/route` доступна кнопка **Карта и анимация**. По умолчанию **Осадки и АЯ** (`layer=hazards`) совмещает осадки, облачность, обледенение, условия грозы и зоны сильного ветра на одной карте. Пять отдельных слоёв доступны для подробного просмотра. Порог ветра задаётся в м/с; уровень обледенения — в гПа.

Прямой запрос `/route_map Москва -> Тула from=24 to=48 step=6 layer=all` возвращает обзор PNG, CSV, автономный HTML и ZIP с картами и анимациями. Для отдельного слоя видео доставляется прямо в чат. Все кадры используют один фактический цикл GFS и подписанные календарные сроки. `/status` и `/cancel` управляют фоновой задачей, повтор разделён на **Этот расчёт** и **Новый расчёт**.

Карта показывает широкий погодный обзор вокруг маршрута, стандартно 500 км. Настройка **Охват карты** и параметр `context=250|500|750|1000` управляют областью просмотра отдельно от **Коридора оценки**. Погодные поля и предыдущая ветровая зона видны во всей области; сводные значения относятся к коридору. Допустимый охват зависит от ограничения размера сетки. Время кадра относится ко всей карте. Подробные значения цветов, уровней, пропусков и порогов, методика, формат команд и ограничения приведены в [руководстве карт маршрута](docs/ROUTE_WEATHER_MAPS.md).

### Подходящие зоны и время первого сигнала

Точечная `/map Москва` открывает композит и анимацию с обзором **500 км**. В **Охвате карты** доступны 100, 250, 500, 750 и 1000 км; прежние запросы 50/100 км сохраняют свой размер. Для широкого обзора используйте `/map Москва from=0 to=48 step=3 mode=gif radius=750`. Кольца, подписи и значки разрежаются по размеру района; нативные ячейки опасных явлений остаются показаны. Слишком большая область отклоняется до скачивания, радиус не уменьшается молча.

Для маршрута: `/route_map Москва -> Тула from=24 to=48 step=3 layer=hazards context=750`. Штриховки показывают одновременно обледенение на выбранном уровне, условия грозы и достижение заданного порога ветра; цвет и рисунок каждого явления объяснены рядом с картой.

В сообщении появляется **первый сигнал по срокам прогноза**: для точки — в ближайшем узле GFS, для маршрута — в выбранном коридоре. Например, «нет на 11.12 06:00 → есть на 11.12 09:00 UTC». Если сигнал есть сразу, это подписано; при пропусках интервал начала не выдумывается. В маршрутном HTML таблица позволяет перейти к первому кадру с сигналом. Охват карты не расширяет область этой оценки. Сроки относятся к прогнозу GFS; перенос одной и той же зоны и время встречи с движущимся объектом не рассчитываются.

## 🧭 Направления подлёта

В Telegram и MAX отправьте `/approach Москва`. После выбора точки на карточке срока есть два варианта.

- **🧭 Открыть Mini App** открывает мобильную карту, разрез и матрицу. Меняйте сектор и высоту касанием. Через «Параметры» измените точку, срок, ограничения или критерии и нажмите «Сохранить и пересчитать». При обновлении бот [проверяет HTTPS и настраивает nginx](DEPLOY.md#mini-app) на домене вебхука. В Telegram кнопка доступна в личном чате. В MAX при первом подключении привяжите URL `https://<домен>/mini/approach/max` в кабинете партнёра.
- **🖼 Комплект +24 ч** сразу запускает расчёт на стандартный срок с проверкой всех 240 пар. В чат приходят три обзорных PNG и подробный четвёртый PNG при наличии подтверждённой цепочки для выбранной пары, а также CSV и ZIP. Кнопка работает без Mini App и даже при сохранённом `timed=off`. Для другого срока используйте обычные кнопки срока.

Отправьте `/approach Москва +24` или выберите город, координаты либо геолокацию и срок. Бот проверит сразу **12 направлений × 20 высот входа**. Столбец — ось сектора на внешней границе круга, строка — высота входа над модельным рельефом от 250 до 5000 м. В ходе расчёта высота и сектор могут меняться. Синий цвет означает связь до центра без срабатываний, янтарный — со средним сигналом, сливовый — разрыв по сетке, серый — нет оценки. Буква указывает ведущую причину.

В чате приходят три PNG — матрица, обзорная карта и 12 разрезов. Рамки связывают ячейки матрицы с примерами на карте и разрезах. В CSV приведены все 240 результатов с причинами и удалением. В ZIP есть автономный HTML с выбором каждой пары, слои облачности, обледенения и ВНГО, подробные таблицы и исходная статическая продукция. На метеокарте сохранена шкала оператора — зелёный означает сильный сигнал, жёлтый — средний, красный — отсутствие срабатываний при полных данных.

Настройки сохраняются через «⚙️ Дальность и критерии» и `/approach_settings`. Пример — `/approach_settings timed=on radius=300 speed=360 climb=5 descent=5 finish=0`. Срок задаёт время входа, скорость путевая в км/ч, набор и снижение в м/с. Параметры `sector=1 start=3000` выбирают подробный пример из всех 240 пар. Параметр `finish=2000` задаёт высоту в центре для всех пар. Ноль включает автовыбор. Для двух статических PNG и таблицы осей используйте `/approach_settings timed=off`. Шаг по дальности 10 км. Модельная связность не подтверждает возможность полёта. [Шкала, поля GFS и ограничения метода](docs/APPROACH.md).
