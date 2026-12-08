# Синтетический пример handoff (не выполненное испытание)
```
{ "task_id": "PILOT-001", "role": "meteorology-researcher", "status": "blocked", "input_versions": {"source": "synthetic-v1"}, "artifact_versions": {}, "checks": [{"requirement": "R04", "status": "unverified", "evidence": []}], "evidence": [], "open_questions": ["Какова вертикальная семантика cloudCeiling конкретного GRIB-поля?"], "findings": [], "receipt": "not-launched", "model_observed": "unverified", "limitations": ["Нет первичных данных; документация противоречива"] }
```
Синтетический статус не подтверждает наличие дефекта кода. Стратег сначала получает документацию поля, проверяет GRIB keys и фактический путь вычисления. При подтверждении противоречия — эталоны AGL/MSL и регрессии; критическое изменение только после расширенной экспертизы и решения владельца.
