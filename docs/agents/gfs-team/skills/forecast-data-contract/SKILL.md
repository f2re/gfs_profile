---
name: gfs-forecast-data-contract
description: Семантика NWP, GRIB и 4D данных. Использовать только для соответствующего класса задач gfs_profile.
---
# Семантика NWP, GRIB и 4D данных

1. Для каждого адаптера заполни инвентаризацию: лицензия/доступ, модель/версия/цикл, native grid, level type, units, step type, temporal support, variables, masks. 2. Подтверди semantics по первичному источнику и фактическому файлу, а не только alias. 3. Нормализуй в логическую 4D модель, храни исходную семантику и missing mask. AGL = высота относительно явно указанной поверхности в совместимых вертикальных координатах; не вычитай рельеф из поля, уже определённого AGL. Маскируй уровни ниже поверхности. Не объявляй более мелкую интерполяционную сетку новым разрешением. 4. Отдельно проверяй интервалы накопления, reset цикла, valid time, fallback cycle. Не смешивай циклы без маркировки. 5. Вектор ветра интерполируй в U/V; отдельно конвенция from/to и calm. 6. Тесты: units, offset, grid/longitude, missing, duplicate, out-of-domain, cross-model parity.
Выход: таблица полей и adapter contract с тестами и provenance.
## Patterns
 subset, lazy loading, CPU-first, явное отсутствие поля.
## Anti-patterns
 единый shortName как достаточный ключ; нули вместо NaN; подмена GFS наблюдением; двойное преобразование AGL.
