# Deploy GFS Profile: Telegram + MAX + VK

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


Разработка ведётся в `telegram-bot`, production получает проверенные изменения
из `main`. Установленное приложение работает из `/opt/gfs_profile` одним
systemd-процессом:

```text
systemd
  ↓
messenger_launcher.py
  ├─ Telegram long polling
  ├─ MAX  POST /webhooks/max
  ├─ VK   POST /webhooks/vk
  └─ web/API
```

`MESSENGER_RUNTIME_ENABLED=1` — штатный production mode. `0` оставлен как аварийный Telegram-only fallback без смены systemd unit.

Пошаговое создание ботов и получение token/group id: [`docs/MESSENGER_REGISTRATION.md`](docs/MESSENGER_REGISTRATION.md).

## Базовая установка

```bash
bash install_telegram_bot.sh
```

Telegram и web/API могут работать без MAX/VK token.

## Первичная настройка MAX/VK

После базовой установки и настройки публичного HTTPS reverse proxy используйте мастер:

```bash
sudo bash setup_messenger_bots.sh --max
sudo bash setup_messenger_bots.sh --vk
sudo bash setup_messenger_bots.sh --max --vk
```

Мастер требует минимальный набор:

```text
MAX: MAX_BOT_TOKEN + MAX_WEBHOOK_URL
VK:  VK_BOT_TOKEN + VK_GROUP_ID + VK_CALLBACK_URL
```

Он автоматически:

```text
генерирует MAX_WEBHOOK_SECRET
генерирует VK_CALLBACK_SECRET
получает VK_CONFIRMATION_CODE через VK API
проверяет env
запускает штатный deploy
ждёт /ready
регистрирует MAX subscription и VK Callback API server
проверяет фактическую регистрацию
```

Status без изменений:

```bash
sudo bash setup_messenger_bots.sh --status
```

## Ручное обновление

```bash
cd ~/gfs_profile
git fetch origin refs/heads/main:refs/remotes/origin/main
git checkout main
git pull --ff-only origin main
sudo bash deploy_telegram_bot.sh --yes
```

Deploy автоматически мигрирует старый unit `telegram_bot.py` на `messenger_launcher.py`.

## Раздел карт обледенения

Выпуск в `main` включает `/icing` для Telegram, MAX и VK в
общем runtime. Новые токены и дополнительные процессы не нужны. Подложка
используется локально, Cartopy не требуется. Для изменения района добавьте в
сохраняемый `.env`:

```env
ICING_BBOX=12,85,40.5,70.5
```

Порядок границ: west,east,south,north. По умолчанию охвачены Берлин — Новосибирск,
южный берег Чёрного моря — Кольский полуостров (12–85° в.д., 40,5–70,5° с.ш.).
Поддерживаются непересекающие линию смены дат районы северного
полушария до 85° с.ш.; некорректный район отклоняется до загрузки данных.
Область не связана с активной точкой пользовательского профиля.

Прежнее шаблонное значение `ICING_BBOX=-15,100,34,80` автоматически трактуется
как новый район по умолчанию: править сохранённый `.env` при обновлении не нужно.
Другие пользовательские значения не меняются. Явный `bbox=-15,100,34,80` в команде
и район в прежней callback-кнопке сохраняют широкий охват. Файлы окружения
при этой совместимости не переписываются.

GRIB размещается в `GFS_CACHE_DIR`, изображения PNG — в его подкаталоге `icing`.
В версии `gfs_cloud_composite_v2` требуется восемь атмосферных полей,
включая TCDC на уровнях, ICMR, RWMR и VVEL. Ключ `icing_raw_v2` гарантирует,
что четырёхполевой кэш прежней версии не будет принят за новый набор.
Старые файлы не удаляются при установке; первая новая карта получает полный
региональный набор через штатный NOMADS Filter. Новых переменных окружения
или зависимостей нет. Номера прежних product callback сохранены, композит
добавлен в конец кодов, а в новом меню показан первым.
Стандартный deploy сохраняет `.env`, `.venv`, `.install-state` и `.cache_gfs`.
Секреты MAX/VK и WeatherNext этой функцией не меняются. Подготовьте локальную
подложку штатным `prepare_basemap_cache.py`; рендер карт не загружает тайлы.
Для голубой заливки морей нужен локальный слой Natural Earth `ocean`, включённый
в обязательную проверку подложки. Обычный deploy проверяет состав слоёв и
докачивает отсутствующий слой океана. Для изолированного сервера подготовьте
полный каталог подложки заранее и перенесите его вместе с остальными слоями.

После обновления проверьте `/start` → «Обледенение», затем `/icing`, выбор
продукта и срока, карту с фактическими датами, «Как читать карту», оригинал PNG,
`/status` и `/cancel` в каждой включённой платформе. CSV в чат не отправляется.
Прямой контрольный запрос: `/icing product=composite +24`;
облачные слои Годске: `/icing product=godske_sum +24 contours=10dam`.
На изображении должны быть фактические run/valid UTC, единицы и маркировка
«модель GFS». Научная методика и границы выпуска:
[ICING_MAPS_SPEC.md](docs/specs/ICING_MAPS_SPEC.md).

## Production deploy sequence

```text
1. deploy lock
2. сохранить .env/.cache_gfs/.venv/.install-state
3. checkout → /opt/gfs_profile
4. Python dependencies
5. unit tests
6. runtime_check.py
7. messenger_config_check.py
8. DaData preflight
9. systemd unit
10. restart
11. /ready: корректный ответ и готовность всех включённых платформ
12. команды Telegram/MAX и проверка сохранённого списка
13. MAX/VK webhook registration
14. .install-state
```

Webhook регистрируется только после `/ready`.

## Runtime env

```env
MESSENGER_RUNTIME_ENABLED=1
MESSENGER_RUNTIME_HOST=127.0.0.1
MESSENGER_RUNTIME_PORT=8081
MESSENGER_RUNTIME_LOG_LEVEL=info
MESSENGER_RUNTIME_ACCESS_LOG=0

MAX_BOT_TOKEN=
MAX_WEBHOOK_URL=
MAX_WEBHOOK_SECRET=

VK_BOT_TOKEN=
VK_GROUP_ID=
VK_CALLBACK_URL=
VK_CALLBACK_SECRET=
VK_CONFIRMATION_CODE=
VK_API_VERSION=5.199
```

Примеры публичных URL:

```text
https://bot.example.ru/webhooks/max
https://bot.example.ru/webhooks/vk
```

Не записывайте example URL в `.env`, если соответствующая платформа не настраивается.

## Ручная подготовка secrets/code

Если `.env` заполнен вручную минимальными platform-реквизитами:

```bash
cd /opt/gfs_profile
sudo .venv/bin/python prepare_messenger_config.py --env-file .env
```

После этого:

```bash
sudo bash deploy_telegram_bot.sh --yes
```

## Health/readiness

```bash
curl -fsS http://127.0.0.1:8081/health
curl -fsS http://127.0.0.1:8081/ready
```

`/health` показывает платформы/common products/resource limits без secrets. `/ready` возвращает 200 только после полного запуска Telegram application/runtime.

## Общие лимиты

```env
MAX_CONCURRENT_GFS=2
MAX_CONCURRENT_GEOCODE=2
MAX_CONCURRENT_METEOGRAM=2
```

Лимиты process-wide: Telegram/MAX/VK/web делят одни permits. Redis/Celery не используются.

## Регистрация и status

Штатный deploy после `/ready` вызывает:

```bash
python register_messenger_webhooks.py
```

Проверка без изменения provider state:

```bash
cd /opt/gfs_profile
set -a
source .env
set +a
.venv/bin/python register_messenger_webhooks.py --status
```

Отдельно:

```bash
.venv/bin/python register_messenger_webhooks.py --max --status
.venv/bin/python register_messenger_webhooks.py --vk --status
```

Status проверяет не только локальный runtime:

- MAX — наличие subscription для точного URL и update types;
- VK — confirmation code, точный Callback server URL, `message_new` и `message_event`.

## Public HTTPS

Внутренний uvicorn обычно слушает:

```text
127.0.0.1:8081
```

По умолчанию Nginx/HAProxy публикует `/webhooks/max` и `/webhooks/vk` через HTTPS с доверенным сертификатом. Пример есть в `docs/MESSENGER_REGISTRATION.md`.

## Mini App

Приложение работает в общем `messenger_runtime` с одним worker. При установке, штатном deploy и автообновлении из `main` проверка идёт после локального `/ready` перед регистрацией меню и вебхуков. Комплект PNG доступен независимо. Отдельный сервис и сборщик JavaScript не требуются. При `--no-start`, `--no-restart` и отключённом runtime публикация пропускается.

### Уже настроен HTTPS вебхука

Для стандартной установки достаточно существующего `MAX_WEBHOOK_URL=https://bot.example.ru/webhooks/max`. Если он пуст, используется домен `VK_CALLBACK_URL`. Из адреса берётся только имя хоста. Имеющийся публичный маршрут проверяется первым. При успехе конфигурация nginx остаётся без изменений. В Telegram кнопка открывает `https://bot.example.ru/mini/approach/telegram` в личном чате.

В MAX один раз укажите в [кабинете партнёра](https://dev.max.ru/docs/webapps/introduction/) ссылку `https://bot.example.ru/mini/approach/max` для этого бота. При неизменном домене повторная привязка не требуется. Бот получает имя через [GET /me](https://dev.max.ru/docs-api/methods/GET/me/). Имя подтверждает идентичность бота, статус привязки проверяется в кабинете. При отклонении клавиатуры с open_app с HTTP 400 отправка повторяется один раз без этой кнопки, с сохранением выбора сроков и комплекта PNG.

### Установка без вебхука или на другом домене

Нужны DNS, порт 443 и доверенный сертификат. Укажите `APPROACH_MINI_URL` для Telegram без MAX/VK или для отдельного домена. Явное значение приоритетнее домена вебхука. Можно передать эти переменные при установке или записать в `/opt/gfs_profile/.env` и выполнить штатный deploy.

```dotenv
MESSENGER_RUNTIME_ENABLED=1
APPROACH_MINI_MODE=auto
APPROACH_MINI_URL=https://weather.example.org/mini/approach
# Необязательно, если MAX возвращает username
MAX_MINI_BOT_USERNAME=
```

| Режим | Поведение |
| --- | --- |
| `auto` по умолчанию | Проверяет HTTPS. При необходимости настраивает nginx. Без домена остаётся выдача PNG. При временной ошибке HTTPS сохраняет рабочий бот и помечает Mini App как ожидающее проверки |
| `external` | Проверяет существующий маршрут внешнего прокси без правок nginx |
| `required` | Требует успешной публикации HTTPS и определения имени включённого MAX для подтверждения deploy. При неудаче штатный автообновлятор запускает откат |
| `off` | Отключает страницы и кнопки. Правила прокси остаются в конфигурации |

### Как проверяется nginx

Для каждой включённой платформы проверяются локальная и публичная страницы, идентификатор экземпляра runtime и ответ HTTP 401 на POST без подписи. Публичная проверка использует системное хранилище доверенных сертификатов, не следует за редиректами. Серверу нужен доступ к своему публичному имени по HTTPS. Секреты и initData для этой проверки не нужны.

Если прокси отсутствует, сценарий ищет в выводе `nginx -T` единственный активный блок HTTPS под `/etc/nginx` с точным именем хоста и `listen 443 ssl`. Он добавляет только блок с метками GFS. Для стандартной установки с отдельным сертификатом `/etc/letsencrypt/live/<домен>/{fullchain.pem,privkey.pem}` и без такого блока возможен отдельный файл `/etc/nginx/conf.d/gfs-mini-<домен>.conf` с маршрутами Mini App и указанными для того же хоста стандартными вебхуками. Установка отсутствующего пакета nginx через apt допускается при наличии этого сертификата и свободных портах 80 и 443. При чистой установке `--skip-apt` запрещает установку пакета. Выпуск сертификатов, регистрация домена и изменение DNS не выполняются.

Перед правкой сохраняется копия в `/etc/nginx/gfs-backups/`. После атомарной замены следуют `nginx -t`, `systemctl reload nginx` и повторная проверка HTTPS. При ошибке оригинал восстанавливается, новый файл удаляется, применённые изменения перезагружаются обратно. При нескольких подходящих блоках, ручном location или изменении текста внутри меток автоматическая замена отменяется. Неоднозначную конфигурацию можно настроить через `external`. В этом режиме добавьте к нужному TLS-серверу правило с фактическим портом runtime.

```nginx
location ^~ /mini/approach/ {
    client_max_body_size 24k;
    access_log off;
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_cache off;
}
```

- Telegram использует [inline web_app](https://core.telegram.org/bots/api#inlinekeyboardbutton) с URL `https://weather.example.org/mini/approach/telegram` в личном чате. Для этой кнопки не требуется менять глобальное меню команд.
- Сохраните передачу query и фрагмента при запуске. Не записывайте параметры точки и тела запросов в журналы. Не добавляйте запрет встраивания для WebView. Используйте прежние настройки токенов платформ. Клиент загружает только официальный скрипт соответствующей платформы.
- Для каждого POST сервер проверяет [подпись Telegram](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app) или [подпись MAX](https://dev.max.ru/docs/webapps/validation/), уникальность полей и возраст initData до одного часа. При истечении откройте приложение заново. Платформа и подписанный user.id задают владельца. Точка запуска служит только для заполнения формы. У одного пользователя на платформе может быть один активный расчёт приложения. Результаты хранятся в памяти до 15 минут, при заполнении 16 мест удаляется старейший завершённый расчёт. Общий лимит GFS применяется к ботам и приложению.
- После штатного обновления проверьте `/ready` на сервере. Для подключённых платформ GET страницы возвращает 200. POST на её путь с суффиксом `/init` с телом `{}` и Content-Type application/json должен вернуть 401. В личном чате проверьте `/approach Москва`, обе кнопки, смену сектора и пересчёт после изменения радиуса.

### Диагностика

```bash
sudo bash deploy_telegram_bot.sh --status
sudo grep -E '^(source_rev|deploy_status|mini_app)=' /opt/gfs_profile/.install-state
sudo journalctl -u gfs-profile-bot-auto-update.service -n 80 --no-pager
```

Значение `mini_app=telegram,max` подтверждает проверку HTTPS и формирование кнопок. Возможны также отдельные `telegram` и `max`, `disabled`, `skipped`, `pending` и `pending-max`. Последние два означают отложенную проверку HTTPS или получение имени бота. На неизменном SHA автообновлятор повторяет этот этап под блокировкой без перезапуска бота, после неудачного повтора выдерживает 15 минут. Немедленный повтор доступен через `sudo bash auto_update_telegram_bot.sh --force`. При изменении переменных в .env нужен обычный deploy, чтобы процесс прочитал их заново.

Для управления кнопками используется `.cache_gfs/approach-mini.json` без токенов. Первое открытие из обоих мессенджеров проверьте в личном чате, поскольку серверный HTTPS-тест не проверяет WebView и настройки кабинета MAX.

## Автообновление

```bash
sudo bash install_auto_update.sh --yes
sudo bash install_auto_update.sh --status
```

Новая установка таймера следит за `origin/main`. Разработка в `telegram-bot`
сама по себе не является production-релизом: выпуск происходит после слияния
проверенных изменений в `main`. Таймер опрашивает GitHub раз в 60 секунд
(плюс задержка планировщика и время предыдущего запуска), а затем вызывает
штатный `deploy_telegram_bot.sh`. GitHub Actions проверяет код, но не подключается
к вашему серверу для его установки.

Уже установленный таймер с `AUTO_UPDATE_BRANCH=telegram-bot` получает миграцию
через очередное обновление старой ветки. Новый скрипт проверяет, что актуальный
`main` содержит опубликованный и установленный legacy-коммиты, и переходит на
`main`. Успешный переход сохраняется в состоянии обновлятора. Поэтому старое
значение в systemd unit не требует ручной правки: эффективная ветка показывается
в `--status`. Если нужный коммит ещё не слит, переход откладывается. При ошибке
деплоя переход не закрепляется. Явно закреплённые тестовые ветки не меняются.

Установщик с явным `--branch NAME` записывает `AUTO_UPDATE_BRANCH_PINNED=1`.
Для стандартного production используйте установку без `--branch`: по умолчанию
выбирается `main`. Настройки обновлятора находятся в systemd unit и его файле
состояния; помещение этих параметров в `.env` работающего бота не перенастраивает
таймер.

Обновлятор использует общий deploy lock и отдельный собственный lock, сверяет
не только checkout, но и установленный `source_rev`, повторяет временные ошибки
и откатывает неудачный выпуск на ранее установленный коммит. Деплой считается
полным только после перезапуска, готовности runtime и регистрации меню/webhook
включённых платформ. Ошибка регистрации меню не записывается как успешный
`source_rev`; ручной запуск с пропущенными этапами остаётся неполным.

Чтение SHA учитывает запуск root-таймером из пользовательского checkout:
доверие Git задаётся только для конкретного вызова и каталога, глобальный
`safe.directory` не меняется. Неподтверждённый SHA останавливает деплой до
изменения установки и не записывается как `unknown`. Старое имя Telegram-токена
`BOT_TOKEN` поддерживается runtime и регистрацией меню; `TELEGRAM_ENABLED=0`
по-прежнему явно выключает платформу.

При установке и обновлении systemd получает полный SHA исходного коммита через `GFS_RUNTIME_REVISION`. Не задавайте эту переменную в `.env`. Процесс читает значение при запуске и возвращает его в поле `source_rev` ответа `/ready`. Без метки сборки поле равно `null`. Это метка релиза, которая сама по себе не проверяет содержимое локально изменённых файлов. При смене версии checkout во время установки или несовпадении метки работающего процесса с ожидаемым SHA успешная установка не фиксируется.

Для проверки из чистого checkout устанавливаемой версии выполните

```bash
python messenger_readiness.py http://127.0.0.1:8081/ready --expect-revision "$(git rev-parse HEAD)"
```

В `mini_app_launch` значение `true` означает, что платформа запущена и параметры кнопки запуска заданы. Регистрацию кнопки, публичный HTTPS и вход из реального клиента нужно проверять отдельно.

`messenger_readiness.py` проверяет содержимое `/ready`, а не только HTTP-код:
ответ `200` с `status=degraded` не подтверждает полный выпуск. Рабочие платформы
в самом runtime продолжают изолированно обслуживаться; строгость применяется
к решению о завершении деплоя. Единственный systemd-процесс перезапускается,
поэтому возможна короткая пауза обслуживания. Нулевой простой не заявляется.

Первый выпуск миграции сливается обычным merge с сохранением истории:
`main` должен содержать SHA legacy-ветки, что и проверяет обновлятор.

Если таймер раньше не устанавливался или был отключён, публикация в GitHub не
может включить его удалённо. Один раз выполните установку таймера из checkout
`main` командой выше. Проверка работающего сервера:

```bash
sudo systemctl is-enabled gfs-profile-bot-auto-update.timer
sudo systemctl is-active gfs-profile-bot-auto-update.timer
sudo bash install_auto_update.sh --status
sudo journalctl -u gfs-profile-bot-auto-update.service -n 80 --no-pager
```

Критерии успешного выпуска: эффективная ветка `main`, результат `deployed` или
`up-to-date`, установленный SHA соответствует `origin/main`,
`deploy_status=complete`, runtime отвечает на `/ready`, меню включённых платформ
прошло проверку чтением через API. Подробная приёмка:
[`docs/MAIN_AUTOUPDATE_ACCEPTANCE.md`](docs/MAIN_AUTOUPDATE_ACCEPTANCE.md).

## Обновление меню

После готовности runtime штатный деплой запускает
`register_messenger_commands.py`. Telegram получает актуальные команды, включая
`/icing`, в общих и приватных областях и используемых языковых вариантах.
MAX получает список через `PATCH /me/commands`, затем список проверяется через
`GET /me`. В обоих случаях проверяется результат чтением через API; включённая
платформа с ошибкой регистрации не считается успешно обновлённой. Отключённые
платформы пропускаются.

Кнопки продукции Telegram/MAX/VK формируются общим кодом при новом `/start`.
Ранее отправленные сообщения с inline-кнопками массово не переписываются.
Индивидуальные Telegram command scopes, созданные вне проекта для конкретного
чата, не перечисляются глобальным Bot API и могут требовать отдельного удаления.

## Locks

Deploy:

```text
/run/lock/gfs-profile-bot.deploy.lock
```

Auto-update:

```text
/run/lock/gfs-profile-bot-auto-update.lock
```

## Сохраняемые данные

`rsync --delete` исключает:

```text
.env
.install-state
.venv/
.cache_gfs/
data/basemap/
```

Сохраняются admin stats, Telegram preferences/recipes, MAX/VK recipes, schedules, GFS/geocode/meteogram cache и platform secrets.

## Проверка после deploy

```bash
sudo bash deploy_telegram_bot.sh --status
sudo bash setup_messenger_bots.sh --status
sudo systemctl status gfs-profile-bot.service
sudo systemctl cat gfs-profile-bot.service
sudo journalctl -u gfs-profile-bot.service -n 100 --no-pager
curl -fsS http://127.0.0.1:8081/ready
```

Effective unit:

```text
ExecStart=/opt/gfs_profile/.venv/bin/python /opt/gfs_profile/messenger_launcher.py
```

До push/merge:

```bash
python -m unittest discover -s tests
python runtime_check.py
python -m gfs_core --lat 45.0355 --lon 38.9753 --lead 24
python -m gfs_core --lat 55.75 --lon 37.62 --lead 384
```

## Deploy options

```text
--yes
--install-system-packages
--skip-pip
--skip-tests
--skip-commands
--skip-webhooks
--no-restart
--status
```

`--skip-webhooks` — только для диагностики/reverse-proxy preparation.

## Emergency switch

```bash
sudo bash install_messenger_runtime.sh --status
sudo bash install_messenger_runtime.sh --disable
sudo bash install_messenger_runtime.sh --enable
```

Обычная установка/deploy не требуют отдельного запуска этого helper.


## Обновление WeatherNext 3 RC

Рабочая ветка — `telegram-bot`, `/opt/gfs_profile` — отдельная установленная копия. Релиз в GitHub не означает deploy сервера.

```bash
git checkout telegram-bot
git pull --ff-only
bash deploy_telegram_bot.sh
```

Для полного набора WN3 используйте Python 3.11+; requirements устанавливают GCS/Zarr только на поддерживаемом Python. На Python 3.10 сохраняются GFS и поверхностная WN3 через BigQuery, но верхняя атмосфера требует обновления интерпретатора. Deploy обновляет общий runtime Telegram/MAX/VK; сохраняет `.env`, `.install-state`, `.venv`, `.cache_gfs`. Credential JSON размещайте вне checkout, например `/etc/gfs_profile/google-adc.json`; задайте `GOOGLE_APPLICATION_CREDENTIALS` в установленном `.env`, обеспечьте чтение только пользователю службы. Google project/dataset/billing не угадываются и не создаются автоматически.

Подробная настройка: [WeatherNext 3](docs/WEATHERNEXT3.md). Для WN3-расписаний Telegram оставьте `MESSENGER_RUNTIME_ENABLED=1`. `python weathernext3_check.py` без `--live` не обращается к Google; `--live` и `--live --upper` — отдельные, потенциально платные проверки от имени пользователя службы. `/health` разделяет наличие конфигурации и фактическую проверку облака.

RC не подтверждает ADC/allowlist, production webhook, delivery или состояние автообновления конкретного сервера. При отказе Google GFS продолжает работать; WN3 не заменяется данными другой модели.
