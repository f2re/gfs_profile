# Очередь ролей: native execution и независимая приёмка blocked

Пакет установлен и проверен, но в сессии недоступны native Codex/Claude Code/Antigravity и независимый контекст. Назначение ниже — постановка задач, не запущенные агенты. Не заполнять receipt фиктивными данными. Стратег сначала проверяет текущий HEAD и получает доступный runtime; для каждого исполнителя передаёт соответствующий task.json с ограниченным scope. Запускать после принятия предыдущего gate, максимум 3 активных контекста.

| Роль | PILOT-002 | PILOT-003 (после gate) |
|---|---|---|
| chief-architect | контроль snapshot, trace, R-ID и бюджет | выбрать метод для каждого продукта; ADR |
| meteorology-researcher | первичные GRIB keys, terrain/ceiling, synthetic oracle | CLWMR/RWMR/TCDC/SLWC, метод Годске и SFIP; паспорта |
| software-engineer | cold-process regression, full unittest, live smoke, diff | предложить scoped интерфейс и тесты common ядра |
| visualization-architect | simple/pro PNG, состояние данных, размеры текста | макеты карт/разрезов и обозначения unknown |
| independent-verifier | независимая проверка; не передавать заключение автора | закрытая рубрика, контрпримеры, отдельный контекст |

После приёмки PILOT-003: profile/aero → windgram/cloudgram → route/icing → meteogram/map → monitoring/provider contract. Текущая работа не утверждает, что эти этапы выполнены.

Параллельная ограниченная задача по представлению: [PILOT-004](PILOT-004/task.json). Разрешена отдельная исследовательская генерация, не изменение научных порогов и не подключение в production. Статус native delegation: blocked.

[PILOT-005](PILOT-005/task.json): Стратег — архитектурное решение и интеграция; Исследователь — фактически выполнены две ограниченные внешние research-сессии по открытым источникам (receipts в EVIDENCE.md); Конструктор и Толмач — изменения одного основного контекста; Фома — независимая проверка кода и GRIB на том же snapshot не выполнена. [PILOT-006](PILOT-006/task.json): научная унификация обледенения после critical gate, без автоматической подмены текущих диагностик.

[PILOT-007](PILOT-007/task.json): переработка route simple/pro по нативным высотам; отдельная внешняя research-сессия по сравнительной архитектуре завершена, инженерная и визуальная работа в одном контексте. PILOT-006 (общая микрофизическая методика) остаётся отдельной задачей. Фома — независимый code/physics review blocked.

[PILOT-008](PILOT-008/task.json): две реальные внешние research-сессии завершены (семантика ветра и визуальная оценка), выбран общий экранный вектор; интеграция в одном контексте. Независимый native review не выполнен.

[PILOT-009](PILOT-009/ADR.md): direct visual review of all 17 baseline model PNGs at 390px; prioritise mobile visual hierarchy, remove zero marker noise, separate H/M/L and preserve accumulation intervals. Native independent code review still blocked.


