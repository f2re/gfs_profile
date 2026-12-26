"""Self-contained route map player with exact frames and accessible controls."""
from __future__ import annotations

import base64
import html
import json
import re
from datetime import timedelta
from pathlib import Path

import numpy as np

from route_weather_render import (
    LAYER_NAMES, _field, _previous_wind, is_synthetic, layer_arrays,
    layer_description, layer_spec, composite_quality,
)


def _frame_legend(data, layer, index):
    """Describe the renderer's masks and exact frame, without changing the data."""
    frame = data.frames[index]
    if layer == "hazards":
        missing, labels = composite_quality(frame, data.request)
        keys = [{"kind": "icing-zone", "text": f"Обледенение · {data.request['level']:g} гПа"},
                {"kind": "thunder-zone", "text": "Условия грозы"},
                {"kind": "wind-zone", "text": ("Порывы" if data.request.get("wind_field") == "gust" else "Ветер на 10 м") + f" ≥{data.request['wind']:g} м/с"},
                {"kind": "cloud-zone", "text": "Серый фон — общая облачность"}]
        notes = ["Каждый вид штриховки отмечает свой сигнал. В одной ячейке могут сочетаться несколько явлений."]
        _, _, _, ground, *_ = layer_arrays(frame, data.request, "icing")
        if ground.any():
            keys.append({"kind": "pressure-ground", "text": f"{data.request['level']:g} гПа под землёй"})
            notes.append("Коричневые штрихи: выбранный уровень ниже поверхности земли. Обледенение на этом уровне там не оценивается.")
        if missing.any():
            keys.append({"kind": "composite-missing", "text": "Серая штриховка — неполные данные"})
        if labels:
            notes.append("Пропуски или неполная оценка: " + ", ".join(labels) + ". Подробности показаны в отдельных слоях.")
        return {"keys": keys, "notes": notes}
    _, _, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
    keys = [{"kind": "unknown", "text": "Нет данных"}]
    notes = []
    if layer == "icing":
        keys.append({"kind": "ground", "text": "Уровень под землёй"})
        agl = _field(frame, "icing_agl_m")
        finite = np.array([]) if agl is None else np.asarray(agl)[corridor & ~ground & np.isfinite(agl)]
        notes.append(f"В коридоре: высота уровня ≈ {finite.min():.0f}–{finite.max():.0f} м над землёй." if finite.size else
                     "В коридоре: высота уровня над землёй недоступна.")
        notes.append("Индекс диагностики, не вероятность в процентах.")
    if np.any(conflict):
        keys.append({"kind": "conflict", "text": "Кресты — холодная вода при 0% облачности"})
    if np.any(partial):
        keys.append({"kind": "partial", "text": "Точки — неполная оценка"})
    if layer == "wind":
        previous = data.frames[index-1] if index else None
        zone = _previous_wind(frame, previous, layer_spec(data.request, layer), data.request["wind"], corridor)
        if previous is None:
            notes.append("Первый срок: предыдущая зона ещё не показана.")
        elif zone is None:
            notes.append("Предыдущий срок недоступен для сравнения.")
        elif np.all(zone.compressed() >= .5):
            notes.append(f"На {previous.valid_time_utc:%d.%m %H:%M} UTC все доступные узлы ≥{data.request['wind']:g} м/с.")
        elif not np.any(zone.compressed() >= .5):
            notes.append(f"На {previous.valid_time_utc:%d.%m %H:%M} UTC нет превышения в доступных данных.")
        else:
            keys.append({"kind": "previous-zone", "text": f"Предыдущая зона · {previous.valid_time_utc:%d.%m %H:%M} UTC"})
            notes.append("Фиолетовый пунктир показан там, где граница определяется по данным.")
    return {"keys": keys, "notes": notes}


def write_route_weather_html(data, images_by_layer, path, *, map_images_by_layer=None):
    """Embed the generated PNGs without external scripts, tiles or network calls."""
    from weather_map_timing import route_signal_timings
    title = f"{data.origin.label} → {data.destination.label}"
    intervals = []
    for frame in data.frames:
        source = frame.metadata.get("source_fields", {}).get("conv_amount", {})
        duration = source.get("interval_hours")
        if duration and source.get("start_step") is not None and source.get("end_step") is not None:
            start = data.run.run_datetime_utc + timedelta(hours=source["start_step"])
            end = data.run.run_datetime_utc + timedelta(hours=source["end_step"])
            intervals.append(f"Конвективные осадки для диагностики гроз — накопление за {duration:g} ч, {start:%d.%m %H:%M} — {end:%d.%m %H:%M} UTC.")
        else:
            intervals.append("Интервальные конвективные осадки недоступны. Штриховка на карте показывает неполную или неопределённую оценку.")
    layers = []
    for layer, paths in images_by_layer.items():
        map_paths = (map_images_by_layer or {}).get(layer, [])
        map_only = len(map_paths) == len(paths) and bool(map_paths) and all(Path(p).is_file() for p in map_paths)
        displayed = map_paths if map_only else paths
        layers.append({"id": layer, "label": LAYER_NAMES[layer],
                       "description": layer_description(data.request, layer),
                       "legend": layer_spec(data.request, layer),
                       "frameLegend": [_frame_legend(data, layer, i) for i in range(len(data.frames))],
                       "mapOnly": map_only,
                       "images": ["data:image/png;base64,"+base64.b64encode(Path(p).read_bytes()).decode("ascii") for p in displayed]})
    record = {
        "layers": layers,
        "times": [f"{f.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{f.lead_hour} ч" for f in data.frames],
        "leads": [f.lead_hour for f in data.frames],
        "convectiveIntervals": intervals,
        "signalTiming": [{**row, "view_layer_index": next((i for i, item in enumerate(layers) if item["id"] == row["id"]),
                           next((i for i, item in enumerate(layers) if item["id"] == "hazards"), None))}
                         for row in route_signal_timings(data)],
    }
    safe_json = json.dumps(record, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    options = "".join(f'<option value="{i}">{html.escape(item["label"])}</option>' for i, item in enumerate(record["layers"]))
    replacements = {"__TITLE__": html.escape(title), "__OPTIONS__": options,
                    "__SOURCE__": "ТЕСТОВЫЕ ДАННЫЕ" if is_synthetic(data) else "GFS 0,25° · модель",
                    "__RUN__": data.run.run_datetime_utc.strftime("%d.%m.%Y %H:%M UTC"),
                    "__CONTEXT__": f"{data.request.get('context', 500):g}",
                    "__CORRIDOR__": f"{data.request['corridor']:g}", "__WIND__": f"{data.request['wind']:g}",
                    "__LEVEL__": f"{data.request['level']:g}", "__DATA__": safe_json}
    page = re.sub(r"__[A-Z]+__", lambda match: replacements[match.group()], _TEMPLATE)
    target = Path(path)
    target.write_text(page, encoding="utf-8")
    return target


_TEMPLATE = '''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Погода вдоль маршрута</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#edf3f6;color:#19384c;font:16px/1.4 system-ui,sans-serif}
header,main,footer{max-width:1680px;margin:auto;padding:10px 18px}h1{font-size:clamp(21px,3vw,28px);line-height:1.15;margin:3px 0 5px;letter-spacing:-.02em}
p{margin:5px 0;color:#4a6474;max-width:95ch}.eyebrow{color:#346c80;font-size:11px;letter-spacing:.07em;text-transform:uppercase;font-weight:750}.context{font-size:12px}
main{padding-top:0}.panel{background:white;padding:10px;border-radius:10px;box-shadow:0 1px 3px #16324a0b}.viewer-tools{position:sticky;top:0;z-index:20;background:white;padding-bottom:6px}.expanded-heading{display:none}.expanded .expanded-heading{display:block;font-size:12px;font-weight:650;margin-bottom:4px}
.controls{display:flex;flex-wrap:wrap;gap:7px;align-items:center}select,button{font:inherit;min-height:44px;border-radius:7px;border:1px solid #b9cbd6;padding:6px 10px;background:#fff;color:#19384c;max-width:100%}
button{cursor:pointer}button:hover{background:#e9f2f6}#play{background:#155772;color:white;border-color:#155772;min-width:115px}#expand{margin-left:auto}
button:disabled{opacity:.45;cursor:default}button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #e6a24e;outline-offset:3px}
.time-row{display:flex;align-items:baseline;justify-content:space-between;gap:3px 12px;flex-wrap:wrap}.time{display:block;font-weight:750;font-size:16px;min-height:23px;margin:6px 0 0}.run-source{font-size:11px;color:#526b7d}.timeline{width:100%;accent-color:#155772;min-height:24px;margin:0;cursor:pointer}
.limits{display:flex;justify-content:space-between;font-size:11px;color:#526b7d;gap:10px}.map-layout{display:grid;grid-template-columns:minmax(0,1fr) 250px;gap:12px;min-height:0}.stage{min-width:0;min-height:0;height:65vh;border:1px solid #d6e2e8;border-radius:6px;overflow:auto;background:#f7fafc;text-align:center}
#frame{display:block;width:100%;height:100%;object-fit:contain;margin:auto}.stage.native #frame{width:auto;height:auto;max-width:none}.map-legend{overflow:auto;padding:6px 3px;font-size:13px;min-width:0}.map-legend h2{font-size:15px;line-height:1.35;margin:0 0 12px}.map-legend p{margin:8px 0}.scale-colors{display:flex;height:14px;border:1px solid #cbd8df}.scale-colors span{flex:1;min-width:0}.scale-labels{position:relative;height:20px;margin-top:3px;font-size:11px}.scale-labels span{position:absolute;transform:translateX(-50%);white-space:nowrap}.map-keys{list-style:none;margin:8px 0;padding:0}.map-keys li{display:flex;gap:8px;align-items:center;margin:6px 0}.symbol{display:inline-block;flex:0 0 27px;height:13px;border:1px solid #8a9ba6}.symbol.unknown{background:repeating-linear-gradient(135deg,#8196a4 0 1px,#d9e0e5 1px 5px)}.symbol.ground{background:#ead9bd}.symbol.conflict{background:repeating-linear-gradient(45deg,transparent 0 5px,#9b7449 5px 6px),repeating-linear-gradient(-45deg,#f6d8af 0 5px,#9b7449 5px 6px)}.symbol.partial{background:radial-gradient(#8da0ac 1px,transparent 1px) 0 0/4px 4px}.symbol.route{height:0;border:0;border-top:3px solid #153e57}.symbol.corridor{height:0;border:0;border-top:2px dashed #718796}.symbol.previous-zone{height:0;border:0;border-top:2px dashed #7d3980}.legend-note{font-weight:600}.legend-extra,.method-time{font-size:12px}.method-time:empty,.legend-extra:empty{display:none}.scope-key{border-top:1px solid #dce6ec;padding-top:7px}
.caption{font-size:14px;margin:10px 0 4px}.count{font-size:13px;color:#527182;margin-left:auto}.view-options{margin-top:5px;flex-shrink:0}details{border-top:1px solid #dce6ec;margin-top:12px;padding-top:9px;font-size:14px}summary{cursor:pointer;font-weight:650}details p{margin-top:8px}details h2{font-size:16px;margin-top:20px}code{background:#edf3f6;padding:2px 4px;border-radius:4px}table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:7px;text-align:left;border-bottom:1px solid #dce6ec}.table-wrap{overflow:auto}
footer{font-size:12px;padding-top:7px}.toggle{display:inline-flex;align-items:center;gap:7px;font-size:13px;min-height:30px}.toggle input{width:18px;height:18px}
.symbol.icing-zone{background:radial-gradient(#1675b5 1px,transparent 1px) 0 0/4px 4px;border-color:#1675b5}.symbol.thunder-zone{background:repeating-linear-gradient(45deg,transparent 0 5px,#8a3896 5px 6px),repeating-linear-gradient(-45deg,white 0 5px,#8a3896 5px 6px);border-color:#8a3896}.symbol.wind-zone{background:repeating-linear-gradient(135deg,#d45c25 0 1px,white 1px 5px);border-color:#d45c25}.symbol.cloud-zone{background:#cbd3d9}.symbol.pressure-ground{background:repeating-linear-gradient(45deg,#9f7449 0 1px,white 1px 5px);border-color:#9f7449}.symbol.composite-missing{background:repeating-linear-gradient(0deg,#8f9ba5 0 1px,white 1px 5px)}.timing{border-top:1px solid #dce6ec;margin-top:12px;padding-top:8px}.timing h2{font-size:17px;margin:4px 0}.timing p{font-size:13px}.timing button{font-size:12px}.expanded .timing{display:none}
body.map-expanded{overflow:hidden}.panel.expanded{position:fixed;inset:0;z-index:100;display:flex;flex-direction:column;padding:8px;border-radius:0}.expanded .viewer-tools{position:static;flex-shrink:0}.expanded .map-layout{flex:1;min-height:0}.expanded .stage{height:100%;min-height:0}.expanded .stage.native #frame{width:auto;height:auto;max-width:none}.expanded details{display:none}
@media(max-width:700px){header,main,footer{padding:8px}.panel{padding:6px}.controls{gap:5px}.controls select{min-width:0}button,select{padding:6px 8px}.layer-label,.speed-label{display:none}#layer{flex:1;min-width:140px}#expand{font-size:13px;margin-left:0}#speed{max-width:116px;font-size:13px}#play{min-width:102px}.time{font-size:15px}.limits{font-size:10px}.context{font-size:12px}.panel.expanded{padding:6px}.count{font-size:12px}.toggle{font-size:12px}.map-layout{display:flex;flex-direction:column;gap:7px}.stage{flex:none;height:350px}.map-legend{padding:5px 2px;font-size:12px;overflow:visible}.map-legend h2{font-size:14px;margin-bottom:7px}.map-keys{display:flex;flex-wrap:wrap;gap:3px 12px;margin:4px 0}.map-keys li{margin:2px 0}.map-legend p{margin:5px 0}.expanded .stage{flex:0 1 auto}.expanded .map-legend{max-height:180px;flex:0 1 auto;overflow:auto}.scale-labels{height:17px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body><header><div class="eyebrow">__SOURCE__ · NOMADS · Карта маршрута</div>
<h1>__TITLE__</h1><p class="context">Обзор __CONTEXT__ км вокруг пути · коридор оценки ±__CORRIDOR__ км</p></header>
<main><section class="panel" id="viewer" aria-label="Просмотр прогноза">
<div class="viewer-tools"><div class="expanded-heading">__TITLE__ · NOMADS</div><div class="controls"><label class="layer-label" for="layer">Слой</label><select id="layer" aria-label="Слой погоды">__OPTIONS__</select><button id="previous" aria-label="Предыдущий срок">←</button><button id="play" aria-pressed="false">▶ Смотреть</button><button id="next" aria-label="Следующий срок">→</button><label class="speed-label" for="speed">Темп</label><select id="speed" aria-label="Темп воспроизведения"><option value="1400">Медленно</option><option value="850" selected>Обычно</option><option value="450">Быстро</option></select><button id="expand" aria-expanded="false" aria-controls="viewer">Развернуть карту</button></div>
<div class="time-row"><output id="time" class="time" aria-live="polite"></output><span class="run-source">__SOURCE__ · расчёт __RUN__</span></div><input id="timeline" class="timeline" type="range" min="0" value="0" step="1" aria-label="Срок прогноза"><div class="limits"><span id="start"></span><span id="end"></span></div></div>
<div class="map-layout" id="map-layout"><div class="stage" id="stage" tabindex="0" aria-label="Карта; в исходном размере доступна прокрутка"><img id="frame" alt="Карта погоды вокруг маршрута"></div>
<aside class="map-legend" id="map-legend" aria-label="Легенда выбранного слоя"><h2 id="legend-context"></h2><div id="scale-colors" class="scale-colors"></div><div id="scale-labels" class="scale-labels"></div><p id="legend-note" class="legend-note"></p><ul id="frame-keys" class="map-keys"></ul><div id="legend-extra" class="legend-extra"></div><p id="method-time" class="method-time"></p><div class="scope-key"><ul class="map-keys"><li><i class="symbol route" aria-hidden="true"></i>А → Б — маршрут</li><li><i class="symbol corridor" aria-hidden="true"></i>Серый пунктир — коридор ±__CORRIDOR__ км</li></ul><p>Погода показана по всему району обзора __CONTEXT__ км. Сводки относятся к коридору.</p></div></aside></div>
<div class="controls view-options" id="view-options"><label class="toggle"><input type="checkbox" id="native">Увеличить до исходного размера</label><span class="count" id="counter"></span></div>
<section class="timing" aria-label="Время появления сигналов в коридоре"><h2>Первый сигнал в коридоре</h2><p>Сравнение выбранных сроков прогноза внутри ±__CORRIDOR__ км от пути. Между кадрами время уточняется в пределах шага; пропуски сохраняются как неизвестность.</p><div class="table-wrap"><table><thead><tr><th>Явление</th><th>По срокам GFS · UTC</th><th>Кадр</th></tr></thead><tbody id="timing-rows"></tbody></table></div></section>
<details><summary>Обозначения и выбранный слой</summary><p id="description" class="caption"></p>
<p>Погода показана во всём районе: видны и зоны за пределами пути. Буквы А и Б обозначают начало и конец маршрута. Серый пунктир очерчивает коридор оценки ±__CORRIDOR__ км; сводные максимумы и высота уровня считаются только внутри него. Обзор охватывает __CONTEXT__ км вокруг маршрута. Серая штриховка означает отсутствие данных. Бежевая область на карте обледенения означает, что выбранный уровень давления лежит ниже поверхности земли.</p>
<p>Выберите слой и включите воспроизведение, чтобы увидеть изменение зон по срокам GFS. Кнопка «Развернуть карту» оставляет управление рядом с картой. В развёрнутом виде карта целиком помещается в окно; исходный размер позволяет рассмотреть ячейки и подписи с прокруткой. Escape возвращает обычный вид.</p>
<p>Время относится ко всей карте. Прибытие в отдельные точки маршрута здесь не рассчитывается. Соседние кадры могут быть разделены разными промежутками времени, точные часы показаны над картой.</p>
<p>В слое ветра тёплый цвет отмечает превышение выбранного порога. Фиолетовый пунктир показывает границу зоны в предыдущий срок по всему району. Новая форма может отражать перемещение, усиление или ослабление поля.</p>
<p>Обледенение показано на выбранном уровне давления. Грозовой сигнал и индекс обледенения — расчётная диагностика GFS. Неизвестные значения не заменяются нулём. Крестовая штриховка на охристой заливке означает холодную жидкую воду при нулевой облачности в исходных данных. Точечная штриховка означает неполную оценку.</p></details>
<details><summary>Как рассчитываются слои и пороги</summary>
<h2>Облачность и осадки</h2><p>Облачность — общая доля неба в облаках, 0–100%, на указанный срок. Этот слой не разделяет нижний, средний и верхний ярусы и не показывает высоты основания и вершины. Осадки — мгновенная интенсивность GFS PRATE, умноженная на 3600 для перевода из кг/(м²·с) в мм/ч водного эквивалента. Цвет не определяет дождь, снег или другую фазу.</p>
<h2>Обледенение на __LEVEL__ гПа</h2><p>Используется диагностический индекс 0–100 из общего ядра. Это не вероятность в процентах и не скорость нарастания льда. На выбранном уровне требуются температура ниже 0 °C, облачность выше 0% и жидкая облачная вода не менее 0,001 г/м³. При известных данных вне этих условий индекс равен нулю. Пропуск не становится нулём.</p>
<p>Индекс равен <code>100 × clip(MT × (0,35 MRH + 0,20 Mw + 0,45 ML), 0, 1)</code>. Здесь clip ограничивает число указанными границами. Функции ниже описывают чувствительность индекса, а не независимые вероятности.</p>
<div class="table-wrap"><table><thead><tr><th>Функция</th><th>Расчёт</th></tr></thead><tbody><tr><td>MT · температура</td><td>Линейные отрезки между (−28 °C; 0), (−12 °C; 1), (−1 °C; 1), (+1 °C; 0); вне диапазона — 0.</td></tr><tr><td>MRH · влажность над водой</td><td>clip((RH − 60) / 35, 0, 1)², RH в %.</td></tr><tr><td>Mw · движение вверх</td><td>Отрезки между (−0,10 м/с; −0,4), (0; 0), (+0,05 м/с; 1). За границами сохраняется крайнее значение. Вертикальная скорость w = −ω / (ρg).</td></tr><tr><td>ML · жидкая облачная вода</td><td>clip(q / 0,4, 0, 1), q в г/кг.</td></tr></tbody></table></div>
<p>Геопотенциальная высота выбранного уровня минус высота поверхности даёт приближённую высоту над землёй, отмеченную знаком ≈. Это не постоянная высота полёта. Диапазон берётся только из доступных узлов коридора выше земли.</p>
<h2>Грозовой сигнал</h2><p>Показан сигнал строгой категории общей грозовой диагностики. Нужны одновременно энергия неустойчивости CAPE ≥ 1000 Дж/кг, энергия подавления конвекции CIN &gt; −100 Дж/кг, текущая общая интенсивность осадков ≥ 0,2 мм/ч и два условия конвективной активности ниже.</p>
<p>Первое условие — средняя за исходный интервал интенсивность конвективных осадков ≥ 0,5 мм/ч либо их мгновенная интенсивность ≥ 1,5 мм/ч. Второе — конвективная облачность ≥ 30% либо средняя конвективная интенсивность ≥ 1 мм/ч либо мгновенная ≥ 3 мм/ч.</p>
<p>Накопление конвективных осадков делится на фактическую длину его интервала. Этот интервал показан под грозовой картой и может отличаться от шага анимации. Когда часть входов отсутствует, ядро проверяет, определён ли результат оставшимися данными. Определённый результат с неполными входами отмечается точками; неопределённый — серой штриховкой.</p>
<h2>Ветер и изменение зон</h2><p>Скорость на 10 м равна √(u² + v²). Порывы — отдельное поле GFS у поверхности. Выбранный порог здесь __WIND__ м/с; тёплая заливка начинается с этого значения включительно. Фиолетовый пунктир показывает превышение на предыдущем доступном сроке того же расчёта.</p>
<p>Последовательность кадров показывает изменение прогнозного поля. Сводка отмечает первый выбранный срок с сигналом в коридоре. Скорость границ и время встречи с движущимся объектом не вычисляются. Между сроками нет искусственного движения или интерполяции. Узлы GFS 0,25° показаны собственными ячейками, без добавления деталей.</p>
</details></section></main>
<footer>Все изображения встроены в этот файл. Для просмотра не требуется подключение к сети.</footer>
<script type="application/json" id="data">__DATA__</script><script>
"use strict";
const data=JSON.parse(document.getElementById("data").textContent);
const q=id=>document.getElementById(id), range=q("timeline"), layer=q("layer"), play=q("play");
let index=0,timer=null;
range.max=data.times.length-1;q("start").textContent=data.times[0];q("end").textContent=data.times[data.times.length-1];
function showLegend(current){const spec=current.legend, extra=current.frameLegend[index];q("legend-context").textContent=spec.context;q("legend-note").textContent=spec.note;q("scale-colors").replaceChildren();q("scale-labels").replaceChildren();spec.colors.forEach(color=>{const node=document.createElement("span");node.style.backgroundColor=color;q("scale-colors").append(node);});spec.labels.forEach((label,j)=>{const node=document.createElement("span");node.textContent=label;const category=current.id==="thunder";node.style.left=((category?(j+.5):j)*100/spec.colors.length)+"%";if(!category&&j===0)node.style.transform="none";if(!category&&j===spec.colors.length)node.style.transform="translateX(-100%)";q("scale-labels").append(node);});q("frame-keys").replaceChildren();extra.keys.forEach(key=>{const row=document.createElement("li"),symbol=document.createElement("i"),label=document.createElement("span");symbol.className="symbol "+key.kind;symbol.setAttribute("aria-hidden","true");label.textContent=key.text;row.append(symbol,label);q("frame-keys").append(row);});q("legend-extra").replaceChildren();extra.notes.forEach(note=>{const p=document.createElement("p");p.textContent=note;q("legend-extra").append(p);});}
function fitView(){const stage=q("stage"), layout=q("map-layout"), frame=q("frame"), expanded=q("viewer").classList.contains("expanded");const room=Math.max(180,innerHeight-layout.getBoundingClientRect().top-q("view-options").getBoundingClientRect().height-16);if(innerWidth>700){layout.style.height=room+"px";stage.style.height="100%";}else{layout.style.height="auto";const ratio=frame.naturalWidth&&frame.naturalHeight?frame.naturalWidth/frame.naturalHeight:1;const legend=expanded?Math.min(180,q("map-legend").scrollHeight)+7:0;stage.style.height=Math.min(stage.clientWidth/ratio,Math.max(160,room-legend))+"px";}}
function draw(){const current=data.layers[Number(layer.value)];q("frame").src=current.images[index];q("frame").alt=current.label+" · "+data.times[index];q("stage").classList.toggle("legacy-card",!current.mapOnly);q("time").textContent=data.times[index];q("description").textContent=current.description;q("method-time").textContent=["thunder","hazards"].includes(current.id)?data.convectiveIntervals[index]:"";q("counter").textContent="Срок "+(index+1)+" из "+data.times.length;range.value=index;q("previous").disabled=index===0;q("next").disabled=index===data.times.length-1;showLegend(current);fitView();}
function pause(){if(timer!==null)clearTimeout(timer);timer=null;play.textContent="▶ Смотреть";play.setAttribute("aria-pressed","false");}
function tick(){index=(index+1)%data.times.length;draw();timer=setTimeout(tick,Number(q("speed").value));}
function step(delta){pause();index=Math.max(0,Math.min(data.times.length-1,index+delta));draw();}
data.signalTiming.forEach(row=>{const tr=document.createElement("tr"),name=document.createElement("td"),description=document.createElement("td"),jump=document.createElement("td");name.textContent=row.label;description.textContent=row.text;if(row.first_index!==null&&row.view_layer_index!==null){const button=document.createElement("button");button.textContent="Показать";button.setAttribute("aria-label","Показать первый сигнал: "+row.label);button.onclick=()=>{pause();index=row.first_index;layer.value=row.view_layer_index;draw();q("viewer").scrollIntoView({block:"start"});};jump.append(button);}tr.append(name,description,jump);q("timing-rows").append(tr);});
play.onclick=()=>{if(timer!==null){pause();return;}if(data.times.length<2)return;play.textContent="Ⅱ Пауза";play.setAttribute("aria-pressed","true");timer=setTimeout(tick,Number(q("speed").value));};
q("previous").onclick=()=>step(-1);q("next").onclick=()=>step(1);range.oninput=()=>{pause();index=Number(range.value);draw();};layer.onchange=draw;
q("native").onchange=()=>{q("stage").classList.toggle("native",q("native").checked);fitView();};
q("frame").onload=fitView;window.addEventListener("resize",fitView);
function expand(open){q("viewer").classList.toggle("expanded",open);document.body.classList.toggle("map-expanded",open);q("expand").setAttribute("aria-expanded",String(open));q("expand").textContent=open?"Свернуть карту":"Развернуть карту";q("stage").scrollTop=0;q("stage").scrollLeft=0;fitView();}
q("expand").onclick=()=>expand(!q("viewer").classList.contains("expanded"));
document.addEventListener("keydown",event=>{if(event.key==="Escape"&&q("viewer").classList.contains("expanded")){expand(false);q("expand").focus();}});
document.addEventListener("visibilitychange",()=>{if(document.hidden)pause();});play.disabled=data.times.length<2;draw();
</script></body></html>'''
