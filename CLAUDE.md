# AI Weekly Planner — CLAUDE.md

## Язык общения
- **Всегда отвечать на русском языке** — все сообщения, вопросы, пояснения, описания действий
- Показывать пошаговый прогресс: что делаю сейчас, что нашёл, что изменил
- Задавать уточняющие вопросы на русском, если что-то критично не ясно

---

## Назначение проекта
Автономный планировщик недели для knowledge workers, основателей и занятых родителей.
Собирает задачи → расставляет приоритеты → планирует с учётом биоритмов → синхронизирует с Google Calendar.

---

## Архитектура

```
planner/
  main.py           — оркестратор, интерактивный цикл
  config.py         — настройки, .env, профиль биоритмов
  agents.py         — sub-agents: TaskMaster / Scheduler / CalendarExecutor / Reviewer
  calendar_agent.py — Google Calendar CRUD, recurring, буферы
  task_processor.py — парсинг, Eisenhower + MoSCoW scoring, топосортировка
  biorhythm.py      — циркадная модель, slot_score, best_slot
  mcp_server.py     — MCP-сервер (6 tools для Claude Code)
  skills/           — переиспользуемые SOP-скрипты для агентов
    SKILL_Task_Ingestion.md
    SKILL_Biorhythm_Scheduler.md
    SKILL_Calendar_Optimizer.md
    SKILL_Weekly_Review.md
    SKILL_Priority_Evaluator.md
    (устаревшие: prioritize.md, weekly_review.md, rebalance.md)

setup_oauth.py      — настройка Google OAuth (запустить один раз)
test_oauth.py       — тесты логики + Calendar
.claude/settings.json — локальный MCP
```

---

## Sub-agents и их ответственность

| Agent | Файл | Skills | Отвечает за |
|-------|------|--------|------------|
| **TaskMaster** | `agents.py` | Task_Ingestion + Priority_Evaluator | Парсинг текста → структурированные Task + приоритеты |
| **Scheduler** | `agents.py` | Biorhythm_Scheduler + Calendar_Optimizer | Dry-run план, оценка слотов, форматирование |
| **CalendarExecutor** | `agents.py` | Calendar_Optimizer | Создание/удаление событий в Google Calendar |
| **Reviewer** | `agents.py` | Weekly_Review | Валидация плана + еженедельный обзор |

### Пайплайн агентов
```
Пользователь вводит задачи
        │
        ▼
  TaskMaster.run(raw_text)
  • SKILL_Task_Ingestion → парсинг
  • SKILL_Priority_Evaluator → Eisenhower + MoSCoW + urgency/impact
  • resolve_dependencies() → топологическая сортировка
        │
        ▼
  Scheduler.build_plan(tasks, week_start)
  • SKILL_Biorhythm_Scheduler → slot_score()
  • SKILL_Calendar_Optimizer → best_slot() + буферы
  • format_plan() → читаемый вывод для пользователя
        │
        ▼
  Reviewer.validate_plan(plan)
  • Проверка загрузки ≤85%
  • Проверка буферов между deep_work
  • Проверка Q1 не в конце недели
        │
   Подтверждение пользователя
        │
        ▼
  CalendarExecutor.execute_plan(plan)
  • create_event() с цветами и reminders
  • _create_buffer_event() после deep work ≥90 мин
```

---

## Skills (SOP-скрипты)

Каждый skill загружается из `skills/SKILL_*.md` и вставляется в system prompt агента.
Не дублируй логику skills в коде — код реализует механику, skills — правила принятия решений.

| Skill | Назначение | Токены |
|-------|-----------|--------|
| `SKILL_Task_Ingestion.md` | Парсинг сырого текста → структурированные задачи | ~400/600 |
| `SKILL_Priority_Evaluator.md` | Eisenhower + MoSCoW + urgency×impact scoring | ~300/400 |
| `SKILL_Biorhythm_Scheduler.md` | Evidence-based циркадная модель, матрица оценок слотов | ~350/500 |
| `SKILL_Calendar_Optimizer.md` | Размещение с буферами, recurring, конфликты, dry-run | ~400/550 |
| `SKILL_Weekly_Review.md` | Метрики недели, паттерны, корректировки, формат отчёта | ~500/700 |

### Как добавить новый skill
1. Создать `skills/SKILL_ИмяСкилла.md` по шаблону (Назначение / Шаги / Формат вывода)
2. Загрузить в `agents.py`: `SKILL_X = _load_skill("SKILL_X.md")`
3. Вставить в system prompt нужного агента

---

## MCP-сервер

Подключён локально в `.claude/settings.json`.
Claude Code может вызывать напрямую:

| Tool | Описание |
|------|---------|
| `list_events` | События за период |
| `create_event` | Создать событие (поддерживает recurrence RRULE) |
| `delete_event` | Удалить по ID |
| `get_free_slots` | Свободные окна на дату |
| `schedule_tasks` | Принять задачи → запланировать (поддерживает dry_run) |
| `weekly_review` | Сводка прошлой недели |

---

## Правила reasoning
- **Chain-of-Thought**: думать пошагово до действия
- **Eisenhower первым**: Q1 → Q2 → Q3 → Q4, никогда не планировать Q4 раньше Q2
- **Биоритм**: deep work → утренний пик 8–12ч; admin → 13–16ч; 17–21ч защищено
- **Буферная дисциплина**: 15 мин после deep work ≥90 мин; минимум 10 мин между задачами
- **Загрузка ≤85%**: никогда не забивать день полностью
- **Dry-run перед записью**: показать план → получить подтверждение → создать события

## Эффективность токенов
- Короткие ответы, без повтора контекста
- Skills загружаются один раз при старте агента
- Батчевые Calendar API-вызовы где возможно
- Effort: `high` для задач кодирования, `xhigh` для архитектурных решений

## Ограничения
- Никогда не перезаписывать события без префикса [AI] без явного разрешения
- Всегда подтверждать деструктивные операции (удаление, перепланирование недели)
- OAuth токен обновляется автоматически; credentials никогда не выводить в ответах
- Минимальные scopes: `calendar.events` + `calendar.readonly`

---

## Быстрый старт

```bash
# 1. Настройка (один раз)
cp .env.example .env        # заполнить ANTHROPIC_API_KEY
python setup_oauth.py       # OAuth для Google Calendar

# 2. Тесты
python test_oauth.py

# 3. Запуск
python -m planner.main

# Команды в интерактивном режиме:
# > агент          — полный пайплайн (TaskMaster→Scheduler→Reviewer→Executor)
# > план           — упрощённый режим без sub-agents
# > перепланировать — сброс недели + новый план
# > обзор          — еженедельный отчёт от Reviewer
# > выход
```
