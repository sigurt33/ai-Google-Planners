"""
Тест планировщика на dummy-данных (без записи в Calendar).
Запуск: python test_dummy.py
"""
from __future__ import annotations
import sys
from datetime import datetime, timedelta
from pathlib import Path

PYTHONIOENCODING = "utf-8"


def sep(title: str) -> None:
    print(f"\n{'─'*55}\n  {title}\n{'─'*55}")


# ══════════════════════════════════════════════════════════
# Тест A: UserPreferences
# ══════════════════════════════════════════════════════════
def test_preferences() -> bool:
    sep("A: Загрузка UserPreferences")
    from planner.config import PREFS, BIORHYTHM
    from datetime import time

    print(f"  Хронотип:      {PREFS.chronotype}")
    print(f"  Часовой пояс:  {PREFS.timezone}")
    print(f"  Рабочие дни:   {PREFS.work_hours.days}")
    print(f"  Deep work:     {BIORHYTHM.deep_work_slots}")
    print(f"  Shallow work:  {BIORHYTHM.shallow_work_slots}")
    print(f"  Защищено:      {BIORHYTHM.protected_slots}")

    # Проверка is_protected
    monday = "monday"
    assert PREFS.is_protected(time(19, 0), monday), "19:00 должно быть защищено"
    assert not PREFS.is_protected(time(9, 0), monday),  "09:00 не должно быть защищено"

    # Проверка energy_level
    assert PREFS.energy_level(time(9,  0)) == "high",   "09:00 — пик"
    assert PREFS.energy_level(time(14, 0)) == "medium", "14:00 — средний"
    assert PREFS.energy_level(time(12, 30)) == "low",   "12:30 — обед, низкий"

    print("\n[✓] UserPreferences загружен и работает корректно")
    return True


# ══════════════════════════════════════════════════════════
# Тест B: Полный pipeline на dummy-задачах
# ══════════════════════════════════════════════════════════
DUMMY_TASKS_RAW = """
1. Написать архитектурный документ для нового модуля авторизации — нужно до пятницы, займёт часа 3
2. Созвониться с Алексеем по дизайну — он ждёт с понедельника, 30 минут
3. Ответить на накопившиеся email (около 15 штук)
4. Исправить критический баг в продакшне — клиент ждёт, срочно!
5. Подготовить презентацию для инвесторов — встреча в четверг
6. Оплатить счёт за хостинг — до конца недели
7. Изучить новый фреймворк FastAPI для будущего проекта
8. Провести 1-on-1 с Мариной (30 минут, можно в любой день)
9. Написать юнит-тесты для модуля авторизации (зависит от п.1)
10. Сделать деплой после тестов (зависит от п.9)
"""


def test_task_processing() -> bool:
    sep("B: Обработка dummy-задач")
    from planner.task_processor import Task, Quadrant, TaskType, sort_tasks, resolve_dependencies

    now = datetime.now()

    # Создаём задачи вручную (имитируем вывод TaskMaster)
    tasks = [
        Task("Написать архитектурный документ", 180, deadline=now + timedelta(days=4),
             quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK),
        Task("Созвон с Алексеем по дизайну", 30,
             quadrant=Quadrant.Q1, task_type=TaskType.MEETING),
        Task("Ответить на email", 45,
             quadrant=Quadrant.Q3, task_type=TaskType.ADMIN),
        Task("Критический баг в продакшне", 60, deadline=now + timedelta(hours=4),
             quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        Task("Презентация для инвесторов", 120, deadline=now + timedelta(days=3),
             quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        Task("Оплатить счёт за хостинг", 10, deadline=now + timedelta(days=5),
             quadrant=Quadrant.Q3, task_type=TaskType.ADMIN),
        Task("Изучить FastAPI", 90,
             quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK),
        Task("1-on-1 с Мариной", 30,
             quadrant=Quadrant.Q3, task_type=TaskType.MEETING),
        Task("Написать юнит-тесты", 90, depends_on=["Написать архитектурный документ"],
             quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        Task("Деплой", 30, depends_on=["Написать юнит-тесты"],
             quadrant=Quadrant.Q1, task_type=TaskType.ADMIN),
    ]

    sorted_tasks = sort_tasks(tasks, now)
    ordered      = resolve_dependencies(sorted_tasks)

    print("\nПорядок задач (после приоритизации + зависимостей):")
    for i, t in enumerate(ordered, 1):
        dep = f" [зависит: {', '.join(t.depends_on)}]" if t.depends_on else ""
        print(f"  {i:2}. [{t.priority_score:.2f}] {t.title}{dep}")

    # Проверки
    titles = [t.title for t in ordered]
    assert titles.index("Написать архитектурный документ") < titles.index("Написать юнит-тесты"), \
        "Архитектура должна быть до тестов"
    assert titles.index("Написать юнит-тесты") < titles.index("Деплой"), \
        "Тесты должны быть до деплоя"
    assert ordered[0].title == "Критический баг в продакшне", \
        "Баг с дедлайном через 4ч должен быть первым"

    print("\n[✓] Приоритизация и зависимости работают корректно")
    return True


# ══════════════════════════════════════════════════════════
# Тест C: Biorhythm scoring + размещение в слотах
# ══════════════════════════════════════════════════════════
def test_scheduling() -> bool:
    sep("C: Biorhythm + размещение слотов")
    from planner.task_processor import Task, Quadrant, TaskType
    from planner.biorhythm import slot_score, best_slot

    base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    deep = Task("Deep Work Task", 90, quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK)
    adm  = Task("Admin Task",     30, quadrant=Quadrant.Q3, task_type=TaskType.ADMIN)

    test_cases = [
        (base.replace(hour=9),  deep, 1.0, "deep @ 09:00 (пик)"),
        (base.replace(hour=14), deep, 0.4, "deep @ 14:00 (спад)"),
        (base.replace(hour=19), deep, 0.0, "deep @ 19:00 (защищено)"),
        (base.replace(hour=14), adm,  0.9, "admin @ 14:00 (хорошо)"),
        (base.replace(hour=9),  adm,  0.5, "admin @ 09:00 (трата пика)"),
    ]

    all_ok = True
    print()
    for dt, task, expected, label in test_cases:
        score  = slot_score(dt, task)
        ok     = score == expected
        all_ok = all_ok and ok
        print(f"  {'✓' if ok else '✗'} {label}: {score} (ожид. {expected})")

    # best_slot выбирает лучший слот
    free_slots = [
        (base.replace(hour=8),  base.replace(hour=12)),
        (base.replace(hour=13), base.replace(hour=17)),
    ]
    best = best_slot(free_slots, deep)
    assert best is not None and best[0].hour == 8, "Deep work должен выбрать утренний слот"
    print("  ✓ best_slot → утренний слот для deep work")

    if all_ok:
        print("\n[✓] Biorhythm scoring работает корректно")
    return all_ok


# ══════════════════════════════════════════════════════════
# Тест D: Scheduler dry-run + HTML генерация
# ══════════════════════════════════════════════════════════
def test_html_generation() -> bool:
    sep("D: HTML-отчёт (без Calendar)")
    from planner.task_processor import Task, Quadrant, TaskType
    from planner.html_report import generate_html

    now        = datetime.now()
    week_start = now - timedelta(days=now.weekday())
    week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)

    # Создаём dummy-план без обращения к Calendar
    dummy_plan = [
        {
            "title": "Критический баг в продакшне",
            "task_type": "deep_work", "quadrant": "urgent_important",
            "start": week_start.replace(hour=8,  minute=0),
            "end":   week_start.replace(hour=9,  minute=0),
            "score": 1.0, "needs_buffer": False,
            "task": Task("Баг", 60, quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        },
        {
            "title": "Презентация для инвесторов",
            "task_type": "deep_work", "quadrant": "urgent_important",
            "start": week_start.replace(hour=9,  minute=15),
            "end":   week_start.replace(hour=11, minute=15),
            "score": 1.0, "needs_buffer": True,
            "task": Task("Презентация", 120, quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        },
        {
            "title": "Созвон с Алексеем",
            "task_type": "meeting", "quadrant": "urgent_important",
            "start": (week_start + timedelta(days=1)).replace(hour=10, minute=0),
            "end":   (week_start + timedelta(days=1)).replace(hour=10, minute=30),
            "score": 0.8, "needs_buffer": False,
            "task": Task("Созвон", 30, quadrant=Quadrant.Q1, task_type=TaskType.MEETING),
        },
        {
            "title": "Написать архитектурный документ",
            "task_type": "deep_work", "quadrant": "not_urgent_important",
            "start": (week_start + timedelta(days=1)).replace(hour=8, minute=0),
            "end":   (week_start + timedelta(days=1)).replace(hour=11, minute=0),
            "score": 1.0, "needs_buffer": True,
            "task": Task("Архитектура", 180, quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK),
        },
        {
            "title": "Ответить на email",
            "task_type": "admin", "quadrant": "urgent_not_important",
            "start": (week_start + timedelta(days=2)).replace(hour=14, minute=0),
            "end":   (week_start + timedelta(days=2)).replace(hour=14, minute=45),
            "score": 0.9, "needs_buffer": False,
            "task": Task("Email", 45, quadrant=Quadrant.Q3, task_type=TaskType.ADMIN),
        },
        {
            "title": "Изучить FastAPI",
            "task_type": "deep_work", "quadrant": "not_urgent_important",
            "start": (week_start + timedelta(days=3)).replace(hour=8, minute=0),
            "end":   (week_start + timedelta(days=3)).replace(hour=9, minute=30),
            "score": 1.0, "needs_buffer": True,
            "task": Task("FastAPI", 90, quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK),
        },
        # Не размещённые
        {"title": "Написать юнит-тесты", "task_type": "deep_work",
         "quadrant": "urgent_important", "start": None, "end": None,
         "score": 0.0, "unplaced": True,
         "task": Task("Тесты", 90, quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK)},
    ]

    summary = (
        "Задач запланировано: 6 / 7\n"
        "Deep Work: 7ч 0м\nВстречи: 0ч 30м\n"
        "Загрузка недели: 48%\n\nНе размещены:\n  • Написать юнит-тесты"
    )

    output = Path("weekly_plan_TEST.html")
    html_path = generate_html(dummy_plan, week_start, output_path=output, summary_text=summary)

    assert Path(html_path).exists(), "HTML файл не создан"
    size = Path(html_path).stat().st_size
    print(f"  HTML создан: {html_path} ({size:,} байт)")
    assert size > 5000, "HTML слишком мал"

    print("[✓] HTML-отчёт сгенерирован корректно")
    return True


# ══════════════════════════════════════════════════════════
# Тест E: FreeBusy API (если есть токен)
# ══════════════════════════════════════════════════════════
def test_freebusy() -> bool:
    sep("E: FreeBusy API")
    token = Path(".google_token.json")
    if not token.exists():
        print("  [!] Токен не найден — пропускаю тест FreeBusy")
        return True

    try:
        from planner.calendar_agent import CalendarAgent
        cal = CalendarAgent()
        now      = datetime.now()
        tomorrow = now + timedelta(days=1)
        busy     = cal.get_freebusy(now, tomorrow)
        free     = cal.get_free_slots_freebusy(now, tomorrow, duration_minutes=60)

        print(f"  Занятых блоков завтра: {len(busy)}")
        print(f"  Свободных 60-мин слотов: {len(free)}")
        for s, e in free[:3]:
            print(f"    {s.strftime('%H:%M')}–{e.strftime('%H:%M')}")

        print("[✓] FreeBusy API работает")
        return True
    except Exception as ex:
        print(f"  [✗] Ошибка FreeBusy: {ex}")
        return False


# ══════════════════════════════════════════════════════════
# Запуск
# ══════════════════════════════════════════════════════════
def main() -> None:
    print("=" * 55)
    print("  НейроРитм — тест на dummy-данных")
    print("=" * 55)

    results = {
        "A: UserPreferences":  test_preferences(),
        "B: Task Processing":  test_task_processing(),
        "C: Biorhythm":        test_scheduling(),
        "D: HTML Report":      test_html_generation(),
        "E: FreeBusy API":     test_freebusy(),
    }

    sep("Итог")
    all_ok = True
    for name, ok in results.items():
        status = "✓ OK" if ok else "✗ ОШИБКА"
        color  = "" if ok else "  ← требует внимания"
        print(f"  {status}  {name}{color}")
        if not ok:
            all_ok = False

    print()
    if all_ok:
        print("  Все тесты пройдены. Запуск: python -m planner.main")
    else:
        print("  Есть ошибки — проверьте вывод выше.")
    print("=" * 55)

    # Открыть HTML если создан
    html = Path("weekly_plan_TEST.html")
    if html.exists():
        import webbrowser
        print(f"\n  Открываю HTML-план: {html.resolve()}")
        webbrowser.open(f"file:///{str(html.resolve()).replace(chr(92), '/')}")

    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
