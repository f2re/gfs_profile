# Очередь ролей: реальное делегирование заблокировано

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
