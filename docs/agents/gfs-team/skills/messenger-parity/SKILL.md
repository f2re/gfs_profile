---
name: gfs-messenger-parity
description: Единое ядро и паритет Telegram/MAX/VK/web. Использовать только для соответствующего класса задач gfs_profile.
---
# Единое ядро и паритет Telegram/MAX/VK/web

Сначала прочитай AGENTS.md, docs/agents/MESSENGER_GATEWAY_AGENT.md и актуальные локальные спецификации. Существующая роль — проектная специализация Конструктора под координацией Стратега, не шестой агент. Схема platform event → adapter → normalized event → common use-case/service → common result → renderer. Не дублируй geocoder, GFS run selection, формулы и формат единиц. Для внешних API проверь актуальную документацию перед правкой. Используй fake API для success/401/429/5xx/timeout/duplicate/malformed; внешняя отправка только по полномочиям. Сохраняй idempotency, callback ack, один status message, cancel, platform/user/chat state. Если capability временно не поддержана — документируй. Не меняй process/cache policy без тестов.
## Patterns
 common service, тонкий transport, contract tests, mock-first.
## Anti-patterns
 копирование telegram_* в max_*/vk_*; разные методы по платформам; production-token smoke без допуска.
