"""
Тест OAuth и базовой функциональности планировщика.
Запуск: python test_oauth.py

Тест 1 — без credentials.json: проверяет логику задач и биоритм (не требует сети).
Тест 2 — с credentials.json: проверяет реальный доступ к Google Calendar.
"""
from __future__ import annotations
import sys
from datetime import datetime, timedelta
from pathlib import Path


def separator(title: str) -> None:
    print(f"\n{'─' * 55}")
    print(f"  {title}")
    print('─' * 55)


# ══════════════════════════════════════════════════════════
# ТЕСТ 1 — Логика без Calendar (всегда работает)
# ══════════════════════════════════════════════════════════

def test_task_processor() -> bool:
    separator("Тест 1а: Приоритизация задач")
    from planner.task_processor import Task, Quadrant, TaskType, sort_tasks, resolve_dependencies

    now = datetime.now()
    tasks = [
        Task("Написать спецификацию",  90, quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK),
        Task("Ответить на email",       20, quadrant=Quadrant.Q3, task_type=TaskType.ADMIN),
        Task("Баг у клиента — срочно", 60, quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK,
             deadline=now + timedelta(hours=6)),
        Task("Соцсети",                15, quadrant=Quadrant.Q4, task_type=TaskType.SHALLOW),
    ]

    sorted_tasks = sort_tasks(tasks, now)
    print("\nПорядок по приоритету:")
    for i, t in enumerate(sorted_tasks, 1):
        print(f"  {i}. [{t.priority_score:.2f}] {t.title} ({t.quadrant.value})")

    assert sorted_tasks[0].title == "Баг у клиента — срочно", "Q1 + дедлайн должен быть первым"
    assert sorted_tasks[-1].title == "Соцсети",               "Q4 должен быть последним"
    print("\n[✓] Приоритизация работает корректно")
    return True


def test_dependencies() -> bool:
    separator("Тест 1б: Разрешение зависимостей")
    from planner.task_processor import Task, Quadrant, TaskType, resolve_dependencies

    tasks = [
        Task("Деплой",         30, depends_on=["Написать тесты"], quadrant=Quadrant.Q1, task_type=TaskType.ADMIN),
        Task("Написать тесты", 60, depends_on=["Написать код"],   quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
        Task("Написать код",   90,                                 quadrant=Quadrant.Q1, task_type=TaskType.DEEP_WORK),
    ]

    ordered = resolve_dependencies(tasks)
    titles  = [t.title for t in ordered]
    print("\nПорядок с зависимостями:", " → ".join(titles))

    assert titles.index("Написать код")   < titles.index("Написать тесты"), "Код должен быть до тестов"
    assert titles.index("Написать тесты") < titles.index("Деплой"),         "Тесты должны быть до деплоя"
    print("[✓] Зависимости разрешены корректно")
    return True


def test_biorhythm() -> bool:
    separator("Тест 1в: Оценка биоритм-слотов")
    from planner.task_processor import Task, Quadrant, TaskType
    from planner.biorhythm import slot_score, best_slot

    deep = Task("Архитектура", 90, quadrant=Quadrant.Q2, task_type=TaskType.DEEP_WORK)
    adm  = Task("Email",       30, quadrant=Quadrant.Q3, task_type=TaskType.ADMIN)

    base = datetime(2026, 5, 13)
    cases = [
        (base.replace(hour=9,  minute=0),  deep, 1.0, "deep work @ 09:00"),
        (base.replace(hour=14, minute=0),  deep, 0.4, "deep work @ 14:00"),
        (base.replace(hour=19, minute=0),  deep, 0.0, "deep work @ 19:00 (защищено)"),
        (base.replace(hour=14, minute=0),  adm,  0.9, "admin @ 14:00"),
        (base.replace(hour=9,  minute=0),  adm,  0.5, "admin @ 09:00 (пик занят deep work)"),
    ]

    print()
    all_ok = True
    for dt, task, expected, label in cases:
        score  = slot_score(dt, task)
        status = "✓" if score == expected else "✗"
        print(f"  {status} {label}: {score} (ожидается {expected})")
        if score != expected:
            all_ok = False

    # Тест best_slot
    now   = datetime.now()
    slots = [
        (now.replace(hour=9,  minute=0), now.replace(hour=12, minute=0)),
        (now.replace(hour=14, minute=0), now.replace(hour=16, minute=0)),
    ]
    best = best_slot(slots, deep)
    assert best is not None and best[0].hour == 9, "Лучший слот для deep work должен быть утром"
    print("  ✓ best_slot выбирает утренний слот для deep work")

    if all_ok:
        print("\n[✓] Биоритм-оценка работает корректно")
    return all_ok


# ══════════════════════════════════════════════════════════
# ТЕСТ 2 — Google Calendar (требует credentials.json)
# ══════════════════════════════════════════════════════════

def test_calendar_auth() -> bool:
    separator("Тест 2а: OAuth авторизация Google Calendar")
    from planner.config import CREDENTIALS_PATH, TOKEN_PATH

    if not CREDENTIALS_PATH.exists():
        print(f"\n[!] credentials.json не найден: {CREDENTIALS_PATH}")
        print("    Запустите setup_oauth.py для настройки OAuth.")
        print("    Пропускаю Calendar-тесты.\n")
        return False

    try:
        from planner.calendar_agent import get_calendar_service
        service = get_calendar_service()
        print(f"\n[✓] OAuth успешен. Токен сохранён: {TOKEN_PATH}")
        return True
    except Exception as e:
        print(f"\n[✗] Ошибка авторизации: {e}")
        return False


def test_calendar_crud(has_auth: bool) -> None:
    if not has_auth:
        print("\n[!] Пропускаю CRUD-тест Calendar (нет авторизации).")
        return

    separator("Тест 2б: Создание и удаление тестового события")
    from planner.calendar_agent import CalendarAgent

    cal   = CalendarAgent()
    now   = datetime.now()
    start = now.replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=1)
    end   = start + timedelta(minutes=30)

    print(f"\nСоздаю тестовое событие на {start.strftime('%Y-%m-%d %H:%M')}...")
    ev = cal.create_event(
        title="[TEST] AI Planner — проверка",
        start=start,
        end=end,
        description="Автоматический тест. Будет удалён.",
        reminders=[5],
        color_id="11",
    )
    event_id = ev["id"]
    print(f"[✓] Создано: {ev.get('htmlLink', event_id)}")

    print("Удаляю тестовое событие...")
    cal.delete_event(event_id)
    print("[✓] Удалено")


def test_recurring(has_auth: bool) -> None:
    if not has_auth:
        print("\n[!] Пропускаю тест recurring (нет авторизации).")
        return

    separator("Тест 2в: Создание и удаление recurring события")
    from planner.calendar_agent import CalendarAgent

    cal   = CalendarAgent()
    now   = datetime.now()
    # Ставим на следующий понедельник в 09:00
    days_until_monday = (7 - now.weekday()) % 7 or 7
    start = (now + timedelta(days=days_until_monday)).replace(hour=9, minute=0, second=0, microsecond=0)
    end   = start + timedelta(minutes=30)

    print(f"\nСоздаю еженедельное событие (пн 09:00) начиная с {start.strftime('%Y-%m-%d')}...")
    ev = cal.create_recurring_event(
        title="[TEST] Еженедельный стендап",
        start=start,
        end=end,
        rrule="RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=3",
        description="Тест recurring. Будет удалён.",
        reminders=[10],
        color_id="2",
    )
    event_id = ev["id"]
    print(f"[✓] Recurring создан: {ev.get('htmlLink', event_id)}")

    print("Удаляю recurring событие...")
    cal.delete_event(event_id)
    print("[✓] Удалено")


# ══════════════════════════════════════════════════════════
# Запуск всех тестов
# ══════════════════════════════════════════════════════════

def main() -> None:
    print("=" * 55)
    print("  НейроРитм — тест инфраструктуры")
    print("=" * 55)

    # Тесты без сети
    ok1 = test_task_processor()
    ok2 = test_dependencies()
    ok3 = test_biorhythm()

    # Тесты с Google Calendar
    has_auth = test_calendar_auth()
    test_calendar_crud(has_auth)
    test_recurring(has_auth)

    # Итог
    separator("Итог")
    logic_ok = all([ok1, ok2, ok3])
    print(f"\n  Логика планировщика: {'✓ OK' if logic_ok else '✗ ОШИБКИ'}")
    print(f"  Google Calendar:     {'✓ OK' if has_auth else '⚠ требует credentials.json'}")

    if not logic_ok:
        sys.exit(1)

    print("\n  Готово к запуску: python -m planner.main")
    print("=" * 55 + "\n")


if __name__ == "__main__":
    main()
