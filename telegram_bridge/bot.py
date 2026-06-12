"""
Telegram-бот: приём команд от пользователя и выполнение в Claude Code.

Запуск: python -m telegram_bridge.bot
       (или: python telegram_bridge/bot.py)

Режимы выполнения команд (выбираются inline-кнопкой):
  A) headless    — claude -p "<текст>"  (новая сессия для каждой команды)
  B) queue       — пишем в файл очереди .queue.txt (ты подгружаешь вручную)
  C) inject      — пишем в named pipe живой сессии (требует pipe-обёртки)
"""
from __future__ import annotations
import json
import logging
import os
import subprocess
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env", override=True)

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters,
)

logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("tg_bridge")

TOKEN      = os.getenv("TELEGRAM_BOT_TOKEN", "")
ALLOWED    = [int(x) for x in os.getenv("TELEGRAM_ALLOWED_USERS", "").split(",") if x.strip().isdigit()]
DEFAULT_CWD = os.getenv("TELEGRAM_CC_CWD", str(Path(__file__).parent.parent))

STATE_FILE = Path(__file__).parent / "state.json"
QUEUE_FILE = Path(__file__).parent / ".queue.txt"

# Состояние: предпочитаемый режим на пользователя
_state: dict = {"mode": {}}  # {user_id: "headless"|"queue"|"inject"}


def _load_state():
    global _state
    if STATE_FILE.exists():
        try:
            _state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass


def _save_state():
    STATE_FILE.write_text(json.dumps(_state, ensure_ascii=False, indent=2), encoding="utf-8")


def _allowed(update: Update) -> bool:
    if not ALLOWED:
        return True
    return update.effective_user and update.effective_user.id in ALLOWED


# Pending: для запоминания текста до выбора режима
PENDING: dict[int, str] = {}


# ── Команды ──────────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else "?"
    cid = update.effective_chat.id if update.effective_chat else "?"
    await update.message.reply_text(
        f"🤖 *Claude Code ↔ Telegram*\n\n"
        f"Твой `user_id`: `{uid}`\n"
        f"`chat_id`: `{cid}`\n\n"
        f"Добавь `chat_id` в .env как `TELEGRAM_CHAT_ID` — тогда уведомления от Claude будут приходить сюда.\n\n"
        "*Команды:*\n"
        "`/mode` — выбрать режим выполнения\n"
        "`/queue` — показать очередь\n"
        "`/clear` — очистить очередь\n\n"
        "Просто отправь текст — спрошу как выполнить.",
        parse_mode="Markdown",
    )


async def cmd_mode(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update): return
    uid = update.effective_user.id
    current = _state.get("mode", {}).get(str(uid), "ask")
    keyboard = [
        [InlineKeyboardButton(f"{'✓ ' if current=='headless' else ''}▶️ Headless (claude -p)", callback_data="setmode:headless")],
        [InlineKeyboardButton(f"{'✓ ' if current=='queue' else ''}📋 Очередь (файл)", callback_data="setmode:queue")],
        [InlineKeyboardButton(f"{'✓ ' if current=='inject' else ''}💉 В живую сессию", callback_data="setmode:inject")],
        [InlineKeyboardButton(f"{'✓ ' if current=='ask' else ''}❓ Спрашивать каждый раз", callback_data="setmode:ask")],
    ]
    await update.message.reply_text(
        f"*Текущий режим:* `{current}`\n\nВыбери режим по умолчанию:",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def cmd_queue(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update): return
    if not QUEUE_FILE.exists():
        await update.message.reply_text("Очередь пуста")
        return
    content = QUEUE_FILE.read_text(encoding="utf-8")
    if not content.strip():
        await update.message.reply_text("Очередь пуста")
        return
    await update.message.reply_text(f"*Очередь:*\n```\n{content[:3500]}\n```", parse_mode="Markdown")


async def cmd_clear(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update): return
    QUEUE_FILE.write_text("", encoding="utf-8")
    await update.message.reply_text("🗑 Очередь очищена")


# ── Обработка текста ─────────────────────────────────────────────────────

async def msg_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update): return
    text = update.message.text or ""
    if text.startswith("/"): return

    uid  = update.effective_user.id
    mode = _state.get("mode", {}).get(str(uid), "ask")

    if mode == "ask":
        PENDING[uid] = text
        keyboard = [[
            InlineKeyboardButton("▶️ Headless", callback_data="run:headless"),
            InlineKeyboardButton("📋 В очередь", callback_data="run:queue"),
            InlineKeyboardButton("💉 В сессию", callback_data="run:inject"),
        ]]
        preview = text[:200] + ("…" if len(text) > 200 else "")
        await update.message.reply_text(
            f"*Как выполнить?*\n\n```\n{preview}\n```",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
    else:
        await _execute(update, mode, text)


async def callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update): return
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    uid  = q.from_user.id

    if data.startswith("setmode:"):
        mode = data.split(":", 1)[1]
        _state.setdefault("mode", {})[str(uid)] = mode
        _save_state()
        await q.edit_message_text(f"✓ Режим установлен: `{mode}`", parse_mode="Markdown")
        return

    if data.startswith("run:"):
        mode = data.split(":", 1)[1]
        text = PENDING.pop(uid, "")
        if not text:
            await q.edit_message_text("⌛ Текст потерян (бот перезапускался). Пришли ещё раз.")
            return
        await q.edit_message_text(f"⏳ Выполняю в режиме `{mode}`...", parse_mode="Markdown")
        await _execute_callback(q, mode, text)


async def _execute(update: Update, mode: str, text: str):
    msg = await update.message.reply_text(f"⏳ Режим `{mode}`...", parse_mode="Markdown")
    result = _run(mode, text)
    await msg.edit_text(result[:4000], parse_mode="Markdown")


async def _execute_callback(q, mode: str, text: str):
    result = _run(mode, text)
    await q.message.reply_text(result[:4000], parse_mode="Markdown")


def _run(mode: str, text: str) -> str:
    if mode == "queue":
        with QUEUE_FILE.open("a", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n---\n")
        return f"📋 Добавлено в очередь (`{QUEUE_FILE.name}`).\nПодгрузи в Claude Code командой `/file telegram_bridge/.queue.txt`"

    if mode == "inject":
        pipe = Path(__file__).parent / ".inject.fifo"
        if not pipe.exists():
            return ("💉 Pipe не активирован.\nЗапусти Claude через обёртку, "
                    "которая читает из `telegram_bridge/.inject.fifo`. "
                    "Сейчас доступны только режимы headless и queue.")
        try:
            with pipe.open("a", encoding="utf-8") as f:
                f.write(text + "\n")
            return "💉 Отправлено в живую сессию"
        except Exception as e:
            return f"❌ Ошибка: {e}"

    # headless
    try:
        proc = subprocess.run(
            ["claude", "-p", text],
            cwd=DEFAULT_CWD,
            capture_output=True,
            text=True,
            timeout=600,
            shell=True,
            encoding="utf-8",
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        if not out.strip():
            return "✓ Готово (без вывода)"
        # Telegram limit 4096
        return out[:3900]
    except subprocess.TimeoutExpired:
        return "⏱ Таймаут 10 мин"
    except FileNotFoundError:
        return "❌ Не найден `claude` в PATH. Установи Claude Code CLI."
    except Exception as e:
        return f"❌ Ошибка: {e}"


def main():
    if not TOKEN:
        raise SystemExit("❌ TELEGRAM_BOT_TOKEN не задан в .env")
    _load_state()
    if not ALLOWED:
        log.warning("⚠ TELEGRAM_ALLOWED_USERS пуст — бот доступен всем!")
    log.info("Запуск Telegram-моста...")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("help",   cmd_start))
    app.add_handler(CommandHandler("mode",   cmd_mode))
    app.add_handler(CommandHandler("queue",  cmd_queue))
    app.add_handler(CommandHandler("clear",  cmd_clear))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, msg_text))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
