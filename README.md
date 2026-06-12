# AI Weekly Planner — автономный планировщик недели

Мульти-агентный планировщик для knowledge workers, основателей и занятых родителей.
Собирает задачи свободным текстом → расставляет приоритеты (Eisenhower + MoSCoW) → планирует с учётом биоритмов → синхронизирует с **Google Calendar**.

![Weekly plan report](docs/screenshots/weekly-plan.png)

## Возможности

- **4 sub-агента**: TaskMaster (парсинг + приоритеты), Scheduler (план по биоритмам), Reviewer (валидация), CalendarExecutor (запись в Google Calendar)
- **Биоритм-модель**: deep work в утренний пик, admin после обеда, вечер защищён под семью
- **Google Calendar**: создание событий с цветами, напоминаниями, recurrence (RRULE) и буферами после deep work
- **HTML-отчёт недели** (скрин выше) + экспорт
- **MCP-сервер** — 6 инструментов для Claude Code (`list_events`, `create_event`, `get_free_slots`, `schedule_tasks`, `weekly_review`, `delete_event`)
- **Telegram-мост** — уведомления и управление планировщиком из Telegram
- **Мульти-LLM с fallback**: Together → Gemini → Grok → OpenRouter → Anthropic

## Как это выглядит

| Десктоп-отчёт | Мобильный отчёт |
|---|---|
| ![Desktop](docs/screenshots/weekly-plan.png) | ![Mobile](docs/screenshots/weekly-plan-mobile.png) |

## Быстрый старт

```bash
pip install -r requirements.txt

# 1. Настройка (один раз)
cp .env.example .env        # вписать API-ключ LLM-провайдера
python setup_oauth.py       # OAuth для Google Calendar (нужен credentials.json из Google Cloud Console)

# 2. Тесты
python test_oauth.py

# 3. Запуск
python -m planner.main
```

Команды интерактивного режима:

| Команда | Что делает |
|---|---|
| `агент` | полный пайплайн TaskMaster → Scheduler → Reviewer → Executor |
| `план` | упрощённый режим без sub-агентов |
| `перепланировать` | сброс недели + новый план |
| `обзор` | еженедельный отчёт от Reviewer |

## Архитектура

```
planner/
  main.py           — оркестратор, интерактивный цикл
  agents.py         — sub-agents: TaskMaster / Scheduler / CalendarExecutor / Reviewer
  calendar_agent.py — Google Calendar CRUD, recurring, буферы
  task_processor.py — парсинг, Eisenhower + MoSCoW scoring, топосортировка
  biorhythm.py      — циркадная модель, slot_score, best_slot
  scheduler.py      — раскладка задач по слотам
  exporters.py      — HTML / Notion / Google Docs экспорт
  mcp_server.py     — MCP-сервер для Claude Code
  skills/           — SOP-скрипты (правила принятия решений для агентов)

telegram_bridge/    — Telegram-бот: уведомления + headless-управление
setup_oauth.py      — настройка Google OAuth (один раз)
```

### Пайплайн агентов

```
ввод задач свободным текстом
        ▼
TaskMaster   — парсинг → Eisenhower + MoSCoW → топологическая сортировка зависимостей
        ▼
Scheduler    — slot_score() по биоритмам → best_slot() с буферами → dry-run план
        ▼
Reviewer     — загрузка ≤85%, буферы после deep work, Q1 не в конце недели
        ▼
подтверждение пользователя
        ▼
CalendarExecutor — события в Google Calendar с цветами и напоминаниями
```

## Принципы планирования

- **Eisenhower первым**: Q1 → Q2 → Q3 → Q4
- **Deep work** — только в утренний пик (08:00–12:00 по умолчанию)
- **15 минут буфера** после deep work ≥90 минут
- **Загрузка ≤85%** — день никогда не забивается полностью
- **Dry-run перед записью** — план показывается и подтверждается до создания событий

Профиль биоритмов и предпочтения настраиваются в `.env` и `user_preferences.json`.
