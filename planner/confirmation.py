"""
Модуль подтверждения действий перед записью в Google Calendar.
Используется в main.py и agents.py для деструктивных операций.
"""
from __future__ import annotations
from datetime import datetime

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import Confirm, Prompt

from planner.logger import get_logger

log     = get_logger("confirmation")
console = Console()


def confirm_plan(plan: list[dict], warnings: list[str] | None = None) -> bool:
    """
    Показать детальный план и запросить подтверждение перед записью в Calendar.
    Возвращает True если пользователь подтвердил.
    """
    placed   = [p for p in plan if not p.get("unplaced") and p.get("start")]
    unplaced = [p for p in plan if p.get("unplaced")]

    # ── Предупреждения ────────────────────────────────────────────────────
    if warnings:
        console.print(Panel(
            "\n".join(f"  ⚠ {w}" for w in warnings),
            title="[yellow]Предупреждения[/yellow]",
            border_style="yellow",
        ))

    # ── Сводная таблица ───────────────────────────────────────────────────
    total_m  = sum((p["end"] - p["start"]).seconds // 60 for p in placed)
    deep_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "deep_work")
    load_pct = round(total_m / (5 * 10 * 60) * 100)

    console.print(Panel(
        f"  Событий к созданию:  [bold]{len(placed)}[/bold]\n"
        f"  Не размещено:        [yellow]{len(unplaced)}[/yellow]\n"
        f"  Deep Work:           [cyan]{deep_m//60}ч {deep_m%60}м[/cyan]\n"
        f"  Загрузка недели:     {'[red]' if load_pct > 85 else '[green]'}{load_pct}%[/]\n"
        f"  Диапазон:            {placed[0]['start'].strftime('%d.%m')} — {placed[-1]['end'].strftime('%d.%m.%Y')}",
        title="[bold]Итоги плана[/bold]",
        border_style="blue",
    ))

    # ── Детальный список событий ──────────────────────────────────────────
    table = Table(show_header=True, header_style="bold", show_lines=False)
    table.add_column("День",    style="dim",  width=12)
    table.add_column("Время",   width=14)
    table.add_column("Задача",  style="cyan", max_width=40)
    table.add_column("Тип",     width=12)
    table.add_column("Оценка",  justify="right", width=8)

    type_icons = {"deep_work":"🧠","meeting":"👥","admin":"📋","shallow":"⚡","personal":"🏃"}

    for p in sorted(placed, key=lambda x: x["start"]):
        icon = type_icons.get(p["task_type"], "•")
        buf  = " +буфер" if p.get("needs_buffer") else ""
        table.add_row(
            p["start"].strftime("%a %d.%m"),
            f"{p['start'].strftime('%H:%M')}–{p['end'].strftime('%H:%M')}",
            f"{p['title']}{buf}",
            f"{icon} {p['task_type']}",
            f"{p['score']:.1f}",
        )

    if unplaced:
        table.add_row("", "", "", "", "")
        for p in unplaced:
            table.add_row("[yellow]—[/yellow]", "[yellow]не размещено[/yellow]",
                          f"[yellow]{p['title']}[/yellow]", "—", "—")

    console.print(table)

    # ── Подтверждение ─────────────────────────────────────────────────────
    console.print()
    confirmed = Confirm.ask(
        f"[bold]Записать {len(placed)} событий в Google Calendar?[/bold]",
        default=False,
    )

    if confirmed:
        log.info("Пользователь подтвердил запись %d событий в Calendar", len(placed))
    else:
        log.info("Пользователь отменил запись в Calendar")

    return confirmed


def confirm_reschedule(week_str: str, ai_count: int) -> bool:
    """Подтверждение перед удалением и перепланированием недели."""
    console.print(Panel(
        f"  Неделя:              [bold]{week_str}[/bold]\n"
        f"  AI-событий к удалению: [red]{ai_count}[/red]\n\n"
        f"  [dim]Будут удалены все события с префиксом [AI].[/dim]\n"
        f"  [dim]События без префикса [AI] не затрагиваются.[/dim]",
        title="[red]Подтверждение перепланирования[/red]",
        border_style="red",
    ))
    confirmed = Confirm.ask(
        "[bold red]Удалить старые AI-события и создать новый план?[/bold red]",
        default=False,
    )
    if confirmed:
        log.warning("Пользователь подтвердил удаление %d AI-событий за %s", ai_count, week_str)
    return confirmed


def confirm_delete_event(title: str, event_id: str) -> bool:
    """Подтверждение перед удалением одного события."""
    console.print(f"\n[yellow]⚠ Удалить событие?[/yellow] [bold]{title}[/bold] (ID: {event_id})")
    return Confirm.ask("Подтвердить удаление?", default=False)


def ask_clarification(questions: list[str]) -> str:
    """Задать уточняющие вопросы пользователю, вернуть ответ строкой."""
    if not questions:
        return ""
    console.print(Panel(
        "\n".join(f"  {i+1}. {q}" for i, q in enumerate(questions)),
        title="[yellow]Уточняющие вопросы от Claude[/yellow]",
        border_style="yellow",
    ))
    return Prompt.ask(
        "Ваши ответы через ';' (или Enter чтобы пропустить)",
        default="",
    )
