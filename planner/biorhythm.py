"""Оценка временных слотов на основе биоритма и профиля энергии пользователя."""
from __future__ import annotations
from datetime import datetime, time, timedelta

from planner.config import BIORHYTHM, BiorhythmProfile
from planner.task_processor import Task, TaskType


def _parse_time(t: str) -> time:
    h, m = t.split(":")
    return time(int(h), int(m))


def _in_range(dt: datetime, start: str, end: str) -> bool:
    """Проверить, попадает ли время dt в диапазон [start, end)."""
    t = dt.time()
    return _parse_time(start) <= t < _parse_time(end)


def slot_score(start: datetime, task: Task, profile: BiorhythmProfile = BIORHYTHM) -> float:
    """
    Вернуть оценку 0–1 пригодности слота `start` для задачи `task`.
    1.0 = идеально подходит, 0.0 = запрещено (защищённый слот).

    Логика:
    - Защищённые слоты (семья/отдых) → 0.0
    - Утренний пик + deep work → 1.0
    - Утренний пик + рутина → 0.5 (не тратить пик на мелкое)
    - Послеобеденный спад + рутина → 0.9 (хорошо для мелкого)
    - Послеобеденный спад + deep work → 0.4 (можно, но не идеально)
    - Вне всех окон → 0.2
    """
    # Защищённые слоты — автопланирование запрещено
    for s, e in profile.protected_slots:
        if _in_range(start, s, e):
            return 0.0

    is_deep = task.task_type == TaskType.DEEP_WORK
    is_shallow = task.task_type in (TaskType.SHALLOW, TaskType.ADMIN, TaskType.MEETING)

    for s, e in profile.deep_work_slots:
        if _in_range(start, s, e):
            return 1.0 if is_deep else 0.5

    for s, e in profile.shallow_work_slots:
        if _in_range(start, s, e):
            return 0.9 if is_shallow else 0.4

    return 0.2  # за пределами всех окон — возможно, но нежелательно


def best_slot(
    free_slots: list[tuple[datetime, datetime]],
    task: Task,
    profile: BiorhythmProfile = BIORHYTHM,
) -> tuple[datetime, datetime] | None:
    """
    Выбрать свободный слот с наивысшей оценкой биоритма,
    который вмещает задачу по длительности.
    """
    best: tuple[datetime, datetime] | None = None
    best_score = -1.0
    needed = timedelta(minutes=task.duration_minutes)

    for slot_start, slot_end in free_slots:
        if slot_end - slot_start < needed:
            continue
        score = slot_score(slot_start, task, profile)
        if score > best_score:
            best_score = score
            best = (slot_start, slot_start + needed)

    return best
