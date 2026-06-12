"""
Экспорт еженедельного обзора и плана в Notion и Google Docs.

Notion:  использует Notion API v1 через httpx (нужен NOTION_TOKEN в .env).
GDocs:   использует Google Docs API v1 через google-api-python-client
         (отдельный OAuth-токен с дополнительным scope documents).
"""
from __future__ import annotations
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from google.auth.transport.requests import Request
from google.auth.exceptions import TransportError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from planner.config import CREDENTIALS_PATH
from planner.logger import get_logger

log = get_logger("exporters")

BASE_DIR = Path(__file__).parent.parent

# ── Google Docs — отдельный токен, чтобы не ломать Calendar auth ─────────
GDOCS_SCOPES    = ["https://www.googleapis.com/auth/documents",
                   "https://www.googleapis.com/auth/drive.file"]
GDOCS_TOKEN_PATH = BASE_DIR / ".gdocs_token.json"

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION  = "2022-06-28"


# ══════════════════════════════════════════════════════════════════════════
# Notion Exporter
# ══════════════════════════════════════════════════════════════════════════

class NotionExporter:
    """
    Экспортирует обзор/план как страницу в базу данных Notion.

    Требует в .env:
        NOTION_TOKEN        — Integration Token (Internal integration)
        NOTION_PARENT_PAGE_ID — ID страницы-родителя (или базы данных)

    Как получить:
        1. notion.so → Settings → Integrations → New integration → копировать токен
        2. Открыть нужную страницу → Share → добавить интеграцию
        3. URL страницы: notion.so/.../<PAGE_ID> → скопировать последний UUID
    """

    def __init__(self):
        self.token     = os.getenv("NOTION_TOKEN", "")
        self.parent_id = os.getenv("NOTION_PARENT_PAGE_ID", "")

        if not self.token:
            raise ValueError(
                "NOTION_TOKEN не задан в .env\n"
                "Создайте Internal Integration на https://www.notion.so/my-integrations"
            )
        if not self.parent_id:
            raise ValueError(
                "NOTION_PARENT_PAGE_ID не задан в .env\n"
                "Скопируйте ID страницы из URL: notion.so/.../<PAGE_ID>"
            )

        self.headers = {
            "Authorization":  f"Bearer {self.token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type":   "application/json",
        }

    def export_review(self, title: str, content: str) -> str:
        """
        Создать страницу Notion с обзором.
        Возвращает URL созданной страницы.
        """
        blocks = _markdown_to_notion_blocks(content)
        body: dict[str, Any] = {
            "parent": {"page_id": self.parent_id},
            "icon":   {"type": "emoji", "emoji": "📅"},
            "properties": {
                "title": {
                    "title": [{"type": "text", "text": {"content": title}}]
                }
            },
            "children": blocks[:100],  # Notion limit per request
        }

        try:
            resp = httpx.post(
                f"{NOTION_API_BASE}/pages",
                headers=self.headers,
                json=body,
                timeout=30,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            detail = e.response.text
            log.error("Notion API ошибка %s: %s", e.response.status_code, detail)
            raise RuntimeError(f"Notion API {e.response.status_code}: {detail}") from e

        page = resp.json()
        page_id  = page["id"]
        page_url = page.get("url", f"https://notion.so/{page_id.replace('-', '')}")
        log.info("Notion: создана страница '%s' → %s", title, page_url)

        # Если блоков > 100 — дописываем порциями
        if len(blocks) > 100:
            self._append_blocks(page_id, blocks[100:])

        return page_url

    def export_plan(self, plan: list[dict], week_start: datetime, summary: str = "") -> str:
        """Экспортировать план недели как структурированную страницу Notion."""
        title = f"📅 План недели {week_start.strftime('%d.%m')}–{(week_start.from_isoformat(week_start.isoformat()[:10]) if False else week_start).strftime('%d.%m.%Y')}"
        title = f"📅 План недели {week_start.strftime('%d.%m.%Y')}"
        content = _plan_to_markdown(plan, week_start, summary)
        return self.export_review(title, content)

    def _append_blocks(self, page_id: str, blocks: list[dict]) -> None:
        for i in range(0, len(blocks), 100):
            chunk = blocks[i:i+100]
            resp = httpx.patch(
                f"{NOTION_API_BASE}/blocks/{page_id}/children",
                headers=self.headers,
                json={"children": chunk},
                timeout=30,
            )
            if resp.status_code >= 400:
                log.warning("Notion append blocks ошибка: %s", resp.text)


# ══════════════════════════════════════════════════════════════════════════
# Google Docs Exporter
# ══════════════════════════════════════════════════════════════════════════

class GoogleDocsExporter:
    """
    Экспортирует обзор/план в Google Docs.

    Использует отдельный OAuth-токен (.gdocs_token.json) с scope documents + drive.file.
    При первом использовании откроет браузер для авторизации.
    Существующий токен Google Calendar НЕ затрагивается.
    """

    def __init__(self):
        self.service = _get_docs_service()

    def export_review(self, title: str, content: str) -> str:
        """
        Создать документ Google Docs с обзором.
        Возвращает URL документа.
        """
        doc_id = self._create_doc(title)
        self._insert_content(doc_id, content)
        url = f"https://docs.google.com/document/d/{doc_id}/edit"
        log.info("Google Docs: создан документ '%s' → %s", title, url)
        return url

    def export_plan(self, plan: list[dict], week_start: datetime, summary: str = "") -> str:
        """Экспортировать план недели в Google Docs."""
        title   = f"AI Plan {week_start.strftime('%d.%m.%Y')}"
        content = _plan_to_markdown(plan, week_start, summary)
        return self.export_review(title, content)

    def _create_doc(self, title: str) -> str:
        """Создать пустой документ, вернуть document_id."""
        try:
            doc = self.service.documents().create(body={"title": title}).execute()
            return doc["documentId"]
        except HttpError as e:
            log.error("Google Docs create ошибка: %s", e)
            raise

    def _insert_content(self, doc_id: str, markdown_text: str) -> None:
        """Вставить markdown-текст как форматированный документ."""
        requests = _markdown_to_docs_requests(markdown_text)
        if not requests:
            return
        try:
            self.service.documents().batchUpdate(
                documentId=doc_id,
                body={"requests": requests},
            ).execute()
        except HttpError as e:
            log.error("Google Docs batchUpdate ошибка: %s", e)
            raise


# ══════════════════════════════════════════════════════════════════════════
# Helpers — Markdown → Notion blocks
# ══════════════════════════════════════════════════════════════════════════

def _markdown_to_notion_blocks(text: str) -> list[dict]:
    """Конвертировать markdown-текст в список Notion block objects."""
    blocks: list[dict] = []

    for line in text.splitlines():
        stripped = line.rstrip()

        if not stripped:
            blocks.append({"object": "block", "type": "paragraph",
                            "paragraph": {"rich_text": []}})
            continue

        if stripped.startswith("### "):
            blocks.append(_notion_heading(stripped[4:], level=3))
        elif stripped.startswith("## "):
            blocks.append(_notion_heading(stripped[3:], level=2))
        elif stripped.startswith("# "):
            blocks.append(_notion_heading(stripped[2:], level=1))
        elif stripped.startswith(("- ", "• ", "* ")):
            blocks.append(_notion_bullet(stripped[2:]))
        elif re.match(r"^\d+\.\s", stripped):
            content = re.sub(r"^\d+\.\s", "", stripped)
            blocks.append(_notion_numbered(content))
        elif stripped.startswith("---") or stripped.startswith("═══"):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif stripped.startswith("> "):
            blocks.append(_notion_quote(stripped[2:]))
        else:
            blocks.append(_notion_paragraph(stripped))

    return blocks


def _notion_rich_text(text: str) -> list[dict]:
    """Парсить inline **bold** и `code` в Notion rich_text массив."""
    parts: list[dict] = []
    # Паттерны: **bold**, `code`, обычный текст
    pattern = re.compile(r"(\*\*(.+?)\*\*|`(.+?)`|([^*`]+))")
    for m in pattern.finditer(text):
        if m.group(2):   # **bold**
            parts.append({"type": "text", "text": {"content": m.group(2)},
                          "annotations": {"bold": True}})
        elif m.group(3): # `code`
            parts.append({"type": "text", "text": {"content": m.group(3)},
                          "annotations": {"code": True}})
        else:            # plain
            parts.append({"type": "text", "text": {"content": m.group(4)}})
    return parts or [{"type": "text", "text": {"content": text}}]


def _notion_heading(text: str, level: int) -> dict:
    key = f"heading_{level}"
    return {"object": "block", "type": key, key: {"rich_text": _notion_rich_text(text)}}


def _notion_paragraph(text: str) -> dict:
    return {"object": "block", "type": "paragraph",
            "paragraph": {"rich_text": _notion_rich_text(text)}}


def _notion_bullet(text: str) -> dict:
    return {"object": "block", "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": _notion_rich_text(text)}}


def _notion_numbered(text: str) -> dict:
    return {"object": "block", "type": "numbered_list_item",
            "numbered_list_item": {"rich_text": _notion_rich_text(text)}}


def _notion_quote(text: str) -> dict:
    return {"object": "block", "type": "quote",
            "quote": {"rich_text": _notion_rich_text(text)}}


# ══════════════════════════════════════════════════════════════════════════
# Helpers — Markdown → Google Docs requests
# ══════════════════════════════════════════════════════════════════════════

def _markdown_to_docs_requests(text: str) -> list[dict]:
    """
    Конвертировать markdown в список Google Docs API batchUpdate requests.
    Стратегия: сначала вставить весь текст, затем применить стили.
    """
    requests: list[dict] = []
    lines = text.splitlines()

    # 1. Собрать финальный plain text с маркерами для стилей
    styled_ranges: list[dict] = []  # {start, end, style}
    plain_lines: list[str] = []

    for line in lines:
        s = line.rstrip()
        if s.startswith("### "):
            plain_lines.append(s[4:])
            styled_ranges.append({"line": len(plain_lines)-1, "style": "HEADING_3"})
        elif s.startswith("## "):
            plain_lines.append(s[3:])
            styled_ranges.append({"line": len(plain_lines)-1, "style": "HEADING_2"})
        elif s.startswith("# "):
            plain_lines.append(s[2:])
            styled_ranges.append({"line": len(plain_lines)-1, "style": "HEADING_1"})
        elif s.startswith(("- ", "• ", "* ")):
            plain_lines.append(f"• {s[2:]}")
        elif re.match(r"^\d+\.\s", s):
            plain_lines.append(s)
        else:
            plain_lines.append(s if s else "")

    full_text = "\n".join(plain_lines) + "\n"

    # 2. Вставить весь текст в начало (index 1, т.к. 0 — конец документа у GDocs)
    requests.append({
        "insertText": {
            "location": {"index": 1},
            "text": full_text,
        }
    })

    # 3. Применить заголовочные стили (считаем символьные позиции)
    pos = 1  # GDocs индексирует с 1
    for i, line_text in enumerate(plain_lines):
        line_len = len(line_text) + 1  # +1 за \n
        style_entry = next((r for r in styled_ranges if r["line"] == i), None)
        if style_entry:
            requests.append({
                "updateParagraphStyle": {
                    "range":  {"startIndex": pos, "endIndex": pos + line_len},
                    "paragraphStyle": {"namedStyleType": style_entry["style"]},
                    "fields": "namedStyleType",
                }
            })
        pos += line_len

    return requests


# ══════════════════════════════════════════════════════════════════════════
# Helpers — Plan → Markdown
# ══════════════════════════════════════════════════════════════════════════

def _plan_to_markdown(plan: list[dict], week_start: datetime, summary: str = "") -> str:
    """Конвертировать план (list[dict]) в читаемый markdown для экспорта."""
    placed   = [p for p in plan if not p.get("unplaced") and p.get("start")]
    unplaced = [p for p in plan if p.get("unplaced")]

    total_m  = sum((p["end"] - p["start"]).seconds // 60 for p in placed)
    deep_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "deep_work")
    meet_m   = sum((p["end"] - p["start"]).seconds // 60 for p in placed if p["task_type"] == "meeting")
    load_pct = round(total_m / (5 * 10 * 60) * 100) if placed else 0

    week_end = week_start.replace(day=week_start.day + 4)
    lines = [
        f"# AI Weekly Plan — {week_start.strftime('%d.%m')}–{week_end.strftime('%d.%m.%Y')}",
        "",
        f"> Сгенерировано: {datetime.now().strftime('%d.%m.%Y %H:%M')} · НейроРитм",
        "",
        "## Сводка",
        "",
        f"- **Задач запланировано:** {len(placed)} / {len(plan)}",
        f"- **Deep Work:** {deep_m//60}ч {deep_m%60}м",
        f"- **Встречи:** {meet_m//60}ч {meet_m%60}м",
        f"- **Загрузка недели:** {load_pct}%",
    ]

    if unplaced:
        lines.append(f"- **Не размещено:** {len(unplaced)}")

    if summary:
        lines += ["", "## Детали", "", summary]

    # По дням
    days: dict[str, list[dict]] = {}
    for p in placed:
        key = p["start"].strftime("%A, %d.%m")
        days.setdefault(key, []).append(p)

    type_emoji = {"deep_work": "🧠", "meeting": "👥", "admin": "📋",
                  "shallow": "⚡", "personal": "🏃"}

    lines += ["", "---", "", "## Расписание по дням", ""]
    for day_name, items in sorted(days.items(), key=lambda x: x[1][0]["start"]):
        lines.append(f"### {day_name}")
        lines.append("")
        for it in sorted(items, key=lambda x: x["start"]):
            emoji  = type_emoji.get(it["task_type"], "•")
            buf    = " *(+15м буфер)*" if it.get("needs_buffer") else ""
            score  = f" · ★ {it['score']:.1f}" if it.get("score") else ""
            lines.append(
                f"- **{it['start'].strftime('%H:%M')}–{it['end'].strftime('%H:%M')}** "
                f"{emoji} {it['title']}{buf}{score}"
            )
        lines.append("")

    if unplaced:
        lines += ["---", "", "## Не размещено", ""]
        for p in unplaced:
            lines.append(f"- ~~{p['title']}~~")

    return "\n".join(lines)


def review_to_markdown(title: str, content: str, week_start: datetime | None = None) -> str:
    """Обернуть текст обзора в полноценный markdown-документ для экспорта."""
    date_str = week_start.strftime("%d.%m.%Y") if week_start else datetime.now().strftime("%d.%m.%Y")
    header = (
        f"# {title}\n\n"
        f"> Дата: {date_str} · Источник: НейроРитм\n\n"
        "---\n\n"
    )
    return header + content


# ══════════════════════════════════════════════════════════════════════════
# Google Docs OAuth helper
# ══════════════════════════════════════════════════════════════════════════

def _get_docs_service():
    """Аутентифицировать Google Docs API (отдельный токен от Calendar)."""
    creds: Credentials | None = None

    if GDOCS_TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(GDOCS_TOKEN_PATH, GDOCS_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                log.info("Google Docs OAuth токен обновлён")
            except TransportError as e:
                raise ConnectionError(f"Нет соединения с Google: {e}") from e
        else:
            if not CREDENTIALS_PATH.exists():
                raise FileNotFoundError(
                    f"credentials.json не найден: {CREDENTIALS_PATH}\n"
                    "Скачайте в Google Cloud Console → APIs & Services → Credentials"
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, GDOCS_SCOPES)
            creds = flow.run_local_server(port=0)
            log.info("Google Docs OAuth авторизация выполнена")

        GDOCS_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    return build("docs", "v1", credentials=creds)
