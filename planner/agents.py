"""
Sub-agents планировщика.
Каждый агент — изолированная единица с одной ответственностью.
Оркестратор (main.py) вызывает их по цепочке:
  TaskMaster → Scheduler → CalendarExecutor → Reviewer
"""
from __future__ import annotations
import json
from datetime import datetime, timedelta
from pathlib import Path

from planner.config import TIMEZONE
from planner.task_processor import Task, Quadrant, TaskType, sort_tasks, resolve_dependencies
from planner.biorhythm import best_slot, slot_score
from planner.calendar_agent import CalendarAgent
from planner.logger import get_logger
from planner.llm import chat as _llm_chat, chat_with_tools as _llm_tools

log = get_logger("agents")

# Загружаем skill-файлы один раз при импорте модуля
_SKILLS_DIR = Path(__file__).parent / "skills"

def _load_skill(name: str) -> str:
    path = _SKILLS_DIR / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _subtract_busy(
    free: list[tuple[datetime, datetime]],
    busy: list[tuple[datetime, datetime]],
    min_duration: int,
) -> list[tuple[datetime, datetime]]:
    """Вычесть занятые интервалы из списка свободных слотов."""
    result: list[tuple[datetime, datetime]] = []
    for fs, fe in free:
        cursor = fs
        for bs, be in sorted(busy):
            if be <= cursor:
                continue
            if bs >= fe:
                break
            if cursor + timedelta(minutes=min_duration) <= bs:
                result.append((cursor, bs))
            cursor = max(cursor, be)
        if cursor + timedelta(minutes=min_duration) <= fe:
            result.append((cursor, fe))
    return result


SKILL_INGESTION   = _load_skill("SKILL_Task_Ingestion.md")
SKILL_PRIORITY    = _load_skill("SKILL_Priority_Evaluator.md")
SKILL_BIORHYTHM   = _load_skill("SKILL_Biorhythm_Scheduler.md")
SKILL_OPTIMIZER   = _load_skill("SKILL_Calendar_Optimizer.md")
SKILL_REVIEW      = _load_skill("SKILL_Weekly_Review.md")


# ══════════════════════════════════════════════════════════
# TaskMaster — Ingestion + Priority
# ══════════════════════════════════════════════════════════

class TaskMaster:
    """
    Отвечает за:
    1. Парсинг сырого текста задач (Task Ingestion Skill)
    2. Приоритизацию по Eisenhower + MoSCoW + urgency/impact (Priority Evaluator Skill)
    3. Разрешение зависимостей между задачами
    """

    PARSE_TOOL = {
        "name": "submit_tasks",
        "description": "Передать разобранные и приоритизированные задачи в планировщик.",
        "input_schema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title":            {"type": "string"},
                            "duration_minutes": {"type": "integer"},
                            "deadline_iso":     {"type": "string"},
                            "quadrant":         {"type": "string", "enum": ["urgent_important", "not_urgent_important", "urgent_not_important", "not_urgent_not_important"]},
                            "task_type":        {"type": "string", "enum": ["deep_work", "shallow", "meeting", "admin", "personal"]},
                            "depends_on":       {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["title", "duration_minutes", "quadrant", "task_type"],
                    },
                }
            },
            "required": ["tasks"],
        },
    }

    # Максимум задач в одном запросе к LLM (защита от обрезания ответа)
    _BATCH_SIZE = 4

    def run(self, raw_input: str) -> list[Task]:
        """Парсить сырой текст → вернуть отсортированный список Task."""
        now = datetime.now()

        # Разбиваем строки входных данных на батчи по _BATCH_SIZE задач
        lines = [l.strip() for l in raw_input.strip().splitlines() if l.strip()]
        batches = [lines[i:i + self._BATCH_SIZE] for i in range(0, len(lines), self._BATCH_SIZE)]
        if not batches:
            batches = [lines]

        log.info("TaskMaster: парсинг %d строк входных данных, батчей: %d", len(lines), len(batches))

        system = (
            f"Ты — TaskMaster, агент приоритизации задач. Сегодня {now.strftime('%A %Y-%m-%d')}.\n"
            "Разбери задачи и вызови submit_tasks. "
            "Включи ВСЕ задачи из списка без исключения. "
            "Используй только поля: title, duration_minutes, deadline_iso, quadrant, task_type, depends_on. "
            "Поля notes, moscow, energy_required НЕ включай — экономь токены. "
            "Отвечай ТОЛЬКО вызовом инструмента, без объяснений.\n\n"
            f"## Приоритеты\n{SKILL_PRIORITY}"
        )

        all_tasks: list[Task] = []

        for batch_idx, batch_lines in enumerate(batches):
            batch_text = "\n".join(batch_lines)
            log.info("TaskMaster: батч %d/%d (%d задач)", batch_idx + 1, len(batches), len(batch_lines))
            try:
                tool_calls = _llm_tools(
                    system=system,
                    user=f"Разбери и приоритизируй:\n\n{batch_text}",
                    tools=[self.PARSE_TOOL],
                    max_tokens=4000,
                )
            except Exception as e:
                log.error("TaskMaster: ошибка батча %d: %s", batch_idx + 1, e)
                raise

            for call in tool_calls:
                if call["name"] == "submit_tasks":
                    for t in call["input"].get("tasks", []):
                        deadline = None
                        if t.get("deadline_iso"):
                            try:
                                deadline = datetime.fromisoformat(t["deadline_iso"])
                            except ValueError:
                                pass
                        all_tasks.append(Task(
                            title=t["title"],
                            duration_minutes=t["duration_minutes"],
                            deadline=deadline,
                            quadrant=Quadrant(t["quadrant"]),
                            task_type=TaskType(t["task_type"]),
                            depends_on=t.get("depends_on", []),
                        ))

        ordered = resolve_dependencies(sort_tasks(all_tasks, now))
        log.info("TaskMaster: разобрано %d задач (из %d строк, %d батчей)", len(ordered), len(lines), len(batches))
        return ordered


# ══════════════════════════════════════════════════════════
# Scheduler — Biorhythm + Optimization
# ══════════════════════════════════════════════════════════

class Scheduler:
    """
    Отвечает за:
    1. Оценку временных слотов по циркадному ритму (Biorhythm Skill)
    2. Оптимальное размещение задач с буферами (Calendar Optimizer Skill)
    3. Dry-run план для подтверждения пользователем
    """

    def __init__(self, calendar: CalendarAgent):
        self.calendar = calendar

    def build_plan(
        self,
        tasks: list[Task],
        week_start: datetime,
        buffer_minutes: int = 15,
    ) -> list[dict]:
        """
        Построить план недели без записи в Calendar.
        Возвращает список dict с полями: title, start, end, score, type, event_exists.
        """
        now        = datetime.now()
        plan: list[dict] = []
        schedulable = [t for t in tasks if t.is_schedulable()]
        backlog_q4  = [t for t in tasks if not t.is_schedulable()]

        log.info(
            "Scheduler: всего задач=%d, планируемых=%d, Q4-бэклог=%d",
            len(tasks), len(schedulable), len(backlog_q4),
        )
        for t in tasks:
            log.info("  → '%s' quadrant=%s type=%s dur=%dm schedulable=%s",
                     t.title, t.quadrant.value, t.task_type.value,
                     t.duration_minutes, t.is_schedulable())

        # Q4-задачи явно добавляем как бэклог (видны в "Не размещено")
        for task in tasks:
            if not task.is_schedulable():
                plan.append({
                    "title":    task.title,
                    "task_type": task.task_type.value,
                    "quadrant": task.quadrant.value,
                    "start":    None,
                    "end":      None,
                    "score":    0.0,
                    "unplaced": True,
                    "backlog":  True,
                    "task":     task,
                })

        # Локальный список занятых слотов — чтобы задачи не перекрывались
        local_busy: list[tuple[datetime, datetime]] = []

        log.info("Scheduler: размещение %d задач на неделю с %s", len(schedulable), week_start.strftime("%d.%m"))
        for task in schedulable:
            try:
                placed = False
                for day_offset in range(5):
                    day          = week_start + timedelta(days=day_offset)
                    window_start = day.replace(hour=7, minute=30, second=0, microsecond=0)
                    window_end   = day.replace(hour=18, minute=0, second=0, microsecond=0)

                    # Получаем занятые слоты из Calendar + добавляем уже запланированные
                    try:
                        free = self.calendar.get_free_slots(
                            window_start, window_end,
                            task.duration_minutes,
                            buffer_minutes=buffer_minutes,
                        )
                    except Exception as e:
                        log.warning("get_free_slots ошибка для %s: %s — считаем день свободным", day.strftime("%d.%m"), e)
                        free = [(window_start, window_end)]

                    # Вычесть локально занятые слоты этого дня
                    day_busy = [(s, e) for s, e in local_busy
                                if s.date() == day.date()]
                    if day_busy:
                        free = _subtract_busy(free, day_busy, task.duration_minutes)

                    slot = best_slot(free, task)

                    if slot:
                        score = slot_score(slot[0], task)
                        end_with_buf = slot[1] + timedelta(minutes=buffer_minutes)
                        local_busy.append((slot[0], end_with_buf))
                        plan.append({
                            "title":      task.title,
                            "task_type":  task.task_type.value,
                            "quadrant":   task.quadrant.value,
                            "start":      slot[0],
                            "end":        slot[1],
                            "score":      score,
                            "duration":   task.duration_minutes,
                            "needs_buffer": task.task_type == TaskType.DEEP_WORK and task.duration_minutes >= 90,
                            "task":       task,
                        })
                        task.scheduled_start = slot[0]
                        placed = True
                        log.debug("Scheduler: '%s' → %s %s–%s", task.title, day.strftime("%d.%m"), slot[0].strftime("%H:%M"), slot[1].strftime("%H:%M"))
                        break

                if not placed:
                    log.warning("Scheduler: не удалось разместить задачу '%s'", task.title)
                    plan.append({
                        "title":    task.title,
                        "task_type": task.task_type.value,
                        "quadrant": task.quadrant.value,
                        "start":    None,
                        "end":      None,
                        "score":    0.0,
                        "unplaced": True,
                        "task":     task,
                    })
            except Exception as e:
                log.error("Scheduler: исключение при размещении '%s': %s", task.title, e, exc_info=True)
                plan.append({
                    "title":    task.title,
                    "task_type": task.task_type.value,
                    "quadrant": getattr(task, "quadrant", Quadrant.Q2).value,
                    "start":    None,
                    "end":      None,
                    "score":    0.0,
                    "unplaced": True,
                    "error":    str(e),
                    "task":     task,
                })

        # ── Резервные блоки для Q4 ──────────────────────────────────────────
        # Пятница 16:00–18:00 и суббота 10:00–12:00
        q4_tasks = [t for t in tasks if not t.is_schedulable()]
        if q4_tasks:
            reserve_windows: list[tuple[datetime, datetime]] = []
            # Пятница недели (day_offset=4)
            friday = week_start + timedelta(days=4)
            reserve_windows.append((
                friday.replace(hour=16, minute=0, second=0, microsecond=0),
                friday.replace(hour=18, minute=0, second=0, microsecond=0),
            ))
            # Суббота (day_offset=5)
            saturday = week_start + timedelta(days=5)
            reserve_windows.append((
                saturday.replace(hour=10, minute=0, second=0, microsecond=0),
                saturday.replace(hour=12, minute=0, second=0, microsecond=0),
            ))

            for task in q4_tasks:
                task_placed = False
                for win_start, win_end in reserve_windows:
                    # Вычесть уже занятые слоты в этом окне
                    day_busy = [(s, e) for s, e in local_busy if s.date() == win_start.date()]
                    free = _subtract_busy([(win_start, win_end)], day_busy, task.duration_minutes)
                    if not free:
                        continue
                    # Берём первый подходящий слот (не best_slot — Q4 не нужен лучший)
                    for fs, fe in free:
                        if fe - fs >= timedelta(minutes=task.duration_minutes):
                            end = fs + timedelta(minutes=task.duration_minutes)
                            local_busy.append((fs, end + timedelta(minutes=10)))
                            # Обновляем запись в plan (убираем backlog=True)
                            plan[:] = [p for p in plan if not (p.get("backlog") and p["title"] == task.title)]
                            plan.append({
                                "title":     task.title,
                                "task_type": task.task_type.value,
                                "quadrant":  task.quadrant.value,
                                "start":     fs,
                                "end":       end,
                                "score":     0.3,
                                "duration":  task.duration_minutes,
                                "needs_buffer": False,
                                "reserve":   True,
                                "task":      task,
                            })
                            task.scheduled_start = fs
                            task_placed = True
                            log.info("Scheduler Q4 резерв: '%s' → %s %s–%s",
                                     task.title, win_start.strftime("%a %d.%m"),
                                     fs.strftime("%H:%M"), end.strftime("%H:%M"))
                            break
                    if task_placed:
                        break

                if not task_placed:
                    log.info("Scheduler Q4: '%s' не влезло в резервные окна — остаётся в бэклоге", task.title)

        placed_count = sum(1 for p in plan if not p.get("unplaced"))
        log.info("Scheduler: размещено %d/%d задач", placed_count, len(plan))
        return plan

    def format_plan(self, plan: list[dict]) -> str:
        """Форматировать план в читаемый вид для подтверждения пользователем."""
        days: dict[str, list[dict]] = {}
        unplaced: list[str] = []

        for item in plan:
            if item.get("unplaced"):
                unplaced.append(item["title"])
                continue
            day_key = item["start"].strftime("%A %d.%m")
            days.setdefault(day_key, []).append(item)

        lines = ["📅 ПЛАН НЕДЕЛИ", "─" * 50]
        total_load = sum(
            (item["end"] - item["start"]).seconds // 60
            for item in plan if not item.get("unplaced")
        )
        week_minutes = 5 * 10 * 60  # 5 дней × 10 рабочих часов
        load_pct = round(total_load / week_minutes * 100)

        for day, items in sorted(days.items()):
            lines.append(f"\n{day}")
            for it in sorted(items, key=lambda x: x["start"]):
                stars  = "★" * round(it["score"] * 3)
                buf    = " + буфер 15м" if it["needs_buffer"] else ""
                emoji  = {"deep_work": "🧠", "meeting": "👥", "admin": "📋", "shallow": "⚡", "personal": "🏃"}.get(it["task_type"], "•")
                lines.append(
                    f"  {it['start'].strftime('%H:%M')}–{it['end'].strftime('%H:%M')}  "
                    f"{emoji} {it['title']}{buf}  {stars} ({it['score']:.1f})"
                )

        if unplaced:
            lines.append(f"\n⚠️  Не удалось разместить:")
            for t in unplaced:
                lines.append(f"  • {t}")

        lines.append(f"\n📊 Загрузка недели: {load_pct}%  |  Задач: {len(plan) - len(unplaced)}/{len(plan)}")
        lines.append("─" * 50)
        return "\n".join(lines)


# ══════════════════════════════════════════════════════════
# CalendarExecutor — API calls
# ══════════════════════════════════════════════════════════

class CalendarExecutor:
    """
    Отвечает за:
    1. Создание событий в Google Calendar по подтверждённому плану
    2. Создание буферных событий после deep work
    3. Очистку старых [AI]-событий при перепланировании
    """

    COLOR_MAP = {
        "deep_work": "9",   # синий
        "meeting":   "5",   # жёлтый
        "admin":     "7",   # серый
        "shallow":   "6",   # оранжевый
        "personal":  "4",   # розовый
    }

    REMINDERS_MAP = {
        "deep_work": [30, 5],
        "meeting":   [15, 2],
        "admin":     [10],
        "shallow":   [10],
        "personal":  [60],
    }

    def __init__(self, calendar: CalendarAgent):
        self.calendar = calendar

    def execute_plan(self, plan: list[dict]) -> list[dict]:
        """
        Создать все события из подтверждённого плана.
        Возвращает список созданных событий с event_id.
        """
        created = []
        log.info("CalendarExecutor: запись плана в Google Calendar")

        for item in plan:
            if item.get("unplaced"):
                continue

            task: Task = item["task"]
            color    = self.COLOR_MAP.get(item["task_type"], "7")
            remind   = self.REMINDERS_MAP.get(item["task_type"], [15])
            is_deep  = item["task_type"] == "deep_work"

            ev = self.calendar.create_event(
                title=f"[AI] {item['title']}",
                start=item["start"],
                end=item["end"],
                description=task.notes,
                reminders=remind,
                color_id=color,
                add_buffer=is_deep,
            )

            task.calendar_event_id = ev["id"]
            created.append({
                "title":    item["title"],
                "start":    item["start"].isoformat(),
                "event_id": ev["id"],
                "link":     ev.get("htmlLink", ""),
            })

        log.info("CalendarExecutor: создано %d событий", len(created))
        return created

    def clear_week(self, week_start: datetime) -> int:
        """Удалить все [AI]-события текущей недели. Возвращает кол-во удалённых."""
        return self.calendar.delete_ai_events_for_week(week_start)


# ══════════════════════════════════════════════════════════
# Reviewer — Validation + Weekly Review
# ══════════════════════════════════════════════════════════

class Reviewer:
    """
    Отвечает за:
    1. Валидацию плана перед отправкой в CalendarExecutor
    2. Генерацию еженедельного обзора (Weekly Review Skill)
    3. Рекомендации по корректировке
    """

    def __init__(self, calendar: CalendarAgent):
        self.calendar = calendar

    def validate_plan(self, plan: list[dict]) -> tuple[bool, list[str]]:
        """
        Проверить план на нарушения правил.
        Возвращает (ok, список предупреждений).
        """
        warnings: list[str] = []

        placed = [p for p in plan if not p.get("unplaced")]
        if not placed:
            return False, ["План пуст — нет задач для размещения"]

        # Загрузка не должна превышать 85%
        total_min = sum((p["end"] - p["start"]).seconds // 60 for p in placed)
        week_min  = 5 * 10 * 60
        load_pct  = total_min / week_min * 100
        if load_pct > 85:
            warnings.append(f"⚠ Загрузка {load_pct:.0f}% > 85% — риск перегрузки")

        # Нет двух deep_work подряд без буфера
        deep_items = sorted(
            [p for p in placed if p["task_type"] == "deep_work"],
            key=lambda x: x["start"],
        )
        for i in range(len(deep_items) - 1):
            gap = (deep_items[i + 1]["start"] - deep_items[i]["end"]).seconds // 60
            if gap < 15:
                warnings.append(
                    f"⚠ Нет буфера между «{deep_items[i]['title']}» и «{deep_items[i+1]['title']}»"
                )

        # Q1-задачи не должны оказаться в конце недели
        for p in placed:
            if p["quadrant"] == "urgent_important" and p["start"].weekday() >= 3:
                warnings.append(f"⚠ Q1-задача «{p['title']}» запланирована на {p['start'].strftime('%A')} — стоит раньше")

        ok = len(warnings) == 0
        return ok, warnings

    def weekly_review(self) -> str:
        """Собрать данные за прошлую неделю и сгенерировать обзор через Claude."""
        now      = datetime.now()
        week_ago = now - timedelta(days=7)
        events   = self.calendar.list_events(week_ago, now)

        ai_events   = [e for e in events if (e.get("summary") or "").startswith("[AI]")]
        all_events  = events
        total_ai    = len(ai_events)
        total_all   = len(all_events)

        summary = json.dumps(
            [
                {
                    "title": e.get("summary"),
                    "start": e["start"].get("dateTime", e["start"].get("date")),
                    "end":   e["end"].get("dateTime",   e["end"].get("date")),
                }
                for e in events[:30]
            ],
            ensure_ascii=False,
            indent=2,
        )

        system = (
            "Ты — Reviewer, агент анализа продуктивности.\n"
            f"## Инструкция по обзору\n{SKILL_REVIEW}\n\n"
            "Сгенерируй структурированный еженедельный обзор на русском языке."
        )
        user = (
            f"Период: {week_ago.strftime('%d.%m')}–{now.strftime('%d.%m.%Y')}\n"
            f"Всего событий: {total_all}, из них AI-запланированных: {total_ai}\n\n"
            f"События:\n{summary}"
        )

        return _llm_chat(system=system, user=user, max_tokens=1500)
