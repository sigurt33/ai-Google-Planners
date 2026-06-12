"""
Pywinpty-обёртка для режима inject.

Запускает интерактивную сессию `claude` в псевдо-терминале (ConPTY) и
параллельно следит за файлом `telegram_bridge/.inject.fifo`. Каждая новая
строка, дописанная в этот файл (например, ботом из Telegram), отправляется
в stdin живой сессии Claude как будто её набрал пользователь.

Запуск:
    python -m telegram_bridge.inject_runner
    python telegram_bridge\\inject_runner.py --cmd "claude --dangerously-skip-permissions"

Зависимости:
    pip install pywinpty

Останов: Ctrl+C в окне обёртки (или закрыть Claude изнутри).
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

# Принудительно переводим вывод/ввод в UTF-8, иначе на Windows
# cp1252 падает на любых не-ASCII символах (стрелки, кириллица и т.п.).
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

try:
    from winpty import PtyProcess  # pywinpty
except ImportError:
    print("[inject_runner] Нужен пакет pywinpty:  pip install pywinpty", file=sys.stderr)
    sys.exit(1)

FIFO_PATH = Path(__file__).parent / ".inject.fifo"
POLL_INTERVAL = 0.25  # сек, как часто опрашивать файл


def _ensure_fifo() -> None:
    FIFO_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not FIFO_PATH.exists():
        FIFO_PATH.touch()


def _pty_reader(pty: PtyProcess, stop: threading.Event) -> None:
    """Читаем вывод Claude → печатаем в наш stdout."""
    while not stop.is_set():
        try:
            data = pty.read(4096)
        except EOFError:
            stop.set()
            return
        except Exception as e:
            print(f"\n[inject_runner] pty read error: {e}", file=sys.stderr)
            stop.set()
            return
        if not data:
            time.sleep(0.01)
            continue
        try:
            sys.stdout.write(data)
            sys.stdout.flush()
        except Exception:
            pass


def _stdin_forwarder(pty: PtyProcess, stop: threading.Event) -> None:
    """Пересылаем ввод пользователя в pty (чтобы можно было работать руками)."""
    try:
        import msvcrt  # Windows only
    except ImportError:
        return
    while not stop.is_set():
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch == "\r":
                ch = "\r\n"
            try:
                pty.write(ch)
            except Exception:
                stop.set()
                return
        else:
            time.sleep(0.02)


def _fifo_tailer(pty: PtyProcess, stop: threading.Event) -> None:
    """Следим за .inject.fifo и пушим новые строки в pty."""
    pos = FIFO_PATH.stat().st_size  # стартуем с конца — старое не реиграем
    buf = ""
    while not stop.is_set():
        try:
            size = FIFO_PATH.stat().st_size
        except FileNotFoundError:
            _ensure_fifo()
            pos = 0
            time.sleep(POLL_INTERVAL)
            continue

        if size < pos:
            pos = 0  # файл был очищен/пересоздан

        if size > pos:
            try:
                with FIFO_PATH.open("r", encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
            except Exception as e:
                print(f"\n[inject_runner] fifo read error: {e}", file=sys.stderr)
                time.sleep(POLL_INTERVAL)
                continue

            buf += chunk
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.rstrip("\r")
                if not line:
                    continue
                try:
                    pty.write(line + "\r")
                    sys.stdout.write(f"\n[inject_runner] → {line}\n")
                    sys.stdout.flush()
                except Exception as e:
                    print(f"\n[inject_runner] pty write error: {e}", file=sys.stderr)
                    stop.set()
                    return
        time.sleep(POLL_INTERVAL)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--cmd",
        default=os.getenv("INJECT_CLAUDE_CMD", "claude"),
        help="Команда запуска Claude Code (по умолчанию 'claude').",
    )
    parser.add_argument(
        "--cwd",
        default=str(Path(__file__).parent.parent),
        help="Рабочий каталог Claude (по умолчанию корень репо).",
    )
    parser.add_argument("--cols", type=int, default=120)
    parser.add_argument("--rows", type=int, default=32)
    args = parser.parse_args()

    _ensure_fifo()

    print(f"[inject_runner] FIFO:  {FIFO_PATH}")
    print(f"[inject_runner] Запуск: {args.cmd}  (cwd={args.cwd})")
    print("[inject_runner] Пиши в чате — обёртка будет вставлять в живой Claude.\n")

    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")

    pty = PtyProcess.spawn(
        args.cmd,
        dimensions=(args.rows, args.cols),
        cwd=args.cwd,
        env=env,
    )

    stop = threading.Event()
    threads = [
        threading.Thread(target=_pty_reader,     args=(pty, stop), daemon=True),
        threading.Thread(target=_stdin_forwarder, args=(pty, stop), daemon=True),
        threading.Thread(target=_fifo_tailer,    args=(pty, stop), daemon=True),
    ]
    for t in threads:
        t.start()

    try:
        while not stop.is_set() and pty.isalive():
            time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n[inject_runner] Ctrl+C — закрываю сессию")
    finally:
        stop.set()
        try:
            pty.terminate(force=True)
        except Exception:
            pass

    return 0


if __name__ == "__main__":
    sys.exit(main())
