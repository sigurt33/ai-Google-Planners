"""
НейроРитм — Streamlit Web UI
Запуск: streamlit run app.py
"""
from __future__ import annotations
import json
import sys
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import streamlit as st

# ── Конфигурация страницы ─────────────────────────────────────────────────
st.set_page_config(
    page_title="НейроРитм",
    page_icon="📅",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── CSS ───────────────────────────────────────────────────────────────────
st.markdown("""
<style>
  .block-container { padding-top: 1.5rem; }
  .stTabs [data-baseweb="tab-list"] { gap: 8px; }
  .stTabs [data-baseweb="tab"] { padding: 8px 20px; border-radius: 8px 8px 0 0; }
  .task-card {
    background: #f8f9fa; border-radius: 10px; padding: 12px 16px;
    margin-bottom: 8px; border-left: 4px solid #4A90D9;
  }
  .task-card.q1 { border-left-color: #e74c3c; }
  .task-card.q2 { border-left-color: #27ae60; }
  .task-card.q3 { border-left-color: #f39c12; }
  .task-card.q4 { border-left-color: #95a5a6; }
  .metric-card {
    background: white; border-radius: 10px; padding: 16px;
    text-align: center; box-shadow: 0 1px 4px rgba(0,0,0,.08);
  }
  .status-ok   { color: #27ae60; font-weight: 600; }
  .status-warn { color: #f39c12; font-weight: 600; }
  .status-err  { color: #e74c3c; font-weight: 600; }
</style>
""", unsafe_allow_html=True)

# ── Инициализация session state ───────────────────────────────────────────
def _init_state():
    defaults = {
        "tasks": [],
        "plan": [],
        "created_events": [],
        "weekly_review": "",
        "html_path": "",
        "calendar_ok": False,
        "prefs": None,
        "log": [],
        "task_inputs": [""] * 5,
        "followup_inputs": [""] * 3,    # поля для задач на следующую неделю
        "done_tasks": set(),            # множество title задач, отмеченных выполненными
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

_init_state()


def _log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    st.session_state.log.append(f"[{ts}] {msg}")


# ── Загрузка модулей планировщика ─────────────────────────────────────────
@st.cache_resource(show_spinner=False)
def load_planner_modules():
    try:
        from planner.config import PREFS, BIORHYTHM
        from planner.calendar_agent import CalendarAgent
        from planner.task_processor import sort_tasks, resolve_dependencies
        from planner.agents import TaskMaster, Scheduler, CalendarExecutor, Reviewer
        from planner.html_report import generate_html
        cal = CalendarAgent()
        return dict(
            PREFS=PREFS, BIORHYTHM=BIORHYTHM, cal=cal,
            task_master=TaskMaster(), scheduler=Scheduler(cal),
            executor=CalendarExecutor(cal), reviewer=Reviewer(cal),
            generate_html=generate_html,
            sort_tasks=sort_tasks, resolve_dependencies=resolve_dependencies,
            ok=True, error=None,
        )
    except Exception as e:
        return dict(ok=False, error=str(e))


# ── Sidebar ───────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("## 🧠 НейроРитм")
    st.markdown("---")

    mods = load_planner_modules()
    if mods["ok"]:
        from planner.llm import active_provider, active_model
        provider = active_provider()
        model    = active_model()
        st.success("Google Calendar подключён ✓")
        st.caption(f"🤖 LLM: `{provider}` / `{model}`")
        st.session_state.calendar_ok = True
        prefs = mods["PREFS"]
    else:
        st.error(f"Ошибка подключения:\n{mods['error']}")
        st.info("Запустите `python setup_oauth.py` для настройки")
        prefs = None

    st.markdown("---")
    st.markdown("### ⚙️ Профиль энергии")
    if prefs:
        for peak in prefs.energy_peaks:
            color = {"high": "🟢", "medium": "🟡", "low": "🔴", "none": "⛔"}.get(peak.level, "•")
            st.markdown(f"{color} `{peak.start}–{peak.end}` {peak.label}")

    st.markdown("---")
    st.markdown("### 📋 Логи")
    if st.session_state.log:
        log_text = "\n".join(st.session_state.log[-20:])
        st.code(log_text, language=None)
    if st.button("Очистить логи", key="sidebar_clear_logs"):
        st.session_state.log = []


# ── Заголовок ─────────────────────────────────────────────────────────────
now        = datetime.now()
week_start = now - timedelta(days=now.weekday())
week_end   = week_start + timedelta(days=4)

st.markdown(
    f"## 🧠 НейроРитм &nbsp; "
    f"<span style='font-size:.85rem;color:#888;font-weight:400'>"
    f"Неделя {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}</span>",
    unsafe_allow_html=True,
)

# ── Вкладки ───────────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "➕ Задачи", "📊 План недели", "📆 Calendar", "📋 Обзор", "⚙️ Настройки"
])


# ══════════════════════════════════════════════════════════════════════════
# TAB 1 — Ввод задач
# ══════════════════════════════════════════════════════════════════════════
with tab1:
    st.markdown("### Введите задачи на неделю")
    st.markdown(
        "Добавляйте по одной задаче в каждое поле. "
        "Указывайте дедлайны, контекст, срочность — например: *«Исправить баг — срочно, 2 часа»*"
    )

    # ── Поля ввода задач ──────────────────────────────────────────────────
    inputs = st.session_state["task_inputs"]
    updated = []
    for i, val in enumerate(inputs):
        v = st.text_input(
            f"Задача {i+1}",
            value=val,
            key=f"task_field_{i}",
            placeholder="Описание задачи, дедлайн, длительность...",
            max_chars=150,
        )
        updated.append(v)
    st.session_state["task_inputs"] = updated

    add_col, remove_col, _ = st.columns([1, 1, 4])
    with add_col:
        if st.button("➕ Добавить поле", use_container_width=True, key="tab1_add_field"):
            st.session_state["task_inputs"].append("")
            st.rerun()
    with remove_col:
        if st.button("➖ Убрать поле", use_container_width=True, key="tab1_remove_field",
                     disabled=len(st.session_state["task_inputs"]) <= 1):
            st.session_state["task_inputs"].pop()
            st.rerun()

    st.markdown("---")

    # Собираем непустые задачи в один текст для TaskMaster
    raw_input = "\n".join(v.strip() for v in st.session_state["task_inputs"] if v.strip())

    col_a, col_b, _ = st.columns([1, 1, 2])
    with col_a:
        parse_btn = st.button("🔍 Разобрать задачи", type="primary", use_container_width=True,
                              disabled=not mods["ok"] or not raw_input, key="tab1_parse")
    with col_b:
        clear_btn = st.button("🗑 Очистить все", use_container_width=True, key="tab1_clear")

    if clear_btn:
        st.session_state.tasks = []
        st.session_state.plan  = []
        st.session_state["task_inputs"] = [""] * 5
        _log("Список задач очищен")
        st.rerun()

    if parse_btn and raw_input:
        if not mods["ok"]:
            st.error("Сначала настройте подключение к Google Calendar")
        else:
            with st.spinner("Разбираю задачи..."):
                try:
                    task_master = mods["task_master"]
                    n_lines = len([l for l in raw_input.splitlines() if l.strip()])
                    tasks = task_master.run(raw_input)
                    st.session_state.tasks = tasks
                    import math
                    n_batches = math.ceil(n_lines / 4)
                    _log(f"Разобрано задач: {len(tasks)} из {n_lines} (батчей: {n_batches})")
                    st.success(f"Найдено и приоритизировано задач: {len(tasks)}")
                except Exception as e:
                    st.error(f"Ошибка: {e}")
                    _log(f"Ошибка парсинга: {e}")

    # Показать список задач
    if st.session_state.tasks:
        st.markdown("---")
        st.markdown(f"### Задачи ({len(st.session_state.tasks)})")

        sort_tasks     = mods["sort_tasks"]
        sorted_display = st.session_state.tasks[:]

        q_labels = {
            "urgent_important":       ("🔴 Q1", "q1", "Срочно + Важно"),
            "not_urgent_important":   ("🟢 Q2", "q2", "Не срочно + Важно"),
            "urgent_not_important":   ("🟡 Q3", "q3", "Срочно + Не важно"),
            "not_urgent_not_important": ("⚪ Q4", "q4", "Не срочно + Не важно"),
        }
        type_emoji = {"deep_work": "🧠", "meeting": "👥", "admin": "📋",
                      "shallow": "⚡", "personal": "🏃"}

        for i, task in enumerate(sorted_display):
            ql, qc, qname = q_labels.get(task.quadrant.value, ("•", "", ""))
            emoji = type_emoji.get(task.task_type.value, "•")
            deadline_str = f" · ⏰ {task.deadline.strftime('%d.%m %H:%M')}" if task.deadline else ""
            deps_str     = f" · 🔗 {', '.join(task.depends_on)}" if task.depends_on else ""

            st.markdown(
                f'<div class="task-card {qc}">'
                f'<b>{i+1}. {emoji} {task.title}</b> &nbsp; '
                f'<span style="font-size:.8rem;color:#666">'
                f'{ql} {qname} · ⏱ {task.duration_minutes}м · '
                f'★ {task.priority_score:.2f}{deadline_str}{deps_str}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )


# ══════════════════════════════════════════════════════════════════════════
# TAB 2 — План недели
# ══════════════════════════════════════════════════════════════════════════
with tab2:
    st.markdown("### 📊 План недели")

    if not st.session_state.tasks:
        st.info("Сначала введите и разберите задачи на вкладке **➕ Задачи**")
    else:
        col1, col2, col3 = st.columns(3)
        with col1:
            reschedule = st.checkbox("Удалить старые [AI]-события перед планированием",
                                     key="tab2_reschedule")
        with col2:
            dry_run = st.checkbox("Dry-run (только показать план)", value=True,
                                  key="tab2_dry_run")
        with col3:
            build_btn = st.button("🗓 Построить план", type="primary", use_container_width=True,
                                  disabled=not mods["ok"], key="tab2_build")

        if build_btn:
            with st.spinner("Строю оптимальный план..."):
                try:
                    scheduler = mods["scheduler"]
                    executor  = mods["executor"]
                    reviewer  = mods["reviewer"]

                    if reschedule:
                        cleared = executor.clear_week(week_start)
                        _log(f"Удалено старых событий: {cleared}")
                        st.toast(f"Удалено {cleared} старых [AI]-событий")

                    plan = scheduler.build_plan(st.session_state.tasks, week_start)
                    st.session_state.plan = plan
                    placed_n = len([p for p in plan if not p.get('unplaced')])
                    total_n  = len(st.session_state.tasks)
                    _log(f"План построен: {placed_n} / {total_n} задач (в plan dict: {len(plan)})")

                    # Валидация
                    ok, warnings = reviewer.validate_plan(plan)
                    if warnings:
                        for w in warnings:
                            st.warning(w)

                except Exception as e:
                    st.error(f"Ошибка построения плана: {e}")
                    _log(f"Ошибка плана: {e}")

        if st.session_state.plan:
            plan = st.session_state.plan
            reserve  = [p for p in plan if p.get("reserve")]
            placed   = [p for p in plan if not p.get("unplaced") and p.get("start") and not p.get("reserve")]
            unplaced = [p for p in plan if p.get("unplaced") and not p.get("backlog")]
            backlog_items = [p for p in plan if p.get("backlog")]

            # Метрики (placed = рабочие задачи, reserve отдельно)
            total_m  = sum((p["end"] - p["start"]).seconds // 60 for p in placed + reserve)
            deep_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "deep_work")
            meet_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "meeting")
            load_pct = round(total_m / (5 * 10 * 60) * 100)

            st.markdown("---")
            m1, m2, m3, m4, m5 = st.columns(5)
            total_tasks = len(st.session_state.tasks)
            m1.metric("Задач в плане",  f"{len(placed) + len(reserve)} / {total_tasks}")
            m2.metric("Deep Work",       f"{deep_m//60}ч {deep_m%60}м")
            m3.metric("Встречи",         f"{meet_m//60}ч {meet_m%60}м")
            m4.metric("Загрузка",        f"{load_pct}%",
                      delta="⚠ > 85%" if load_pct > 85 else "OK",
                      delta_color="inverse" if load_pct > 85 else "normal")
            m5.metric("Не размещено",    f"{len(unplaced)} (+{len(backlog_items)} Q4)",
                      delta="есть!" if unplaced else "нет",
                      delta_color="inverse" if unplaced else "normal")

            # Визуальная таблица плана по дням (только рабочие задачи, без резерва)
            st.markdown("---")
            days: dict[str, list] = {}
            for p in placed:
                key = p["start"].strftime("%A %d.%m")
                days.setdefault(key, []).append(p)

            type_colors = {
                "deep_work": "#4A90D9", "meeting": "#F5A623",
                "admin": "#9B9B9B",     "shallow": "#7ED321", "personal": "#D0021B",
            }
            type_emoji = {"deep_work":"🧠","meeting":"👥","admin":"📋","shallow":"⚡","personal":"🏃"}

            for day_name, items in sorted(days.items()):
                st.markdown(f"**{day_name}**")
                for it in sorted(items, key=lambda x: x["start"]):
                    color = type_colors.get(it["task_type"], "#ccc")
                    emoji = type_emoji.get(it["task_type"], "•")
                    score_bar = "█" * round(it["score"] * 5) + "░" * (5 - round(it["score"] * 5))
                    buf_note  = " +буфер" if it.get("needs_buffer") else ""
                    is_done   = it["title"] in st.session_state.done_tasks

                    chk_col, info_col = st.columns([0.05, 0.95])
                    with chk_col:
                        new_done = st.checkbox(
                            "✓", value=is_done, key=f"done_{it['title']}_{it['start'].isoformat()}",
                            label_visibility="collapsed",
                        )
                        if new_done and not is_done:
                            st.session_state.done_tasks.add(it["title"])
                            task_obj = it.get("task")
                            ev_id = getattr(task_obj, "calendar_event_id", None) if task_obj else None
                            if ev_id:
                                try:
                                    mods["cal"].update_event(ev_id, summary=f"✅ {it['title']}")
                                    _log(f"Отмечено выполненным: {it['title']}")
                                except Exception as ex:
                                    _log(f"Не удалось обновить событие: {ex}")
                        elif not new_done and is_done:
                            st.session_state.done_tasks.discard(it["title"])
                            task_obj = it.get("task")
                            ev_id = getattr(task_obj, "calendar_event_id", None) if task_obj else None
                            if ev_id:
                                try:
                                    mods["cal"].update_event(ev_id, summary=f"[AI] {it['title']}")
                                except Exception:
                                    pass
                    with info_col:
                        title_style = "text-decoration:line-through;opacity:.5" if is_done else ""
                        st.markdown(
                            f'<div style="display:flex;align-items:center;gap:10px;'
                            f'padding:6px 12px;margin:2px 0;border-radius:6px;'
                            f'background:{color}22;border-left:4px solid {color};{title_style}">'
                            f'<span style="color:{color};font-size:.8rem;min-width:110px">'
                            f'{it["start"].strftime("%H:%M")}–{it["end"].strftime("%H:%M")}</span>'
                            f'<span style="font-weight:600">{emoji} {it["title"]}{buf_note}</span>'
                            f'<span style="margin-left:auto;font-size:.75rem;color:#888">'
                            f'{score_bar} {it["score"]:.1f}</span>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )

            backlog  = [p for p in plan if p.get("unplaced") and p.get("backlog")]
            skipped  = [p for p in plan if p.get("unplaced") and not p.get("backlog")]
            reserve  = [p for p in plan if p.get("reserve")]

            if reserve:
                st.markdown("---")
                st.markdown("**🗓 Резервные блоки — Q4 задачи**")
                for p in reserve:
                    day_label = p["start"].strftime("%A %d.%m")
                    emoji = type_emoji.get(p["task_type"], "•")
                    st.markdown(
                        f'<div style="display:flex;align-items:center;gap:10px;'
                        f'padding:8px 14px;margin:3px 0;border-radius:6px;'
                        f'background:#6C3483;color:white">'
                        f'<span style="font-size:.8rem;min-width:160px;opacity:.85">'
                        f'{day_label} {p["start"].strftime("%H:%M")}–{p["end"].strftime("%H:%M")}</span>'
                        f'<span style="font-weight:600">{emoji} {p["title"]}</span>'
                        f'<span style="margin-left:auto;font-size:.75rem;opacity:.7">резерв</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

            if skipped:
                st.markdown("---")
                st.warning(f"**Не удалось разместить — нет свободного слота ({len(skipped)}):**")
                for p in skipped:
                    st.markdown(f"  • {p['title']}")

            if backlog:
                st.markdown("---")
                st.info(
                    f"**📥 Бэклог — Q4 задачи ({len(backlog)}):** не влезли даже в резервные окна. "
                    "Если это важно — уточните приоритет при вводе задач."
                )
                for p in backlog:
                    st.markdown(f"  • ~~{p['title']}~~")

            # Кнопки действий
            st.markdown("---")
            col_a, col_b, col_c = st.columns(3)

            with col_a:
                if st.button("📅 Записать в Calendar", type="primary",
                             use_container_width=True, disabled=not mods["ok"],
                             key="tab2_write_cal"):
                    with st.spinner("Создаю события в Google Calendar..."):
                        try:
                            created = mods["executor"].execute_plan(plan)
                            st.session_state.created_events = created
                            st.success(f"✓ Создано событий: {len(created)}")
                            _log(f"Создано событий в Calendar: {len(created)}")
                        except Exception as e:
                            st.error(f"Ошибка: {e}")

            with col_b:
                if st.button("📄 Сохранить HTML-план", use_container_width=True, key="tab2_save_html"):
                    try:
                        summary = (
                            f"Задач: {len(placed)}/{len(plan)} · "
                            f"Deep Work: {deep_m//60}ч · "
                            f"Загрузка: {load_pct}%"
                        )
                        html_path = mods["generate_html"](plan, week_start, summary_text=summary)
                        st.session_state.html_path = html_path
                        st.success(f"HTML сохранён: {html_path}")
                        _log(f"HTML сохранён: {html_path}")
                    except Exception as e:
                        st.error(f"Ошибка: {e}")

            with col_c:
                if st.session_state.html_path and st.button("🌐 Открыть в браузере", use_container_width=True, key="tab2_open_html"):
                    path = st.session_state.html_path.replace("\\", "/")
                    webbrowser.open(f"file:///{path}")

            # Встроенный HTML-предпросмотр
            if st.session_state.html_path and Path(st.session_state.html_path).exists():
                st.markdown("---")
                with st.expander("🔍 HTML-предпросмотр", expanded=False):
                    html_content = Path(st.session_state.html_path).read_text(encoding="utf-8")
                    st.components.v1.html(html_content, height=700, scrolling=True)


# ══════════════════════════════════════════════════════════════════════════
# TAB 3 — Calendar
# ══════════════════════════════════════════════════════════════════════════
with tab3:
    st.markdown("### 📆 Google Calendar")

    if not mods["ok"]:
        st.error("Google Calendar не подключён. Запустите `python setup_oauth.py`")
    else:
        col1, col2 = st.columns([1, 3])
        with col1:
            view_days = st.selectbox("Период", ["Сегодня", "Эта неделя", "Следующие 7 дней", "Этот месяц"],
                                     key="tab3_period")
            show_btn  = st.button("🔄 Загрузить события", use_container_width=True, key="tab3_load")

        if show_btn or "calendar_events" not in st.session_state:
            periods = {
                "Сегодня":           (now.replace(hour=0,minute=0), now.replace(hour=23,minute=59)),
                "Эта неделя":        (week_start, week_start + timedelta(days=6)),
                "Следующие 7 дней":  (now, now + timedelta(days=7)),
                "Этот месяц":        (now.replace(day=1), (now.replace(day=28) + timedelta(days=4)).replace(day=1)),
            }
            t_min, t_max = periods[view_days]

            with st.spinner("Загружаю события..."):
                try:
                    cal    = mods["cal"]
                    events = cal.list_events(t_min, t_max)
                    st.session_state["calendar_events"] = events
                    _log(f"Загружено событий: {len(events)}")
                except Exception as e:
                    err = str(e)
                    if "Unable to find the server" in err or "getaddrinfo" in err:
                        st.warning("⚠️ Google Calendar недоступен — проверьте соединение или используйте VPN")
                    else:
                        st.error(f"Ошибка: {e}")
                    st.session_state["calendar_events"] = []
                    _log(f"Ошибка загрузки Calendar: {e}")

        events = st.session_state.get("calendar_events", [])
        if events:
            st.markdown(f"**Найдено событий: {len(events)}**")
            ai_events = [e for e in events if (e.get("summary","")).startswith("[AI]")]
            if ai_events:
                st.info(f"Из них запланировано AI: {len(ai_events)}")

            for ev in events:
                title  = ev.get("summary", "(без названия)")
                start  = ev["start"].get("dateTime", ev["start"].get("date", ""))
                end    = ev["end"].get("dateTime",   ev["end"].get("date", ""))
                is_ai  = title.startswith("[AI]")
                color  = "#4A90D933" if is_ai else "#f8f9fa"
                border = "#4A90D9"   if is_ai else "#dee2e6"

                try:
                    s = datetime.fromisoformat(start)
                    e = datetime.fromisoformat(end)
                    time_str = f"{s.strftime('%d.%m %H:%M')}–{e.strftime('%H:%M')}"
                    dur_min  = int((e - s).total_seconds() // 60)
                    dur_str  = f"{dur_min}м"
                except Exception:
                    time_str = start
                    dur_str  = ""

                ai_badge = ' <span style="font-size:.7rem;background:#4A90D9;color:white;padding:1px 6px;border-radius:4px">AI</span>' if is_ai else ""
                st.markdown(
                    f'<div style="padding:8px 14px;margin:3px 0;border-radius:8px;'
                    f'background:{color};border:1px solid {border}">'
                    f'<b>{title}</b>{ai_badge}'
                    f'<span style="float:right;font-size:.8rem;color:#666">{time_str} · {dur_str}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        else:
            st.info("Нет событий за выбранный период")

        # FreeBusy
        st.markdown("---")
        st.markdown("#### 🕐 Свободные слоты сегодня")
        col_a, col_b = st.columns(2)
        with col_a:
            dur = st.slider("Минимальная длительность (мин)", 30, 180, 60, 15, key="tab3_dur")
        with col_b:
            if st.button("Найти свободные слоты", use_container_width=True, key="tab3_freebusy"):
                with st.spinner("Запрашиваю FreeBusy..."):
                    try:
                        cal   = mods["cal"]
                        t_min = now.replace(hour=8, minute=0, second=0, microsecond=0)
                        t_max = now.replace(hour=18, minute=0, second=0, microsecond=0)
                        free  = cal.get_free_slots_freebusy(t_min, t_max, dur)
                        if free:
                            for s, e in free:
                                mins = int((e-s).total_seconds()//60)
                                st.success(f"🟢 {s.strftime('%H:%M')}–{e.strftime('%H:%M')} ({mins}м)")
                        else:
                            st.warning("Нет свободных слотов нужной длительности")
                        _log(f"Свободных слотов ({dur}м): {len(free)}")
                    except Exception as e:
                        err = str(e)
                        if "Unable to find the server" in err or "Name or service not known" in err or "getaddrinfo" in err:
                            st.warning("⚠️ Google API недоступен — проверьте интернет-соединение или используйте VPN")
                        else:
                            st.error(f"Ошибка FreeBusy: {e}")
                        _log(f"Ошибка FreeBusy: {e}")


# ══════════════════════════════════════════════════════════════════════════
# TAB 4 — Еженедельный обзор
# ══════════════════════════════════════════════════════════════════════════
with tab4:
    st.markdown("### 📋 Еженедельный обзор")

    if not mods["ok"]:
        st.error("Google Calendar не подключён")
    else:
        col1, col2 = st.columns([1, 3])
        with col1:
            review_btn = st.button("🔍 Сгенерировать обзор", type="primary",
                                   use_container_width=True, key="tab4_review")

        if review_btn:
            with st.spinner("Анализирую прошлую неделю..."):
                try:
                    reviewer = mods["reviewer"]
                    report   = reviewer.weekly_review()
                    st.session_state.weekly_review = report
                    _log("Еженедельный обзор сгенерирован")
                except Exception as e:
                    st.error(f"Ошибка: {e}")
                    _log(f"Ошибка обзора: {e}")

        if st.session_state.weekly_review:
            st.markdown("---")
            st.markdown(st.session_state.weekly_review)

            # ── Экспорт ───────────────────────────────────────────────────
            st.markdown("---")
            st.markdown("#### 📤 Экспорт обзора")
            exp_col1, exp_col2, exp_col3 = st.columns(3)

            with exp_col1:
                if st.button("📓 Экспорт в Notion", use_container_width=True, key="tab4_notion"):
                    with st.spinner("Экспортирую в Notion..."):
                        try:
                            from planner.exporters import NotionExporter, review_to_markdown
                            title   = f"Обзор недели {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}"
                            content = review_to_markdown(title, st.session_state.weekly_review, week_start)
                            exp     = NotionExporter()
                            url     = exp.export_review(title, content)
                            st.success(f"✓ Создана страница Notion")
                            st.markdown(f"[Открыть в Notion]({url})")
                            _log(f"Notion export: {url}")
                        except ValueError as e:
                            st.error(str(e))
                            st.info("Добавьте NOTION_TOKEN и NOTION_PARENT_PAGE_ID в файл .env")
                        except Exception as e:
                            st.error(f"Ошибка: {e}")
                            _log(f"Notion export error: {e}")

            with exp_col2:
                if st.button("📄 Экспорт в Google Docs", use_container_width=True, key="tab4_gdocs"):
                    with st.spinner("Создаю документ Google Docs..."):
                        try:
                            from planner.exporters import GoogleDocsExporter, review_to_markdown
                            title   = f"Обзор недели {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}"
                            content = review_to_markdown(title, st.session_state.weekly_review, week_start)
                            exp     = GoogleDocsExporter()
                            url     = exp.export_review(title, content)
                            st.success(f"✓ Документ создан")
                            st.markdown(f"[Открыть в Google Docs]({url})")
                            _log(f"GDocs export: {url}")
                        except Exception as e:
                            st.error(f"Ошибка: {e}")
                            st.info("При первом экспорте откроется браузер для авторизации Google Docs")
                            _log(f"GDocs export error: {e}")

            with exp_col3:
                # Скачать как Markdown-файл
                from planner.exporters import review_to_markdown as _rtm
                title_dl = f"Обзор недели {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}"
                md_content = _rtm(title_dl, st.session_state.weekly_review, week_start)
                st.download_button(
                    "⬇️ Скачать .md",
                    data=md_content.encode("utf-8"),
                    file_name=f"review_{week_start.strftime('%Y_%m_%d')}.md",
                    mime="text/markdown",
                    use_container_width=True,
                    key="tab4_download_md",
                )

            # Экспорт плана (если есть)
            if st.session_state.plan:
                st.markdown("#### 📤 Экспорт плана недели")
                plan_exp1, plan_exp2, plan_exp3 = st.columns(3)

                with plan_exp1:
                    if st.button("📓 План → Notion", use_container_width=True, key="tab4_plan_notion"):
                        with st.spinner("Экспортирую план в Notion..."):
                            try:
                                from planner.exporters import NotionExporter, _plan_to_markdown
                                title   = f"План недели {week_start.strftime('%d.%m.%Y')}"
                                content = _plan_to_markdown(st.session_state.plan, week_start)
                                url     = NotionExporter().export_review(title, content)
                                st.success("✓ План → Notion")
                                st.markdown(f"[Открыть]({url})")
                                _log(f"Plan Notion export: {url}")
                            except Exception as e:
                                st.error(f"Ошибка: {e}")

                with plan_exp2:
                    if st.button("📄 План → Google Docs", use_container_width=True, key="tab4_plan_gdocs"):
                        with st.spinner("Создаю документ..."):
                            try:
                                from planner.exporters import GoogleDocsExporter, _plan_to_markdown
                                title   = f"План недели {week_start.strftime('%d.%m.%Y')}"
                                content = _plan_to_markdown(st.session_state.plan, week_start)
                                url     = GoogleDocsExporter().export_review(title, content)
                                st.success("✓ План → Google Docs")
                                st.markdown(f"[Открыть]({url})")
                                _log(f"Plan GDocs export: {url}")
                            except Exception as e:
                                st.error(f"Ошибка: {e}")

                with plan_exp3:
                    from planner.exporters import _plan_to_markdown as _ptm
                    plan_md = _ptm(st.session_state.plan, week_start)
                    st.download_button(
                        "⬇️ Скачать план .md",
                        data=plan_md.encode("utf-8"),
                        file_name=f"plan_{week_start.strftime('%Y_%m_%d')}.md",
                        mime="text/markdown",
                        use_container_width=True,
                        key="tab4_download_plan_md",
                    )

            st.markdown("---")
            st.markdown("#### Добавить задачи на следующую неделю")

            fu_inputs = st.session_state["followup_inputs"]
            fu_updated = []
            for i, val in enumerate(fu_inputs):
                v = st.text_input(
                    f"Задача {i+1}",
                    value=val,
                    key=f"fu_field_{i}",
                    placeholder="Описание задачи, дедлайн, длительность...",
                    max_chars=150,
                )
                fu_updated.append(v)
            st.session_state["followup_inputs"] = fu_updated

            fu_a, fu_b, _ = st.columns([1, 1, 2])
            with fu_a:
                if st.button("➕ Добавить поле", use_container_width=True, key="tab4_add_field"):
                    st.session_state["followup_inputs"].append("")
                    st.rerun()
            with fu_b:
                if st.button("➖ Убрать поле", use_container_width=True, key="tab4_remove_field",
                             disabled=len(st.session_state["followup_inputs"]) <= 1):
                    st.session_state["followup_inputs"].pop()
                    st.rerun()

            followup = "\n".join(v.strip() for v in st.session_state["followup_inputs"] if v.strip())
            if st.button("📥 Добавить в задачи", type="primary", key="tab4_add",
                         disabled=not followup):
                with st.spinner("Разбираю задачи..."):
                    try:
                        new_tasks = mods["task_master"].run(followup)
                        st.session_state.tasks.extend(new_tasks)
                        st.session_state["followup_inputs"] = [""] * 3
                        st.success(f"Добавлено задач: {len(new_tasks)} (перейдите на вкладку «Задачи»)")
                        _log(f"Добавлено задач из обзора: {len(new_tasks)}")
                    except Exception as e:
                        st.error(f"Ошибка: {e}")


# ══════════════════════════════════════════════════════════════════════════
# TAB 5 — Настройки
# ══════════════════════════════════════════════════════════════════════════
with tab5:
    st.markdown("### ⚙️ Настройки пользователя")

    prefs_path = Path("user_preferences.json")

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("#### 👤 Профиль")
        if prefs:
            chronotype = st.selectbox(
                "Хронотип",
                ["morning", "intermediate", "evening"],
                index=["morning","intermediate","evening"].index(prefs.chronotype),
                help="morning = жаворонок, evening = сова",
                key="tab5_chronotype",
            )
            timezone = st.text_input("Часовой пояс", value=prefs.timezone, key="tab5_timezone")

            st.markdown("#### ⚡ Пики энергии")
            for i, peak in enumerate(prefs.energy_peaks):
                c1, c2, c3 = st.columns(3)
                c1.text_input(f"Начало {i+1}", value=peak.start, key=f"peak_s_{i}")
                c2.text_input(f"Конец {i+1}",  value=peak.end,   key=f"peak_e_{i}")
                c3.selectbox(f"Уровень {i+1}", ["high","medium","low","none"],
                             index=["high","medium","low","none"].index(peak.level),
                             key=f"peak_l_{i}")

    with col2:
        st.markdown("#### 🏠 Защищённые слоты")
        if prefs:
            for i, slot in enumerate(prefs.family_slots):
                c1, c2 = st.columns(2)
                c1.text_input(f"Начало семьи {i+1}", value=slot.start, key=f"fam_s_{i}")
                c2.text_input(f"Конец семьи {i+1}",  value=slot.end,   key=f"fam_e_{i}")

        st.markdown("#### 📅 Настройки планирования")
        if prefs:
            max_load = st.slider("Макс. загрузка дня (%)", 50, 100,
                                 prefs.planning.max_daily_load_pct, 5, key="tab5_max_load")
            ask_clarif = st.checkbox("Задавать уточняющие вопросы",
                                     value=prefs.planning.ask_clarifications,
                                     key="tab5_ask_clarif")
            auto_sched = st.checkbox("Автоматически писать в Calendar (без подтверждения)",
                                     value=prefs.planning.auto_schedule,
                                     key="tab5_auto_sched")
            review_day = st.selectbox(
                "День еженедельного обзора",
                ["monday","tuesday","wednesday","thursday","friday"],
                index=["monday","tuesday","wednesday","thursday","friday"].index(
                    prefs.planning.weekly_review_day),
                key="tab5_review_day",
            )

    st.markdown("---")

    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("💾 Сохранить настройки", type="primary", use_container_width=True, key="tab5_save"):
            if prefs_path.exists():
                raw = json.loads(prefs_path.read_text(encoding="utf-8"))
                raw["profile"]["chronotype"] = chronotype
                raw["profile"]["timezone"]   = timezone
                if "planning" in raw:
                    raw["planning"]["max_daily_load_pct"]    = max_load
                    raw["planning"]["ask_clarifications"]    = ask_clarif
                    raw["planning"]["auto_schedule"]         = auto_sched
                    raw["planning"]["weekly_review_day"]     = review_day
                prefs_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
                st.success("Настройки сохранены. Перезапустите приложение для применения.")
                _log("Настройки сохранены")

    with col_b:
        with st.expander("📄 Просмотр user_preferences.json"):
            if prefs_path.exists():
                st.code(prefs_path.read_text(encoding="utf-8"), language="json")

    # Информация о подключении
    st.markdown("---")
    st.markdown("#### 🔑 Google OAuth")
    token_path = Path(".google_token.json")
    creds_path = Path("credentials.json")

    c1, c2 = st.columns(2)
    c1.markdown(
        f"credentials.json: {'<span class=\"status-ok\">✓ найден</span>' if creds_path.exists() else '<span class=\"status-err\">✗ не найден</span>'}",
        unsafe_allow_html=True,
    )
    c2.markdown(
        f"Токен OAuth: {'<span class=\"status-ok\">✓ активен</span>' if token_path.exists() else '<span class=\"status-warn\">⚠ требует setup_oauth.py</span>'}",
        unsafe_allow_html=True,
    )
    if not token_path.exists():
        st.code("python setup_oauth.py", language="bash")
