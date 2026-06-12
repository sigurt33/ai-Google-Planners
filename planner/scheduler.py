"""
Планировщик автоматических запусков (APScheduler + Claude Code cron интеграция).

Поддерживает три режима:
  1. APScheduler — локальный cron внутри процесса
  2. Системный cron — инструкция для crontab
  3. Claude Code scheduled agents — через CronCreate MCP

Запуск демона: python -m planner.scheduler
"""
from __future__ import annotations
import json
import signal
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED

from planner.config import PREFS
from planner.logger import get_logger

log = get_logger("scheduler")

JOBS_FILE = Path(__file__).parent.parent / "scheduled_jobs.json"


# ── Задания по умолчанию ──────────────────────────────────────────────────

def job_daily_plan() -> None:
    """Утренний дайджест — показать план на сегодня."""
    log.info("⏰ Авто-задание: утренний план дня")
    try:
        from planner.calendar_agent import CalendarAgent
        cal   = CalendarAgent()
        now   = datetime.now()
        end   = now.replace(hour=23, minute=59)
        events = cal.list_events(now, end)
        ai_events = [e for e in events if (e.get("summary","")).startswith("[AI]")]
        log.info("  Событий сегодня: %d (AI: %d)", len(events), len(ai_events))
        for ev in events:
            start = ev["start"].get("dateTime","")
            try:
                t = datetime.fromisoformat(start).strftime("%H:%M")
            except Exception:
                t = start
            log.info("  %s — %s", t, ev.get("summary",""))
    except Exception as e:
        log.error("job_daily_plan ошибка: %s", e)


def job_weekly_planning() -> None:
    """Еженедельное автопланирование (понедельник 08:00)."""
    log.info("⏰ Авто-задание: еженедельное планирование")
    tasks_file = Path(__file__).parent.parent / "weekly_tasks.txt"
    if not tasks_file.exists():
        log.warning("Файл weekly_tasks.txt не найден — пропускаю автопланирование")
        return
    try:
        from planner.main import run_scheduled
        run_scheduled(str(tasks_file))
    except Exception as e:
        log.error("job_weekly_planning ошибка: %s", e)


def job_weekly_review() -> None:
    """Еженедельный обзор (пятница 16:30)."""
    log.info("⏰ Авто-задание: еженедельный обзор")
    try:
        from planner.calendar_agent import CalendarAgent
        from planner.agents import Reviewer
        cal      = CalendarAgent()
        reviewer = Reviewer(cal)
        report   = reviewer.weekly_review()
        # Сохранить отчёт в файл
        report_path = Path(__file__).parent.parent / "logs" / f"review_{datetime.now().strftime('%Y_%m_%d')}.md"
        report_path.write_text(report, encoding="utf-8")
        log.info("Обзор сохранён: %s", report_path)
    except Exception as e:
        log.error("job_weekly_review ошибка: %s", e)


def job_cleanup_old_events() -> None:
    """Очистка устаревших AI-событий (воскресенье 22:00)."""
    log.info("⏰ Авто-задание: очистка прошлой недели")
    try:
        from planner.calendar_agent import CalendarAgent
        cal        = CalendarAgent()
        last_monday = datetime.now() - timedelta(days=datetime.now().weekday() + 7)
        deleted    = cal.delete_ai_events_for_week(last_monday)
        log.info("Удалено устаревших AI-событий: %d", deleted)
    except Exception as e:
        log.error("job_cleanup_old_events ошибка: %s", e)


# ── Основной планировщик ──────────────────────────────────────────────────

class PlannerScheduler:
    """
    Управляет расписанием автоматических заданий.
    Конфиг хранится в scheduled_jobs.json.
    """

    DEFAULT_JOBS = [
        {
            "id":          "daily_plan",
            "name":        "Утренний план дня",
            "func":        "job_daily_plan",
            "cron":        {"hour": 7, "minute": 45},
            "enabled":     True,
            "description": "Показывает события на сегодня в логах",
        },
        {
            "id":          "weekly_planning",
            "name":        "Еженедельное планирование",
            "func":        "job_weekly_planning",
            "cron":        {"day_of_week": "mon", "hour": 8, "minute": 0},
            "enabled":     False,
            "description": "Автоматически планирует неделю из weekly_tasks.txt",
        },
        {
            "id":          "weekly_review",
            "name":        "Еженедельный обзор",
            "func":        "job_weekly_review",
            "cron":        {"day_of_week": "fri", "hour": 16, "minute": 30},
            "enabled":     True,
            "description": "Генерирует обзор недели и сохраняет в logs/",
        },
        {
            "id":          "cleanup",
            "name":        "Очистка AI-событий",
            "func":        "job_cleanup_old_events",
            "cron":        {"day_of_week": "sun", "hour": 22, "minute": 0},
            "enabled":     False,
            "description": "Удаляет AI-события прошлой недели",
        },
    ]

    FUNC_MAP: dict[str, Callable] = {
        "job_daily_plan":       job_daily_plan,
        "job_weekly_planning":  job_weekly_planning,
        "job_weekly_review":    job_weekly_review,
        "job_cleanup_old_events": job_cleanup_old_events,
    }

    def __init__(self):
        self.scheduler = BackgroundScheduler(timezone=PREFS.timezone)
        self.jobs_config = self._load_jobs_config()
        self._register_listeners()

    # ── Конфиг ────────────────────────────────────────────────────────────

    def _load_jobs_config(self) -> list[dict]:
        if JOBS_FILE.exists():
            try:
                return json.loads(JOBS_FILE.read_text(encoding="utf-8"))
            except Exception as e:
                log.warning("Не удалось загрузить scheduled_jobs.json: %s — использую defaults", e)
        # Создать файл конфига по умолчанию
        JOBS_FILE.write_text(
            json.dumps(self.DEFAULT_JOBS, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log.info("Создан scheduled_jobs.json с заданиями по умолчанию")
        return self.DEFAULT_JOBS

    def save_jobs_config(self) -> None:
        JOBS_FILE.write_text(
            json.dumps(self.jobs_config, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ── APScheduler listeners ─────────────────────────────────────────────

    def _register_listeners(self) -> None:
        def on_executed(event):
            log.info("✓ Задание '%s' выполнено", event.job_id)

        def on_error(event):
            log.error("✗ Задание '%s' завершилось с ошибкой: %s", event.job_id, event.exception)

        self.scheduler.add_listener(on_executed, EVENT_JOB_EXECUTED)
        self.scheduler.add_listener(on_error, EVENT_JOB_ERROR)

    # ── Управление заданиями ──────────────────────────────────────────────

    def start(self) -> None:
        enabled = 0
        for job in self.jobs_config:
            if job.get("enabled"):
                func = self.FUNC_MAP.get(job["func"])
                if func:
                    self.scheduler.add_job(
                        func,
                        trigger=CronTrigger(**job["cron"]),
                        id=job["id"],
                        name=job["name"],
                        replace_existing=True,
                        misfire_grace_time=300,
                    )
                    enabled += 1
                    log.info("Зарегистрировано: %s %s", job["name"], job["cron"])

        self.scheduler.start()
        log.info("Планировщик запущен. Активных заданий: %d", enabled)

    def stop(self) -> None:
        self.scheduler.shutdown(wait=False)
        log.info("Планировщик остановлен")

    def list_jobs(self) -> None:
        print("\nЗарегистрированные задания:")
        print("─" * 60)
        for job in self.jobs_config:
            status  = "✓ вкл" if job.get("enabled") else "✗ выкл"
            cron    = job["cron"]
            cron_str = " ".join(f"{k}={v}" for k, v in cron.items())
            print(f"  [{status}] {job['name']}")
            print(f"           cron: {cron_str}")
            print(f"           {job['description']}")
        print("─" * 60)

    def run_now(self, job_id: str) -> bool:
        """Запустить задание немедленно (вне расписания)."""
        for job in self.jobs_config:
            if job["id"] == job_id:
                func = self.FUNC_MAP.get(job["func"])
                if func:
                    log.info("Немедленный запуск: %s", job["name"])
                    t = threading.Thread(target=func, daemon=True)
                    t.start()
                    t.join(timeout=120)
                    return True
        log.warning("Задание не найдено: %s", job_id)
        return False

    def toggle_job(self, job_id: str, enabled: bool) -> None:
        for job in self.jobs_config:
            if job["id"] == job_id:
                job["enabled"] = enabled
                self.save_jobs_config()
                action = "включено" if enabled else "выключено"
                log.info("Задание '%s' %s", job["name"], action)
                return
        log.warning("Задание не найдено: %s", job_id)

    def next_runs(self) -> list[dict]:
        """Вернуть список ближайших запусков."""
        result = []
        for apj in self.scheduler.get_jobs():
            result.append({
                "id":       apj.id,
                "name":     apj.name,
                "next_run": apj.next_run_time.strftime("%d.%m.%Y %H:%M") if apj.next_run_time else "—",
            })
        return sorted(result, key=lambda x: x["next_run"])


# ── Crontab инструкция ────────────────────────────────────────────────────

CRONTAB_INSTRUCTIONS = """
# Системный cron (альтернатива APScheduler)
# Добавить в crontab командой: crontab -e

# Утренний план — каждый день в 07:45
45 7 * * *     cd {project_dir} && PYTHONIOENCODING=utf-8 python -m planner.scheduler --run daily_plan

# Еженедельное планирование — каждый понедельник в 08:00
0 8 * * 1      cd {project_dir} && PYTHONIOENCODING=utf-8 python -m planner.scheduler --run weekly_planning

# Еженедельный обзор — каждую пятницу в 16:30
30 16 * * 5    cd {project_dir} && PYTHONIOENCODING=utf-8 python -m planner.scheduler --run weekly_review

# Очистка — каждое воскресенье в 22:00
0 22 * * 0     cd {project_dir} && PYTHONIOENCODING=utf-8 python -m planner.scheduler --run cleanup
"""


# ── Claude Code Scheduled Agent конфиг ───────────────────────────────────

def generate_claude_cron_config() -> dict:
    """
    Генерирует конфиг для Claude Code scheduled agents.
    Сохраняется в .claude/scheduled_agents.json.
    """
    project_dir = str(Path(__file__).parent.parent)
    return {
        "_comment": "Конфиг для Claude Code Scheduled Agents. Используйте /schedule для управления.",
        "agents": [
            {
                "name":        "AI Planner — Утренний план",
                "schedule":    "45 7 * * 1-5",
                "description": "Утренний дайджест плана дня",
                "command":     f"cd {project_dir} && python -m planner.scheduler --run daily_plan",
            },
            {
                "name":        "AI Planner — Еженедельное планирование",
                "schedule":    "0 8 * * 1",
                "description": "Автоматическое планирование недели",
                "command":     f"cd {project_dir} && python -m planner.scheduler --run weekly_planning",
            },
            {
                "name":        "AI Planner — Обзор недели",
                "schedule":    "30 16 * * 5",
                "description": "Генерация еженедельного отчёта",
                "command":     f"cd {project_dir} && python -m planner.scheduler --run weekly_review",
            },
        ],
    }


# ── CLI ───────────────────────────────────────────────────────────────────

def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="НейроРитм — Планировщик заданий")
    parser.add_argument("--run",    help="Запустить задание немедленно (id задания)")
    parser.add_argument("--list",   action="store_true", help="Показать список заданий")
    parser.add_argument("--next",   action="store_true", help="Показать ближайшие запуски")
    parser.add_argument("--daemon", action="store_true", help="Запустить фоновый демон")
    parser.add_argument("--crontab", action="store_true", help="Показать crontab инструкцию")
    parser.add_argument("--claude-config", action="store_true",
                        help="Сгенерировать конфиг Claude Code scheduled agents")
    args = parser.parse_args()

    sched = PlannerScheduler()

    if args.list:
        sched.list_jobs()
        return

    if args.crontab:
        project_dir = str(Path(__file__).parent.parent)
        print(CRONTAB_INSTRUCTIONS.format(project_dir=project_dir))
        return

    if args.claude_config:
        config   = generate_claude_cron_config()
        out_path = Path(__file__).parent.parent / ".claude" / "scheduled_agents.json"
        out_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Конфиг сохранён: {out_path}")
        print("\nЗапуск через Claude Code:")
        print("  /schedule  — управление расписанием")
        return

    if args.run:
        sched.start()
        ok = sched.run_now(args.run)
        sched.stop()
        sys.exit(0 if ok else 1)

    if args.daemon:
        sched.start()
        sched.list_jobs()
        print("\nДемон запущен. Ctrl+C для остановки.\n")

        def _shutdown(sig, frame):
            print("\nОстановка...")
            sched.stop()
            sys.exit(0)

        signal.signal(signal.SIGINT, _shutdown)
        signal.signal(signal.SIGTERM, _shutdown)
        signal.pause()
        return

    # По умолчанию — показать статус
    sched.list_jobs()
    print("\nИспользование:")
    print("  python -m planner.scheduler --daemon      # фоновый демон")
    print("  python -m planner.scheduler --run daily_plan  # запуск немедленно")
    print("  python -m planner.scheduler --crontab     # crontab инструкция")
    print("  python -m planner.scheduler --claude-config   # конфиг Claude Code")


if __name__ == "__main__":
    main()
