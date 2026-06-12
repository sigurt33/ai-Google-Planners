"""
Hook-обработчик Claude Code → Telegram.
Вызывается из .claude/settings.json для каждого события.

Читает JSON хука из stdin, переводит на русский, шлёт в Telegram.
Возврат: exit 0 (не блокирует Claude).
"""
from __future__ import annotations
import json
import os
import sys
import time
from pathlib import Path

# Загружаем токен из .env
ENV_PATH = Path(__file__).parent.parent / ".env"
if ENV_PATH.exists():
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("TELEGRAM_") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

LOG_FILE = Path(__file__).parent / "events.log"

EVENT_LABELS = {
    "UserPromptSubmit": "📝 Ты отправил промпт",
    "Notification":     "🔔 Claude ждёт ввода",
    "Stop":             "✅ Claude закончил ответ",
    "SubagentStop":     "🤖 Subagent закончил",
    "PreToolUse":       "🛠 Вызов инструмента",
    "PostToolUse":      "✓ Инструмент выполнен",
    "SessionStart":     "🚀 Сессия начата",
    "SessionEnd":       "🛑 Сессия завершена",
    "PreCompact":       "📦 Сжатие контекста",
}


def _short(text: str, n: int = 300) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def _format(event: dict) -> str:
    name      = event.get("hook_event_name", "?")
    label     = EVENT_LABELS.get(name, f"⚙ {name}")
    cwd       = event.get("cwd", "")
    project   = Path(cwd).name if cwd else ""
    lines     = [f"*{label}*"]
    if project:
        lines.append(f"_проект: {project}_")

    if name == "UserPromptSubmit":
        lines.append("")
        lines.append(_short(event.get("prompt", ""), 500))

    elif name == "Notification":
        lines.append("")
        lines.append(_short(event.get("message", ""), 500))

    elif name in ("Stop", "SubagentStop"):
        # Можно достать последнее сообщение из transcript_path если нужно
        pass

    elif name == "PreToolUse":
        tool  = event.get("tool_name", "?")
        inp   = event.get("tool_input", {}) or {}
        lines.append(f"🔧 `{tool}`")
        # Показываем главное поле инструмента
        for key in ("command", "file_path", "pattern", "url", "prompt"):
            if key in inp:
                lines.append(f"`{key}`: {_short(str(inp[key]), 200)}")
                break

    elif name == "PostToolUse":
        tool = event.get("tool_name", "?")
        lines.append(f"✓ `{tool}`")

    elif name == "SessionStart":
        src = event.get("source", "")
        if src:
            lines.append(f"источник: `{src}`")

    return "\n".join(lines)


def _send(text: str) -> bool:
    if not TOKEN or not CHAT_ID:
        return False
    import requests
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "Markdown"},
            timeout=5,
        )
        return r.status_code == 200
    except Exception:
        return False


def main() -> int:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return 0

    # Лог события (для отладки)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"\n--- {time.strftime('%H:%M:%S')} ---\n{raw[:1000]}\n")
    except Exception:
        pass

    text = _format(event)
    _send(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
