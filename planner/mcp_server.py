"""
MCP-сервер для НейроРитм.
Оборачивает CalendarAgent и TaskProcessor в MCP tools,
чтобы Claude Code мог вызывать их напрямую.

Запуск:
    python -m planner.mcp_server

Добавить в .claude/settings.json:
    {
      "mcpServers": {
        "weekly-planner": {
          "command": "python",
          "args": ["-m", "planner.mcp_server"],
          "cwd": "C:/Users/User/ClaudeC/AI-planner"
        }
      }
    }
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timedelta

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

from planner.calendar_agent import CalendarAgent
from planner.task_processor import Task, Quadrant, TaskType, sort_tasks, resolve_dependencies
from planner.biorhythm import best_slot
from planner.config import TIMEZONE

app = Server("weekly-planner")
_calendar: CalendarAgent | None = None


def get_calendar() -> CalendarAgent:
    global _calendar
    if _calendar is None:
        _calendar = CalendarAgent()
    return _calendar


# ── Описание инструментов ──────────────────────────────────────────────────

@app.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="list_events",
            description="Получить список событий Google Calendar за период.",
            inputSchema={
                "type": "object",
                "properties": {
                    "date_from": {"type": "string", "description": "Начало периода YYYY-MM-DD"},
                    "date_to":   {"type": "string", "description": "Конец периода YYYY-MM-DD"},
                },
                "required": ["date_from", "date_to"],
            },
        ),
        Tool(
            name="create_event",
            description="Создать событие в Google Calendar.",
            inputSchema={
                "type": "object",
                "properties": {
                    "title":       {"type": "string"},
                    "start":       {"type": "string", "description": "ISO8601 datetime"},
                    "end":         {"type": "string", "description": "ISO8601 datetime"},
                    "description": {"type": "string"},
                    "reminders":   {"type": "array", "items": {"type": "integer"}, "description": "Минуты до события"},
                    "color_id":    {"type": "string", "description": "1-11, см. Google Calendar colors"},
                    "recurrence":  {"type": "string", "description": "RRULE строка, напр. RRULE:FREQ=WEEKLY;BYDAY=MO"},
                },
                "required": ["title", "start", "end"],
            },
        ),
        Tool(
            name="delete_event",
            description="Удалить событие из Google Calendar по ID.",
            inputSchema={
                "type": "object",
                "properties": {
                    "event_id": {"type": "string"},
                },
                "required": ["event_id"],
            },
        ),
        Tool(
            name="get_free_slots",
            description="Найти свободные окна в Calendar на дату с минимальной длительностью.",
            inputSchema={
                "type": "object",
                "properties": {
                    "date":             {"type": "string", "description": "YYYY-MM-DD"},
                    "duration_minutes": {"type": "integer"},
                },
                "required": ["date", "duration_minutes"],
            },
        ),
        Tool(
            name="schedule_tasks",
            description=(
                "Принять список задач, расставить приоритеты (Эйзенхауэр + биоритм) "
                "и запланировать их в Google Calendar на текущую неделю."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "tasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title":            {"type": "string"},
                                "duration_minutes": {"type": "integer"},
                                "quadrant":         {"type": "string", "enum": ["urgent_important", "not_urgent_important", "urgent_not_important", "not_urgent_not_important"]},
                                "task_type":        {"type": "string", "enum": ["deep_work", "shallow", "meeting", "admin", "personal"]},
                                "deadline_iso":     {"type": "string"},
                                "depends_on":       {"type": "array", "items": {"type": "string"}},
                                "notes":            {"type": "string"},
                            },
                            "required": ["title", "duration_minutes", "quadrant", "task_type"],
                        },
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": "Если true — только показать план без записи в Calendar",
                    },
                },
                "required": ["tasks"],
            },
        ),
        Tool(
            name="weekly_review",
            description="Получить сводку событий за прошедшую неделю для анализа.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
    ]


# ── Обработчики инструментов ───────────────────────────────────────────────

@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = await _dispatch(name, arguments)
    except Exception as e:
        result = {"error": str(e)}
    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False, indent=2))]


async def _dispatch(name: str, args: dict) -> dict:
    cal = get_calendar()

    if name == "list_events":
        time_min = datetime.fromisoformat(args["date_from"])
        time_max = datetime.fromisoformat(args["date_to"]) + timedelta(days=1)
        events = cal.list_events(time_min, time_max)
        return {
            "count": len(events),
            "events": [
                {
                    "id":    e.get("id"),
                    "title": e.get("summary", "(без названия)"),
                    "start": e["start"].get("dateTime", e["start"].get("date")),
                    "end":   e["end"].get("dateTime", e["end"].get("date")),
                }
                for e in events
            ],
        }

    elif name == "create_event":
        start = datetime.fromisoformat(args["start"])
        end   = datetime.fromisoformat(args["end"])
        ev = cal.create_event(
            title=args["title"],
            start=start,
            end=end,
            description=args.get("description", ""),
            reminders=args.get("reminders", [15]),
            color_id=args.get("color_id"),
            recurrence=args.get("recurrence"),
        )
        return {"created": True, "event_id": ev["id"], "link": ev.get("htmlLink", "")}

    elif name == "delete_event":
        cal.delete_event(args["event_id"])
        return {"deleted": True, "event_id": args["event_id"]}

    elif name == "get_free_slots":
        date = datetime.fromisoformat(args["date"])
        window_start = date.replace(hour=7, minute=30, second=0, microsecond=0)
        window_end   = date.replace(hour=18, minute=0, second=0, microsecond=0)
        slots = cal.get_free_slots(window_start, window_end, args["duration_minutes"])
        return {
            "date": args["date"],
            "duration_minutes": args["duration_minutes"],
            "free_slots": [
                {"start": s.isoformat(), "end": e.isoformat()}
                for s, e in slots
            ],
        }

    elif name == "schedule_tasks":
        return await _schedule_tasks(cal, args)

    elif name == "weekly_review":
        now      = datetime.now()
        week_ago = now - timedelta(days=7)
        events   = cal.list_events(week_ago, now)
        total    = len(events)
        ai_events = [e for e in events if (e.get("summary") or "").startswith("[AI]")]
        return {
            "period": f"{week_ago.date()} — {now.date()}",
            "total_events": total,
            "ai_planned_events": len(ai_events),
            "events": [
                {
                    "title": e.get("summary"),
                    "start": e["start"].get("dateTime", e["start"].get("date")),
                }
                for e in events[:30]
            ],
        }

    return {"error": f"Неизвестный инструмент: {name}"}


async def _schedule_tasks(cal: CalendarAgent, args: dict) -> dict:
    """Вспомогательная функция: приоритизировать и запланировать задачи."""
    now        = datetime.now()
    week_start = now - timedelta(days=now.weekday())
    dry_run    = args.get("dry_run", False)

    # Собрать Task-объекты
    tasks: list[Task] = []
    for t in args["tasks"]:
        deadline = None
        if t.get("deadline_iso"):
            try:
                deadline = datetime.fromisoformat(t["deadline_iso"])
            except ValueError:
                pass
        tasks.append(Task(
            title=t["title"],
            duration_minutes=t["duration_minutes"],
            deadline=deadline,
            quadrant=Quadrant(t["quadrant"]),
            task_type=TaskType(t["task_type"]),
            depends_on=t.get("depends_on", []),
            notes=t.get("notes", ""),
        ))

    ordered     = resolve_dependencies(sort_tasks(tasks, now))
    schedulable = [t for t in ordered if t.is_schedulable()]
    scheduled   = []
    unscheduled = []

    for task in schedulable:
        placed = False
        for day_offset in range(5):  # Пн–Пт
            day          = week_start + timedelta(days=day_offset)
            window_start = day.replace(hour=7, minute=30, second=0, microsecond=0)
            window_end   = day.replace(hour=18, minute=0, second=0, microsecond=0)
            free         = cal.get_free_slots(window_start, window_end, task.duration_minutes)
            slot         = best_slot(free, task)

            if slot:
                entry = {
                    "title": task.title,
                    "start": slot[0].isoformat(),
                    "end":   slot[1].isoformat(),
                    "priority_score": task.priority_score,
                    "type": task.task_type.value,
                }
                if not dry_run:
                    color = "9" if task.task_type == TaskType.DEEP_WORK else "7"
                    ev = cal.create_event(
                        title=f"[AI] {task.title}",
                        start=slot[0],
                        end=slot[1],
                        description=task.notes,
                        reminders=[15],
                        color_id=color,
                    )
                    entry["event_id"] = ev["id"]
                scheduled.append(entry)
                placed = True
                break

        if not placed:
            unscheduled.append(task.title)

    return {
        "dry_run": dry_run,
        "scheduled": scheduled,
        "unscheduled": unscheduled,
        "total_scheduled": len(scheduled),
    }


# ── Точка входа ────────────────────────────────────────────────────────────

async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
