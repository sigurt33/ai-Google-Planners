"""Парсинг задач, приоритизация по матрице Эйзенхауэра + urgency/impact scoring."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Quadrant(str, Enum):
    Q1 = "urgent_important"           # Срочно + Важно → делать немедленно
    Q2 = "not_urgent_important"       # Не срочно + Важно → запланировать (deep work)
    Q3 = "urgent_not_important"       # Срочно + Не важно → делегировать / тайм-бокс короткий
    Q4 = "not_urgent_not_important"   # Не срочно + Не важно → убрать / в бэклог


class TaskType(str, Enum):
    DEEP_WORK = "deep_work"   # Глубокая работа — требует концентрации
    SHALLOW = "shallow"       # Поверхностная работа
    MEETING = "meeting"       # Встреча
    ADMIN = "admin"           # Административное
    PERSONAL = "personal"     # Личное


@dataclass
class Task:
    title: str
    duration_minutes: int = 60
    deadline: Optional[datetime] = None
    quadrant: Quadrant = Quadrant.Q2
    task_type: TaskType = TaskType.DEEP_WORK
    priority_score: float = 0.5       # 0–1, выше = планировать раньше
    depends_on: list[str] = field(default_factory=list)  # названия задач-блокеров
    notes: str = ""
    scheduled_start: Optional[datetime] = None
    calendar_event_id: Optional[str] = None

    def is_schedulable(self) -> bool:
        """Q1, Q2, Q3 — планируются. Q4 — откладывается в бэклог."""
        return self.quadrant in (Quadrant.Q1, Quadrant.Q2, Quadrant.Q3)


def score_priority(task: Task, now: datetime) -> float:
    """
    Вычислить приоритет 0–1:
    - Вес квадранта Эйзенхауэра (60%)
    - Срочность по дедлайну с экспоненциальным затуханием (40%)
    """
    quadrant_weights = {
        Quadrant.Q1: 1.0,
        Quadrant.Q2: 0.7,
        Quadrant.Q3: 0.5,
        Quadrant.Q4: 0.1,
    }
    score = quadrant_weights[task.quadrant]

    if task.deadline:
        hours_left = max(0, (task.deadline - now).total_seconds() / 3600)
        # Срочность максимальна при <24ч, затухает до 0 за неделю
        urgency = 1.0 if hours_left < 24 else max(0.0, 1 - hours_left / (7 * 24))
        score = 0.6 * score + 0.4 * urgency

    return round(min(score, 1.0), 3)


def sort_tasks(tasks: list[Task], now: datetime | None = None) -> list[Task]:
    """
    Пересчитать priority_score и отсортировать по убыванию.
    При равном score — ближайший дедлайн идёт первым.
    """
    now = now or datetime.now()
    for t in tasks:
        t.priority_score = score_priority(t, now)

    def sort_key(t: Task):
        # Чем ближе дедлайн — тем меньше hours_left → тем выше в списке
        hours = (t.deadline - now).total_seconds() / 3600 if t.deadline else 1e9
        return (-t.priority_score, hours)

    return sorted(tasks, key=sort_key)


def resolve_dependencies(tasks: list[Task]) -> list[Task]:
    """
    Топологическая сортировка — блокеры идут раньше зависимых задач.
    Игнорирует циклы (задача просто добавится в конце).
    """
    title_map = {t.title: t for t in tasks}
    visited: set[str] = set()
    order: list[Task] = []

    def visit(t: Task) -> None:
        if t.title in visited:
            return
        for dep in t.depends_on:
            if dep in title_map:
                visit(title_map[dep])
        visited.add(t.title)
        order.append(t)

    for task in tasks:
        visit(task)

    return order
