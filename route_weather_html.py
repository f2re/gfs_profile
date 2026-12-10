"""Self-contained route map player with exact frames and accessible controls."""
from __future__ import annotations

import base64
import html
import json
import re
from datetime import timedelta
from pathlib import Path

from route_weather_render import LAYER_NAMES, layer_description, is_synthetic


def write_route_weather_html(data, images_by_layer, path):
    """Embed the generated PNGs without external scripts, tiles or network calls."""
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
    record = {
        "layers": [{"id": layer, "label": LAYER_NAMES[layer],
                    "description": layer_description(data.request, layer),
                    "images": ["data:image/png;base64,"+base64.b64encode(Path(p).read_bytes()).decode("ascii")
                               for p in paths]}
                   for layer, paths in images_by_layer.items()],
        "times": [f"{f.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{f.lead_hour} ч" for f in data.frames],
        "leads": [f.lead_hour for f in data.frames],
        "convectiveIntervals": intervals,
    }
    safe_json = json.dumps(record, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    options = "".join(f'<option value="{i}">{html.escape(item["label"])}</option>' for i, item in enumerate(record["layers"]))
    replacements = {"__TITLE__": html.escape(title), "__OPTIONS__": options,
                    "__SOURCE__": "ТЕСТОВЫЕ ДАННЫЕ" if is_synthetic(data) else "GFS 0,25° · модель",
                    "__RUN__": data.run.run_datetime_utc.strftime("%d.%m.%Y %H:%M UTC"),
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
*{box-sizing:border-box}body{margin:0;background:#edf3f6;color:#19384c;font:16px/1.5 system-ui,sans-serif}
header,main,footer{max-width:1120px;margin:auto;padding:24px}h1{font-size:clamp(24px,4vw,40px);line-height:1.15;margin:7px 0 12px;letter-spacing:-.025em}
p{margin:8px 0;color:#4a6474;max-width:85ch}.eyebrow{color:#346c80;font-size:12px;letter-spacing:.12em;text-transform:uppercase;font-weight:750}
main{padding-top:0}.panel{background:white;padding:18px;border-radius:14px;box-shadow:0 1px 3px #16324a0b}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}select,button{font:inherit;min-height:44px;border-radius:7px;border:1px solid #b9cbd6;padding:8px 13px;background:#fff;color:#19384c}
button{cursor:pointer}button:hover{background:#e9f2f6}#play{background:#155772;color:white;border-color:#155772;min-width:125px}
button:disabled{opacity:.45;cursor:default}button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #e6a24e;outline-offset:3px}
.time{display:block;font-weight:750;font-size:18px;min-height:28px;margin:15px 0 4px}.timeline{width:100%;accent-color:#155772;min-height:32px;cursor:pointer}
.limits{display:flex;justify-content:space-between;font-size:12px;color:#526b7d;gap:10px}.stage{margin:18px 0 0;border:1px solid #d6e2e8;border-radius:8px;overflow:auto;background:#f7fafc;text-align:center;max-height:82vh}
#frame{display:block;width:100%;max-width:670px;height:auto;margin:auto}.stage.native #frame{width:auto;max-width:none}.caption{font-size:14px;margin:13px 0 4px}.count{font-size:13px;color:#527182;margin-left:auto}
details{border-top:1px solid #dce6ec;margin-top:16px;padding-top:12px;font-size:14px}summary{cursor:pointer;font-weight:650}details p{margin-top:8px}details h2{font-size:16px;margin-top:22px}code{background:#edf3f6;padding:2px 4px;border-radius:4px}table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:7px;text-align:left;border-bottom:1px solid #dce6ec}.table-wrap{overflow:auto}
footer{font-size:13px;padding-top:8px}.toggle{display:inline-flex;align-items:center;gap:7px;font-size:14px}.toggle input{width:18px;height:18px}
@media(max-width:600px){header,main,footer{padding:15px}.panel{padding:12px}.controls{gap:7px}button,select{padding:7px 9px}.controls select{flex:1}.stage{max-height:none}.count{width:100%;margin:0}.time{font-size:16px}.limits{font-size:11px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body><header><div class="eyebrow">__SOURCE__ · Карта маршрута</div>
<h1>__TITLE__</h1><p>Расчёт модели __RUN__. Коридор по __CORRIDOR__ км в каждую сторону от маршрута.</p>
<p>Выберите слой и срок. Кнопка воспроизведения последовательно показывает реальные сроки прогноза. География и шкала внутри каждого слоя остаются постоянными.</p></header>
<main><section class="panel" aria-label="Просмотр прогноза">
<div class="controls"><label for="layer">Слой</label><select id="layer">__OPTIONS__</select><button id="previous" aria-label="Предыдущий срок">←</button><button id="play" aria-pressed="false">▶ Смотреть</button><button id="next" aria-label="Следующий срок">→</button><label for="speed">Темп</label><select id="speed"><option value="1400">Медленно</option><option value="850" selected>Обычно</option><option value="450">Быстро</option></select></div>
<output id="time" class="time" aria-live="polite"></output><input id="timeline" class="timeline" type="range" min="0" value="0" step="1" aria-label="Срок прогноза"><div class="limits"><span id="start"></span><span id="end"></span></div>
<div class="stage" id="stage"><img id="frame" alt="Карта погоды вдоль маршрута"></div>
<p id="description" class="caption"></p><p id="method-time" class="caption"></p><div class="controls"><label class="toggle"><input type="checkbox" id="native">Исходный размер</label><span class="count" id="counter"></span></div>
<details><summary>Как читать карту</summary><p>Буквы А и Б обозначают начало и конец маршрута. Пунктир очерчивает выбранный коридор. Светло-серая область находится вне коридора. Серая штриховка означает отсутствие данных. Бежевая область на карте обледенения означает, что выбранный уровень давления лежит ниже поверхности.</p>
<p>Время относится ко всей карте. Прибытие в отдельные точки маршрута здесь не рассчитывается. Соседние кадры могут быть разделены разными промежутками времени, точные часы показаны над картой.</p>
<p>В слое ветра тёплый цвет отмечает превышение выбранного порога. Фиолетовый пунктир показывает границу зоны в предыдущий срок. Новая форма может отражать перемещение, усиление или ослабление поля.</p>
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
<p>Последовательность кадров показывает изменение прогнозного поля. Она не вычисляет перенос зон, скорость их границ или время встречи с маршрутом. Между сроками нет искусственного движения или интерполяции. Узлы GFS 0,25° показаны собственными ячейками, без добавления деталей.</p>
</details></section></main>
<footer>Все изображения встроены в этот файл. Для просмотра не требуется подключение к сети.</footer>
<script type="application/json" id="data">__DATA__</script><script>
"use strict";
const data=JSON.parse(document.getElementById("data").textContent);
const q=id=>document.getElementById(id), range=q("timeline"), layer=q("layer"), play=q("play");
let index=0,timer=null;
range.max=data.times.length-1;q("start").textContent=data.times[0];q("end").textContent=data.times[data.times.length-1];
function draw(){const current=data.layers[Number(layer.value)];q("frame").src=current.images[index];q("frame").alt=current.label+" · "+data.times[index];q("time").textContent=data.times[index];q("description").textContent=current.description;q("method-time").textContent=current.id==="thunder"?data.convectiveIntervals[index]:"";q("counter").textContent="Срок "+(index+1)+" из "+data.times.length;range.value=index;q("previous").disabled=index===0;q("next").disabled=index===data.times.length-1;}
function pause(){if(timer!==null)clearTimeout(timer);timer=null;play.textContent="▶ Смотреть";play.setAttribute("aria-pressed","false");}
function tick(){index=(index+1)%data.times.length;draw();timer=setTimeout(tick,Number(q("speed").value));}
function step(delta){pause();index=Math.max(0,Math.min(data.times.length-1,index+delta));draw();}
play.onclick=()=>{if(timer!==null){pause();return;}if(data.times.length<2)return;play.textContent="Ⅱ Пауза";play.setAttribute("aria-pressed","true");timer=setTimeout(tick,Number(q("speed").value));};
q("previous").onclick=()=>step(-1);q("next").onclick=()=>step(1);range.oninput=()=>{pause();index=Number(range.value);draw();};layer.onchange=draw;
q("native").onchange=()=>q("stage").classList.toggle("native",q("native").checked);
document.addEventListener("visibilitychange",()=>{if(document.hidden)pause();});play.disabled=data.times.length<2;draw();
</script></body></html>'''
