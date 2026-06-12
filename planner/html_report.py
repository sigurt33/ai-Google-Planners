"""Генератор HTML-артефакта: визуальный недельный план."""
from __future__ import annotations
from datetime import datetime, timedelta
from pathlib import Path

# Цвета по типу задачи
COLORS = {
    "deep_work": "#4A90D9",
    "meeting":   "#F5A623",
    "admin":     "#9B9B9B",
    "shallow":   "#7ED321",
    "personal":  "#D0021B",
    "buffer":    "#E8E8E8",
}

LABELS = {
    "deep_work": "🧠 Deep Work",
    "meeting":   "👥 Встреча",
    "admin":     "📋 Admin",
    "shallow":   "⚡ Shallow",
    "personal":  "🏃 Личное",
    "buffer":    "🔄 Буфер",
}

DAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт"]


def _pct(dt: datetime, day_start_h: int = 8, day_end_h: int = 18) -> float:
    """Позиция события в % от высоты колонки дня."""
    total = (day_end_h - day_start_h) * 60
    mins  = (dt.hour - day_start_h) * 60 + dt.minute
    return max(0.0, min(100.0, mins / total * 100))


def _height_pct(start: datetime, end: datetime, day_start_h: int = 8, day_end_h: int = 18) -> float:
    total = (day_end_h - day_start_h) * 60
    dur   = (end - start).seconds // 60
    return max(2.0, dur / total * 100)


def generate_html(
    plan: list[dict],
    week_start: datetime,
    output_path: Path | None = None,
    summary_text: str = "",
) -> str:
    """Сгенерировать HTML недельного плана и сохранить файл."""
    day_start_h, day_end_h = 8, 18
    hours = list(range(day_start_h, day_end_h + 1))

    # Группируем события по дням
    days: dict[int, list[dict]] = {i: [] for i in range(5)}
    for item in plan:
        if item.get("unplaced") or item["start"] is None:
            continue
        offset = item["start"].weekday()
        if 0 <= offset < 5:
            days[offset].append(item)

    # Строки часовой сетки
    grid_lines = "".join(
        f'<div class="grid-line" style="top:{_pct(datetime.now().replace(hour=h, minute=0), day_start_h, day_end_h):.2f}%">'
        f'<span class="grid-label">{h:02d}:00</span></div>'
        for h in hours
    )

    # Колонки дней
    day_cols = ""
    for i, name in enumerate(DAY_NAMES):
        date = week_start + timedelta(days=i)
        events_html = ""
        for ev in sorted(days[i], key=lambda x: x["start"]):
            top    = _pct(ev["start"], day_start_h, day_end_h)
            height = _height_pct(ev["start"], ev["end"], day_start_h, day_end_h)
            color  = COLORS.get(ev["task_type"], "#ccc")
            label  = LABELS.get(ev["task_type"], ev["task_type"])
            score_stars = "★" * round(ev.get("score", 0) * 3)
            events_html += f"""
            <div class="event" style="top:{top:.2f}%;height:{height:.2f}%;background:{color};"
                 title="{ev['title']} ({ev['start'].strftime('%H:%M')}–{ev['end'].strftime('%H:%M')})">
              <div class="event-title">{ev['title']}</div>
              <div class="event-meta">{ev['start'].strftime('%H:%M')}–{ev['end'].strftime('%H:%M')} {score_stars}</div>
              <div class="event-type">{label}</div>
            </div>"""

        day_cols += f"""
        <div class="day-col">
          <div class="day-header">{name}<br><span class="day-date">{date.strftime('%d.%m')}</span></div>
          <div class="day-body">
            {grid_lines}
            {events_html}
          </div>
        </div>"""

    # Статистика
    placed    = [p for p in plan if not p.get("unplaced") and p.get("start")]
    unplaced  = [p for p in plan if p.get("unplaced")]
    total_min = sum((p["end"] - p["start"]).seconds // 60 for p in placed)
    deep_min  = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "deep_work")
    load_pct  = round(total_min / (5 * 10 * 60) * 100)

    stats = f"""
    <div class="stats">
      <div class="stat"><span class="stat-val">{len(placed)}</span><span class="stat-lbl">Задач в плане</span></div>
      <div class="stat"><span class="stat-val">{len(unplaced)}</span><span class="stat-lbl">Не размещено</span></div>
      <div class="stat"><span class="stat-val">{total_min//60}ч {total_min%60}м</span><span class="stat-lbl">Запланировано</span></div>
      <div class="stat"><span class="stat-val">{deep_min//60}ч {deep_min%60}м</span><span class="stat-lbl">Deep Work</span></div>
      <div class="stat {'stat-warn' if load_pct > 85 else ''}"><span class="stat-val">{load_pct}%</span><span class="stat-lbl">Загрузка недели</span></div>
    </div>"""

    unplaced_html = ""
    if unplaced:
        items = "".join(f"<li>{p['title']}</li>" for p in unplaced)
        unplaced_html = f'<div class="unplaced"><h3>⚠️ Не удалось разместить</h3><ul>{items}</ul></div>'

    summary_html = f'<div class="summary"><h3>📋 Сводка</h3><pre>{summary_text}</pre></div>' if summary_text else ""

    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>AI Weekly Plan — {week_start.strftime('%d.%m.%Y')}</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            background: #f0f2f5; color: #333; }}
    h1   {{ text-align: center; padding: 20px; font-size: 1.4rem; color: #444; }}
    .stats {{ display: flex; justify-content: center; gap: 24px; padding: 12px 20px 20px;
              flex-wrap: wrap; }}
    .stat  {{ background: #fff; border-radius: 12px; padding: 12px 20px; text-align: center;
              box-shadow: 0 1px 4px rgba(0,0,0,.08); min-width: 100px; }}
    .stat-warn {{ background: #fff3cd; }}
    .stat-val  {{ display: block; font-size: 1.5rem; font-weight: 700; color: #2c3e50; }}
    .stat-lbl  {{ display: block; font-size: .72rem; color: #888; margin-top: 2px; }}
    .calendar  {{ display: flex; overflow-x: auto; padding: 0 16px 24px; gap: 4px; }}
    .day-col   {{ flex: 1; min-width: 140px; }}
    .day-header {{ text-align: center; padding: 8px 4px; font-weight: 600;
                   background: #fff; border-radius: 8px 8px 0 0;
                   border-bottom: 2px solid #e8eaf0; font-size: .85rem; }}
    .day-date  {{ font-weight: 400; color: #888; font-size: .75rem; }}
    .day-body  {{ position: relative; height: 600px; background: #fff;
                  border-radius: 0 0 8px 8px; overflow: hidden; }}
    .grid-line {{ position: absolute; left: 0; right: 0; height: 1px;
                  background: #f0f0f0; }}
    .grid-label {{ position: absolute; left: 2px; top: -9px;
                   font-size: .6rem; color: #bbb; }}
    .event     {{ position: absolute; left: 2px; right: 2px; border-radius: 6px;
                  padding: 4px 6px; overflow: hidden; cursor: default;
                  box-shadow: 0 1px 3px rgba(0,0,0,.15); transition: transform .1s; }}
    .event:hover {{ transform: scale(1.02); z-index: 10; }}
    .event-title {{ font-size: .72rem; font-weight: 600; color: #fff;
                    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .event-meta  {{ font-size: .62rem; color: rgba(255,255,255,.85); }}
    .event-type  {{ font-size: .6rem; color: rgba(255,255,255,.7); }}
    .legend {{ display: flex; flex-wrap: wrap; gap: 10px; justify-content: center;
               padding: 12px 16px; }}
    .legend-item {{ display: flex; align-items: center; gap: 5px; font-size: .78rem; }}
    .legend-dot  {{ width: 12px; height: 12px; border-radius: 3px; }}
    .unplaced, .summary {{ margin: 0 16px 16px; background: #fff; border-radius: 10px;
                           padding: 16px; box-shadow: 0 1px 4px rgba(0,0,0,.08); }}
    .unplaced h3, .summary h3 {{ margin-bottom: 8px; font-size: .95rem; }}
    .unplaced ul {{ padding-left: 18px; font-size: .85rem; color: #c0392b; }}
    .summary pre {{ font-size: .8rem; white-space: pre-wrap; color: #555;
                    font-family: inherit; }}
    .footer {{ text-align: center; padding: 12px; font-size: .72rem; color: #aaa; }}
  </style>
</head>
<body>
  <h1>🧠 НейроРитм — неделя {week_start.strftime('%d.%m')}–{(week_start+timedelta(days=4)).strftime('%d.%m.%Y')}</h1>
  {stats}
  <div class="legend">
    {''.join(f'<div class="legend-item"><div class="legend-dot" style="background:{c}"></div>{LABELS[k]}</div>' for k,c in COLORS.items() if k != 'buffer')}
  </div>
  <div class="calendar">{day_cols}</div>
  {unplaced_html}
  {summary_html}
  <div class="footer">Сгенерировано НейроРитм · {datetime.now().strftime('%d.%m.%Y %H:%M')}</div>
</body>
</html>"""

    if output_path is None:
        output_path = Path(__file__).parent.parent / f"weekly_plan_{week_start.strftime('%Y_%m_%d')}.html"

    output_path.write_text(html, encoding="utf-8")
    return str(output_path)
