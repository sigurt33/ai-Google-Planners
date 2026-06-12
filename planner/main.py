"""НейроРитм — оркестратор агентного цикла."""
from __future__ import annotations
import json
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.prompt import Prompt, Confirm

from planner.config import TIMEZONE, PREFS
from planner.llm import chat_with_tools as _llm_tools, active_provider, active_model
from planner.calendar_agent import CalendarAgent
from planner.task_processor import Task, TaskType, Quadrant, sort_tasks, resolve_dependencies
from planner.biorhythm import best_slot
from planner.agents import TaskMaster, Scheduler, CalendarExecutor, Reviewer
from planner.html_report import generate_html
from planner.confirmation import confirm_plan, confirm_reschedule, ask_clarification
from planner.exporters import NotionExporter, GoogleDocsExporter, review_to_markdown, _plan_to_markdown
from planner.logger import get_logger

log = get_logger("main")

console = Console()

# ── Инструменты для прямого режима ────────────────────────────────────────
TOOLS = [
    {
        "name": "parse_tasks",
        "description": "Разобрать сырой ввод задач в структурированный список.",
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
                            "quadrant":         {"type": "string", "enum": ["urgent_important","not_urgent_important","urgent_not_important","not_urgent_not_important"]},
                            "task_type":        {"type": "string", "enum": ["deep_work","shallow","meeting","admin","personal"]},
                            "depends_on":       {"type": "array", "items": {"type": "string"}},
                            "notes":            {"type": "string"},
                        },
                        "required": ["title","duration_minutes","quadrant","task_type"],
                    },
                },
                "clarification_needed": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Вопросы пользователю, если задача неоднозначна",
                },
            },
            "required": ["tasks"],
        },
    },
]


class WeeklyPlannerOrchestrator:
    def __init__(self):
        self.calendar  = CalendarAgent()
        self.tasks: list[Task] = []
        self.prefs = PREFS
        # Sub-agents
        self.task_master = TaskMaster()
        self.scheduler   = Scheduler(self.calendar)
        self.executor    = CalendarExecutor(self.calendar)
        self.reviewer    = Reviewer(self.calendar)

    def _system_prompt(self) -> str:
        now = datetime.now()
        return (
            f"Ты — НейроРитм, интеллектуальный планировщик недели. Сегодня {now.strftime('%A %Y-%m-%d')}, часовой пояс {TIMEZONE}.\n"
            "Думай пошагово. Классифицируй задачи по матрице Эйзенхауэра. "
            "Оценивай реалистичные длительности. Уважай биоритм пользователя.\n"
            "Если задача неоднозначна — добавь вопрос в clarification_needed.\n"
            "Отвечай только вызовом инструмента. Общайся на русском языке."
        )

    # ── Сбор задач (с уточнениями) ────────────────────────────────────────

    def collect_tasks(self, raw_input: str) -> list[Task]:
        """Claude парсит задачи, при необходимости задаёт уточняющие вопросы."""
        console.print("[bold cyan]Разбираю задачи...[/bold cyan]")

        tool_calls = _llm_tools(
            system=self._system_prompt(),
            user=f"Разбери и классифицируй:\n\n{raw_input}",
            tools=TOOLS,
            max_tokens=3000,
        )

        tasks: list[Task] = []
        clarifications: list[str] = []

        for call in tool_calls:
            if call["name"] == "parse_tasks":
                clarifications = call["input"].get("clarification_needed", [])
                for t in call["input"]["tasks"]:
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

        # Агентные уточнения — задаём вопросы пользователю
        if clarifications and self.prefs.planning.ask_clarifications:
            console.print(Panel(
                "\n".join(f"  {i+1}. {q}" for i, q in enumerate(clarifications)),
                title="[yellow]Уточняющие вопросы[/yellow]",
                border_style="yellow",
            ))
            answers = Prompt.ask("Ваши ответы (через точку с запятой, или Enter чтобы пропустить)")
            if answers.strip():
                # Повторный вызов с ответами пользователя
                followup = f"Уточнения от пользователя: {answers}\n\nИсходные задачи:\n{raw_input}"
                tasks = self.collect_tasks(followup)
                return tasks

        self.tasks = tasks
        return tasks

    # ── Оценка приоритетов ────────────────────────────────────────────────

    def evaluate_priorities(self) -> list[Task]:
        now = datetime.now()
        ordered = resolve_dependencies(sort_tasks(self.tasks, now))
        self.tasks = ordered
        return ordered

    # ── Планирование недели (5 шагов) ────────────────────────────────────

    def weekly_planning_loop(self, raw_input: str, reschedule: bool = False) -> str:
        """
        Полный цикл планирования:
        1. Собрать задачи (с уточнениями)
        2. Оценить приоритеты (Eisenhower + MoSCoW)
        3. Применить биоритм
        4. Оптимизировать и записать в Calendar
        5. Выдать summary + HTML артефакт
        """
        now        = datetime.now()
        week_start = now - timedelta(days=now.weekday())

        # ── Шаг 1: Сбор задач ────────────────────────────────────────────
        console.rule("[bold]Шаг 1: Сбор задач[/bold]")
        log.info("Начало планирования недели %s", week_start.strftime("%d.%m.%Y"))
        self.collect_tasks(raw_input)
        console.print(f"  Найдено задач: [bold]{len(self.tasks)}[/bold]")
        log.info("Разобрано задач: %d", len(self.tasks))

        # ── Шаг 2: Приоритизация ─────────────────────────────────────────
        console.rule("[bold]Шаг 2: Приоритизация[/bold]")
        self.evaluate_priorities()
        self._print_task_table()

        # ── Шаг 3: Биоритм + dry-run план ────────────────────────────────
        console.rule("[bold]Шаг 3: Биоритм + построение плана[/bold]")
        if reschedule:
            week_str = f"{week_start.strftime('%d.%m')}–{(week_start + timedelta(days=4)).strftime('%d.%m')}"
            # Сначала считаем сколько событий будет удалено
            ai_events = [
                e for e in self.calendar.list_events(week_start, week_start + timedelta(days=5))
                if (e.get("summary","")).startswith("[AI]")
            ]
            if not confirm_reschedule(week_str, len(ai_events)):
                console.print("[yellow]Перепланирование отменено.[/yellow]")
                return ""
            cleared = self.executor.clear_week(week_start)
            console.print(f"  [yellow]Удалено {cleared} старых [AI]-событий[/yellow]")
            log.info("Удалено AI-событий: %d", cleared)

        plan = self.scheduler.build_plan(self.tasks, week_start)
        console.print(self.scheduler.format_plan(plan))
        log.info("План построен: %d/%d задач размещено",
                 len([p for p in plan if not p.get("unplaced")]), len(plan))

        # Валидация плана
        ok, warnings = self.reviewer.validate_plan(plan)
        if warnings:
            log.warning("Предупреждения валидации: %s", "; ".join(warnings))

        # ── Шаг 4: Подтверждение + запись в Calendar ─────────────────────
        console.rule("[bold]Шаг 4: Запись в Google Calendar[/bold]")
        if self.prefs.planning.auto_schedule:
            confirmed = True
            log.info("Авторежим — подтверждение не требуется")
        else:
            confirmed = confirm_plan(plan, warnings if not ok else None)

        created = []
        if confirmed:
            try:
                created = self.executor.execute_plan(plan)
                console.print(f"  [green]✓ Создано событий: {len(created)}[/green]")
                log.info("Создано событий в Calendar: %d", len(created))
            except Exception as e:
                log.error("Ошибка записи в Calendar: %s", e)
                console.print(f"  [red]✗ Ошибка: {e}[/red]")
        else:
            console.print("  [yellow]Отменено. События не созданы.[/yellow]")
            log.info("Запись в Calendar отменена пользователем")

        # ── Шаг 5: Summary + HTML артефакт ───────────────────────────────
        console.rule("[bold]Шаг 5: Summary + HTML отчёт[/bold]")
        summary = self._build_summary(plan, created)
        console.print(Panel(summary, title="[bold green]Итоги планирования[/bold green]", border_style="green"))
        log.info("Планирование завершено. %s", summary.replace("\n", " | "))

        try:
            html_path = generate_html(plan, week_start, summary_text=summary)
            console.print(f"  [bold]HTML-план сохранён:[/bold] {html_path}")
            log.info("HTML-план: %s", html_path)
        except Exception as e:
            log.error("Ошибка генерации HTML: %s", e)
            html_path = ""

        if Confirm.ask("Открыть HTML-план в браузере?", default=True):
            webbrowser.open(f"file:///{html_path.replace(chr(92), '/')}")

        return html_path

    def _build_summary(self, plan: list[dict], created: list[dict]) -> str:
        placed   = [p for p in plan if not p.get("unplaced") and p.get("start")]
        unplaced = [p for p in plan if p.get("unplaced")]
        total_m  = sum((p["end"] - p["start"]).seconds // 60 for p in placed)
        deep_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "deep_work")
        meet_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "meeting")
        load_pct = round(total_m / (5 * 10 * 60) * 100)

        lines = [
            f"Задач запланировано: {len(placed)} / {len(plan)}",
            f"Событий создано в Calendar: {len(created)}",
            f"Не размещено: {len(unplaced)}",
            f"Deep Work: {deep_m//60}ч {deep_m%60}м",
            f"Встречи: {meet_m//60}ч {meet_m%60}м",
            f"Загрузка недели: {load_pct}%",
        ]
        if unplaced:
            lines.append("\nНе размещены:")
            for p in unplaced:
                lines.append(f"  • {p['title']}")
        return "\n".join(lines)

    # ── Helpers ───────────────────────────────────────────────────────────

    def _print_task_table(self) -> None:
        table = Table(title="Задачи", show_lines=True, header_style="bold cyan")
        table.add_column("Задача", style="cyan", max_width=35)
        table.add_column("Тип")
        table.add_column("Квадрант")
        table.add_column("Длит.", justify="right")
        table.add_column("Приоритет", justify="right")
        for t in self.tasks:
            q_color = {"urgent_important": "red", "not_urgent_important": "green",
                       "urgent_not_important": "yellow", "not_urgent_not_important": "dim"}.get(t.quadrant.value, "white")
            table.add_row(
                t.title, t.task_type.value,
                f"[{q_color}]{t.quadrant.value}[/{q_color}]",
                f"{t.duration_minutes}м", f"{t.priority_score:.2f}",
            )
        console.print(table)

    def _weekly_review(self) -> str:
        console.print("[bold cyan]Генерирую еженедельный обзор...[/bold cyan]")
        report = self.reviewer.weekly_review()
        console.print(Panel(report, title="[bold]Еженедельный обзор[/bold]", border_style="blue"))
        return report

    def _export_review(self, content: str, plan: list[dict] | None = None) -> None:
        """Интерактивный экспорт в Notion или Google Docs."""
        console.print("\nЭкспортировать в:")
        console.print("  [cyan]1[/cyan] — Notion")
        console.print("  [cyan]2[/cyan] — Google Docs")
        console.print("  [cyan]3[/cyan] — Оба сервиса")
        console.print("  [cyan]0[/cyan] — Отмена")

        choice = Prompt.ask("Выбор", choices=["0","1","2","3"], default="0")
        if choice == "0":
            return

        now        = datetime.now()
        week_start = now - timedelta(days=now.weekday())
        week_end   = week_start + timedelta(days=4)
        title      = f"Обзор недели {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}"
        doc_content = review_to_markdown(title, content, week_start)

        exported: list[str] = []

        if choice in ("1", "3"):
            try:
                exporter = NotionExporter()
                url = exporter.export_review(title, doc_content)
                console.print(f"  [green]✓ Notion:[/green] {url}")
                exported.append(f"Notion: {url}")
            except Exception as e:
                console.print(f"  [red]✗ Notion: {e}[/red]")
                log.error("Экспорт в Notion: %s", e)

        if choice in ("2", "3"):
            try:
                exporter = GoogleDocsExporter()
                url = exporter.export_review(title, doc_content)
                console.print(f"  [green]✓ Google Docs:[/green] {url}")
                exported.append(f"Google Docs: {url}")
            except Exception as e:
                console.print(f"  [red]✗ Google Docs: {e}[/red]")
                log.error("Экспорт в Google Docs: %s", e)

        if plan and exported:
            if Confirm.ask("Также экспортировать план недели?", default=False):
                plan_content = _plan_to_markdown(plan, week_start)
                plan_title   = f"План недели {week_start.strftime('%d.%m.%Y')}"
                if choice in ("1", "3"):
                    try:
                        NotionExporter().export_review(plan_title, plan_content)
                        console.print(f"  [green]✓ План → Notion[/green]")
                    except Exception as e:
                        console.print(f"  [red]✗ План → Notion: {e}[/red]")
                if choice in ("2", "3"):
                    try:
                        GoogleDocsExporter().export_review(plan_title, plan_content)
                        console.print(f"  [green]✓ План → Google Docs[/green]")
                    except Exception as e:
                        console.print(f"  [red]✗ План → Google Docs: {e}[/red]")

    # ── Интерактивный режим ───────────────────────────────────────────────

    def run_interactive(self) -> None:
        console.print(Panel(
            "[bold]🧠 НейроРитм[/bold]\n\n"
            "[cyan]агент[/cyan]        — полный пайплайн (5 шагов)\n"
            "[cyan]план[/cyan]         — быстрый режим без агентов\n"
            "[cyan]перепланировать[/cyan] — сброс и пересоздание плана\n"
            "[cyan]обзор[/cyan]        — еженедельный отчёт\n"
            "[cyan]экспорт[/cyan]      — экспорт в Notion / Google Docs\n"
            "[cyan]настройки[/cyan]    — показать user_preferences.json\n"
            "[cyan]выход[/cyan]        — завершить",
            title="Добро пожаловать",
            border_style="blue",
        ))

        buffer: list[str] = []

        while True:
            try:
                line = Prompt.ask("\n[bold blue]>[/bold blue]").strip()
            except (KeyboardInterrupt, EOFError):
                break

            if line.lower() in ("выход", "quit", "exit"):
                console.print("До свидания!")
                break

            elif line.lower() in ("агент", "agent"):
                raw = self._collect_raw_input(buffer)
                buffer = []
                if raw:
                    self.weekly_planning_loop(raw)

            elif line.lower() in ("план", "schedule"):
                raw = self._collect_raw_input(buffer)
                buffer = []
                if raw:
                    self.collect_tasks(raw)
                self._print_task_table()
                if Confirm.ask("Запланировать в Google Calendar?"):
                    week_start = datetime.now() - timedelta(days=datetime.now().weekday())
                    plan = self.scheduler.build_plan(self.tasks, week_start)
                    self.executor.execute_plan(plan)

            elif line.lower() in ("перепланировать", "reschedule"):
                raw = self._collect_raw_input(buffer)
                buffer = []
                if raw:
                    self.weekly_planning_loop(raw, reschedule=True)

            elif line.lower() in ("обзор", "review"):
                report = self._weekly_review()
                if report and Confirm.ask("Экспортировать обзор?", default=False):
                    self._export_review(report, self.scheduler.build_plan(self.tasks, datetime.now() - timedelta(days=datetime.now().weekday())) if self.tasks else None)

            elif line.lower() in ("экспорт", "export"):
                console.print("[bold cyan]Генерирую обзор для экспорта...[/bold cyan]")
                report = self.reviewer.weekly_review()
                console.print(Panel(report, title="[bold]Обзор[/bold]", border_style="blue"))
                plan = self.scheduler.build_plan(self.tasks, datetime.now() - timedelta(days=datetime.now().weekday())) if self.tasks else None
                self._export_review(report, plan)

            elif line.lower() in ("настройки", "prefs", "preferences"):
                prefs_path = Path(__file__).parent.parent / "user_preferences.json"
                console.print(Panel(
                    prefs_path.read_text(encoding="utf-8"),
                    title=f"[bold]{prefs_path}[/bold]",
                    border_style="dim",
                ))

            elif line:
                buffer.append(line)
                console.print(f"  [dim]Добавлено в буфер. Введите 'агент' или 'план' для обработки.[/dim]")

    def _collect_raw_input(self, buffer: list[str]) -> str:
        if buffer:
            return "\n".join(buffer)
        console.print("Введите задачи (пустая строка = конец ввода):")
        lines = []
        while True:
            ln = Prompt.ask("  ").strip()
            if not ln:
                break
            lines.append(ln)
        return "\n".join(lines)


# ── Cron / schedule режим ─────────────────────────────────────────────────

def run_scheduled(tasks_file: str | None = None) -> None:
    """
    Запуск по расписанию (cron).
    Читает задачи из файла или использует фиксированный набор.

    Добавить в cron (каждый понедельник в 08:00):
        0 8 * * 1 cd /path/to/AI-planner && python -m planner.main --schedule
    """
    planner = WeeklyPlannerOrchestrator()

    if tasks_file and Path(tasks_file).exists():
        raw = Path(tasks_file).read_text(encoding="utf-8")
    else:
        # Стандартный промпт для автоматического режима
        raw = (
            "Еженедельное планирование. Проверь задачи прошлой недели "
            "и предложи план на текущую неделю на основе незавершённых и новых задач."
        )

    console.print(f"[bold cyan]Автоматический запуск планировщика — {datetime.now().strftime('%d.%m.%Y %H:%M')}[/bold cyan]")
    html_path = planner.weekly_planning_loop(raw)
    console.print(f"[green]Готово. HTML-план: {html_path}[/green]")


if __name__ == "__main__":
    import sys
    if "--schedule" in sys.argv:
        tasks_file = sys.argv[sys.argv.index("--schedule") + 1] if len(sys.argv) > sys.argv.index("--schedule") + 1 else None
        run_scheduled(tasks_file)
    else:
        planner = WeeklyPlannerOrchestrator()
        planner.run_interactive()
