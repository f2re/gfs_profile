# PILOT-001 — отчёт об аудите (не независимый handoff)

Дата: 2026-12-07. Исходный snapshot: 6cb75c10cabd28b274edf8863668b176b2ba14e9.
Выполнен статический аудит в одном контексте, без native LLM agents. Пакет установлен отдельным коммитом c5a1254b9dcd81035078df51415d1d59d9fb471b; 56/56 blob SHA совпали с ZIP SHA-256 57d3cc8b94879272b1db70ac53629155cbd7e211a934a1871338a4b1204429dd. Точный список: ../gfs-team-v1.blobs. Статус задачи blocked (нет независимого запуска, live GRIB и полного тестового прогона). Не подменять независимое заключение данным отчётом.

## Физический смысл и доказательства

- NCEP UPP v11.0.0 AVIATION.f, calceiling: https://noaa-emc.github.io/UPP/upp_v11.0.0/AVIATION_8f.html и https://noaa-emc.github.io/UPP/upp_v11.0.0/AVIATION_8f_source.html . Потолок — высота над поверхностью, 20 000 м — код отсутствия потолка. Высота нижней границы облаков и потолок не взаимозаменяемы. Проверено по первичному описанию; текущий operational GRIB message не прочитан.
- Эталон E02: поверхность 800 м MSL, уровень 1500 м MSL → 700 м AGL; 500 м MSL → −300 м, ниже рельефа; native ceiling 700 м AGL остаётся 700 м. Эти простые эталоны не подтверждают полное маскирование профилей.
- На исходном snapshot cloudgram_product.py:_ceiling_agl не вычитает HGT surface. docs/ROUTE_RISK_CONTRACT.md ошибочно требовал повторное вычитание. Исправлено отдельно в c76938796cb8a9a6d5b503a8ecb9e1f9bcdfcf80.
- Найден второй дефект: _is_no_ceiling_value классифицировал все конечные значения >=19999 как отсутствие потолка, включая ошибочное 1e20. Путь _ceiling_agl мог вернуть None, 1e20, ..., затем missing.add не срабатывал. Маршрутный CSV и pro-карточка также не различали отсутствие и пропуск.
- Найдено устаревшее связывание функций: messenger_runtime.py создаёт router/service до configure_process_resources → import telegram_bot → meteorological_policy.install(). messenger/route_service.py захватывал функции via from-import до установки. route_profile_vertical_policy.install() заменяет contract.build_route_profile_data и политики, а route_profile_rendering заменяет legacy.write_route_profile_png. Ранее захваченная функция могла не выполнить финальное обогащение диагностических массивов. Telegram, MAX/VK и scheduler вызывают общий route service; исправлять его, не транспорты. Web/API маршрут отдельно не заявлен и не проверен.

## Изменения в отдельном follow-up, не часть read-only PILOT-001

- 4912b24972e235420eeb24b1b57ac219d5cc6615: ceiling_status.py, общий нормализатор и представление unknown/absent/present; сохранение прежнего числового поля ceiling_m (AGL), новый завершающий столбец CSV ceiling_status; * при неполном покрытии, ? при неизвестности. Локальная область допустимых значений: 0–20 км, симметричная прежняя packing tolerance ±1 м вокруг sentinel. Значения выше 20001 м остаются unknown до проверки реального источника. Пороги риска и формулы обледенения не менялись.
- ed6559788354a4fecf8467128a01e64e7682bf7d: общий route service разрешает текущий builder после идемпотентного install с RLock и текущий renderer при вызове. Добавлен cold-process regression test. Не считать устранение runtime-риска подтверждённым до выполнения этого теста.
- Тесты чистого контракта: локально `python -m unittest discover -s tests -v` в изолированной папке, содержащей только ceiling_status.py и test_ceiling_status.py — 5/5, exit 0. Git blob SHA исполнявшихся файлов e2d855d0a4d0b5f5ffb5fe801fbbab2c2e0e28ec и ed2d388b3d9a24e17cf40ca07f116cf28e7844fa совпали с опубликованными. Не путать этот тест с полным unittest проекта. Синтетические тесты не являются проверкой качества прогноза.

## Матрица приёмки

| ID | verdict | evidence/блокер |
|---|---|---|
| R01 | unverified | определение UPP найдено, live GRIB и независимое научное заключение отсутствуют |
| R02 | unverified | пять тестов узкого контракта pass, полная аналитическая проверка не выполнена |
| R04 | unverified | исправлена документация AGL, проверка всех полей/уровней и terrain mask не проведена |
| R06 | unverified | версии, SHA и команды записаны; полный воспроизводимый checkout/CI не завершён |
| R12 | unverified | добавлены различимые состояния ВНГО; качество остальных полей не подтверждено |
| R14 | unverified | native receipts и независимый Фома отсутствуют; owner/release gate закрыт |

R07/R08/R09/R11 — в дополнительном PILOT-002; проверка PNG, интерпретации, холодного импорта, всех транспортов и smoke обязательна. Никаких отправок в реальные чаты и production. Не вносить следующие изменения в критические методы до приёмки.
