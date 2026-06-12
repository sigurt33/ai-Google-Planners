"""Конфигурация планировщика — загрузка .env, user_preferences.json, константы."""
from __future__ import annotations
import json
import os
from datetime import time
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()

BASE_DIR = Path(__file__).parent.parent
PREFS_PATH = BASE_DIR / "user_preferences.json"

# ── OAuth-скоупы Google Calendar ───────────────────────────────────────────
GCAL_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]

CREDENTIALS_PATH = Path(os.getenv("GOOGLE_CREDENTIALS_PATH", BASE_DIR / "credentials.json"))
TOKEN_PATH       = Path(os.getenv("GOOGLE_TOKEN_PATH",        BASE_DIR / ".google_token.json"))
PRIMARY_CALENDAR_ID = os.getenv("PRIMARY_CALENDAR_ID", "primary")
TIMEZONE         = os.getenv("TIMEZONE", "Europe/Moscow")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL      = "claude-sonnet-4-6"
WEEK_START        = os.getenv("WEEK_START", "monday")


# ── User Preferences ───────────────────────────────────────────────────────

class EnergyPeak(BaseModel):
    start: str
    end:   str
    level: str   # high / medium / low / none
    label: str = ""


class TimeSlot(BaseModel):
    day:    str        # monday…sunday / everyday
    start:  str
    end:    str
    reason: str = ""
    label:  str = ""


class FocusConfig(BaseModel):
    min_duration_minutes: int = 90
    max_per_day:          int = 2
    buffer_after_minutes: int = 15
    preferred_start:      str = "08:00"


class MeetingPrefs(BaseModel):
    allowed_days:  list[str] = Field(default=["tuesday", "thursday"])
    allowed_start: str = "10:00"
    allowed_end:   str = "16:00"
    max_per_day:   int = 3


class WorkHours(BaseModel):
    start: str = "08:00"
    end:   str = "17:00"
    days:  list[str] = Field(default=["monday","tuesday","wednesday","thursday","friday"])


class PlanningConfig(BaseModel):
    max_daily_load_pct:          int  = 80
    buffer_between_tasks_minutes: int  = 10
    weekly_review_day:           str  = "friday"
    weekly_review_time:          str  = "16:30"
    ask_clarifications:          bool = True
    auto_schedule:               bool = False


class NotificationConfig(BaseModel):
    deep_work_reminder_minutes: list[int] = Field(default=[30, 5])
    meeting_reminder_minutes:   list[int] = Field(default=[15, 2])
    daily_plan_time:            str = "07:45"


class UserPreferences(BaseModel):
    """Полный профиль пользователя из user_preferences.json."""

    timezone:      str = "Europe/Moscow"
    chronotype:    str = "intermediate"
    energy_peaks:  list[EnergyPeak]  = Field(default_factory=list)
    blocked_times: list[TimeSlot]    = Field(default_factory=list)
    family_slots:  list[TimeSlot]    = Field(default_factory=list)
    focus_blocks:  FocusConfig       = Field(default_factory=FocusConfig)
    meeting_preferences: MeetingPrefs = Field(default_factory=MeetingPrefs)
    work_hours:    WorkHours         = Field(default_factory=WorkHours)
    planning:      PlanningConfig    = Field(default_factory=PlanningConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)

    @classmethod
    def load(cls, path: Path = PREFS_PATH) -> "UserPreferences":
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        # Убрать служебные ключи
        raw.pop("_comment", None)
        # Вытащить вложенный profile
        profile = raw.pop("profile", {})
        raw.setdefault("timezone",   profile.get("timezone",   "Europe/Moscow"))
        raw.setdefault("chronotype", profile.get("chronotype", "intermediate"))
        return cls(**raw)

    def is_protected(self, dt_time: time, day_name: str) -> bool:
        """Проверить — попадает ли время в family/blocked слот."""
        for slot in self.family_slots + self.blocked_times:
            if slot.day not in ("everyday", day_name):
                continue
            s = _t(slot.start)
            e = _t(slot.end)
            if s <= dt_time < e:
                return True
        return False

    def energy_level(self, dt_time: time) -> str:
        """Вернуть уровень энергии (high/medium/low/none) для времени суток."""
        for peak in self.energy_peaks:
            if _t(peak.start) <= dt_time < _t(peak.end):
                return peak.level
        return "low"


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


# ── BiorhythmProfile (обратная совместимость) ──────────────────────────────

class BiorhythmProfile(BaseModel):
    deep_work_slots:      list[tuple[str, str]] = Field(default=[("08:00", "12:00")])
    shallow_work_slots:   list[tuple[str, str]] = Field(default=[("13:00", "16:00")])
    protected_slots:      list[tuple[str, str]] = Field(default=[("17:00", "21:00")])
    morning_buffer_minutes: int = 30

    @classmethod
    def from_prefs(cls, prefs: UserPreferences) -> "BiorhythmProfile":
        deep    = [(p.start, p.end) for p in prefs.energy_peaks if p.level == "high"]
        shallow = [(p.start, p.end) for p in prefs.energy_peaks if p.level == "medium"]
        prot    = [(s.start, s.end) for s in prefs.family_slots if s.day == "everyday"]
        return cls(
            deep_work_slots=deep    or [("08:00", "12:00")],
            shallow_work_slots=shallow or [("13:00", "17:00")],
            protected_slots=prot    or [("17:00", "21:00")],
            morning_buffer_minutes=0,
        )

    @classmethod
    def from_env(cls) -> "BiorhythmProfile":
        def parse_range(val: str) -> list[tuple[str, str]]:
            return [tuple(r.strip().split("-")) for r in val.split(",") if r.strip()]
        return cls(
            deep_work_slots=parse_range(os.getenv("DEEP_WORK_SLOTS", "08:00-12:00")),
            shallow_work_slots=parse_range(os.getenv("SHALLOW_WORK_SLOTS", "13:00-16:00")),
            protected_slots=parse_range(os.getenv("FAMILY_PROTECTED", "17:00-21:00")),
            morning_buffer_minutes=int(os.getenv("MORNING_BUFFER_MINUTES", "30")),
        )


# Глобальные синглтоны
PREFS    = UserPreferences.load()
BIORHYTHM = BiorhythmProfile.from_prefs(PREFS)
