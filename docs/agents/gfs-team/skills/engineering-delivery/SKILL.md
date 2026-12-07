---
name: gfs-engineering-delivery
description: CPU-first инженерная реализация. Использовать только для соответствующего класса задач gfs_profile.
---
# CPU-first инженерная реализация

Проверь существующий flow, архитектуру и tests до правки. Воспроизведи baseline, создай failing test для дефекта; используй научный контракт для диагностики. Делай минимальный вертикальный slice с общим pure core и платформенными адаптерами. Для CPU-first измерь типичный и граничный объём, wall time и peak RAM при доступности; не загружай глобальные массивы без необходимости. Проверь cache identity (model/run/valid/field/level/grid), cancellation, retry, stale и отсутствующие поля. Не вводи внешнюю очередь, БД, GPU или многопроцессный доступ к кэшу без необходимости и доказательства безопасности. Запускай существующие тесты и smoke по локальным инструкциям, записывай команды/вывод/exit. При fail ремонт; при недоступном окружении unverified. Сохрани откат и diff.
## Patterns
 fixtures, property-based invariants, mocks, one writer, scoped changes.
## Anti-patterns
 тест повторяет реализацию; mock выдаётся за live; дублирование расчётов; незаявленные изменения production.
