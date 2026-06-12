"""Интеграция с Google Calendar — OAuth2, CRUD, FreeBusy API, recurring, буферы."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Any

from google.auth.transport.requests import Request
from google.auth.exceptions import TransportError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from planner.config import CREDENTIALS_PATH, TOKEN_PATH, GCAL_SCOPES, PRIMARY_CALENDAR_ID, TIMEZONE
from planner.logger import get_logger

log = get_logger("calendar_agent")

# Буфер после каждого фокус-блока длиннее этого порога (минуты)
DEEP_WORK_BUFFER_THRESHOLD = 90
BUFFER_MINUTES = 15


def get_calendar_service():
    """
    Вернуть аутентифицированный сервис Google Calendar API.
    При первом запуске открывает браузер для OAuth.
    При последующих — обновляет токен автоматически.
    """
    creds: Credentials | None = None

    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, GCAL_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                log.debug("Обновляю OAuth токен...")
                creds.refresh(Request())
                log.info("OAuth токен обновлён")
            except TransportError as e:
                raise ConnectionError(f"Нет соединения с Google: {e}") from e
        else:
            if not CREDENTIALS_PATH.exists():
                raise FileNotFoundError(
                    f"Файл credentials.json не найден: {CREDENTIALS_PATH}\n"
                    "Скачайте его в Google Cloud Console → APIs & Services → Credentials → OAuth 2.0 Client IDs."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, GCAL_SCOPES)
            creds = flow.run_local_server(port=0)
            log.info("OAuth авторизация выполнена")

        TOKEN_PATH.write_text(creds.to_json())

    return build("calendar", "v3", credentials=creds)


class CalendarAgent:
    """Агент для работы с Google Calendar."""

    def __init__(self):
        self.service = get_calendar_service()
        self.calendar_id = PRIMARY_CALENDAR_ID

    # ── Чтение ────────────────────────────────────────────────────────────

    def list_events(self, time_min: datetime, time_max: datetime) -> list[dict]:
        """Получить список событий за период (включая recurring — разворачиваются в отдельные)."""
        try:
            result = (
                self.service.events()
                .list(
                    calendarId=self.calendar_id,
                    timeMin=time_min.isoformat() + "Z",
                    timeMax=time_max.isoformat() + "Z",
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )
            events = result.get("items", [])
            log.debug("list_events: получено %d событий", len(events))
            return events
        except HttpError as e:
            log.error("list_events HTTP ошибка %s: %s", e.status_code, e.reason)
            raise

    def get_free_slots(
        self,
        time_min: datetime,
        time_max: datetime,
        duration_minutes: int = 60,
        buffer_minutes: int = 0,
    ) -> list[tuple[datetime, datetime]]:
        """
        Вернуть список свободных окон длиной не менее duration_minutes.
        buffer_minutes — дополнительный зазор после каждого занятого блока
        (используется для учёта буферов после deep work).
        """
        events = self.list_events(time_min, time_max)
        busy: list[tuple[datetime, datetime]] = []

        for ev in events:
            s = ev["start"].get("dateTime")
            e = ev["end"].get("dateTime")
            if s and e:
                start_dt = datetime.fromisoformat(s)
                end_dt   = datetime.fromisoformat(e)
                # Расширяем занятый блок на буфер, чтобы следующий слот не прилипал вплотную
                busy.append((start_dt, end_dt + timedelta(minutes=buffer_minutes)))

        busy.sort()
        free: list[tuple[datetime, datetime]] = []
        cursor = time_min

        for b_start, b_end in busy:
            if cursor + timedelta(minutes=duration_minutes) <= b_start:
                free.append((cursor, b_start))
            cursor = max(cursor, b_end)

        if cursor + timedelta(minutes=duration_minutes) <= time_max:
            free.append((cursor, time_max))

        return free

    # ── Создание ──────────────────────────────────────────────────────────

    def create_event(
        self,
        title: str,
        start: datetime,
        end: datetime,
        description: str = "",
        reminders: list[int] | None = None,
        color_id: str | None = None,
        recurrence: str | None = None,
        add_buffer: bool = False,
    ) -> dict:
        """
        Создать событие в календаре.

        Args:
            reminders:  список минут до события для popup-уведомлений
            recurrence: RRULE строка, напр. "RRULE:FREQ=WEEKLY;BYDAY=MO,WE"
            add_buffer: если True и длительность > DEEP_WORK_BUFFER_THRESHOLD —
                        создать дополнительное событие-буфер после основного
        """
        body: dict[str, Any] = {
            "summary": title,
            "description": description,
            "start": {"dateTime": start.isoformat(), "timeZone": TIMEZONE},
            "end":   {"dateTime": end.isoformat(),   "timeZone": TIMEZONE},
        }

        if reminders is not None:
            body["reminders"] = {
                "useDefault": False,
                "overrides": [{"method": "popup", "minutes": m} for m in reminders],
            }

        if color_id:
            body["colorId"] = color_id

        if recurrence:
            # API принимает список строк RRULE/EXDATE/RDATE
            body["recurrence"] = [recurrence] if isinstance(recurrence, str) else recurrence

        try:
            event = self.service.events().insert(calendarId=self.calendar_id, body=body).execute()
            log.info("Создано событие: %s @ %s", title, start.strftime("%d.%m %H:%M"))
        except HttpError as e:
            log.error("create_event ошибка %s для '%s': %s", e.status_code, title, e.reason)
            raise

        if add_buffer:
            duration = int((end - start).total_seconds() / 60)
            if duration >= DEEP_WORK_BUFFER_THRESHOLD:
                self._create_buffer_event(end)

        return event

    def _create_buffer_event(self, after: datetime) -> dict:
        """Создать событие-буфер (15 мин, без уведомлений) для восстановления после deep work."""
        body: dict[str, Any] = {
            "summary": "🔄 Буфер / переход",
            "description": "Время для восстановления и переключения контекста",
            "start": {"dateTime": after.isoformat(), "timeZone": TIMEZONE},
            "end":   {"dateTime": (after + timedelta(minutes=BUFFER_MINUTES)).isoformat(), "timeZone": TIMEZONE},
            "colorId": "8",
            "reminders": {"useDefault": False, "overrides": []},
        }
        try:
            ev = self.service.events().insert(calendarId=self.calendar_id, body=body).execute()
            log.debug("Создан буфер @ %s", after.strftime("%H:%M"))
            return ev
        except HttpError as e:
            log.warning("Не удалось создать буфер: %s", e.reason)
            return {}

    def create_recurring_event(
        self,
        title: str,
        start: datetime,
        end: datetime,
        rrule: str,
        description: str = "",
        reminders: list[int] | None = None,
        color_id: str | None = None,
    ) -> dict:
        """
        Создать повторяющееся событие.

        Примеры rrule:
            "RRULE:FREQ=DAILY"                         — каждый день
            "RRULE:FREQ=WEEKLY;BYDAY=MO"               — каждый понедельник
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR"         — пн/ср/пт
            "RRULE:FREQ=WEEKLY;COUNT=4;BYDAY=FR"       — 4 пятницы подряд
            "RRULE:FREQ=MONTHLY;BYDAY=1MO"             — первый понедельник месяца
        """
        return self.create_event(
            title=title,
            start=start,
            end=end,
            description=description,
            reminders=reminders,
            color_id=color_id,
            recurrence=rrule,
        )

    # ── Обновление / удаление ─────────────────────────────────────────────

    def update_event(self, event_id: str, **kwargs) -> dict:
        """Обновить поля существующего события."""
        try:
            event = self.service.events().get(calendarId=self.calendar_id, eventId=event_id).execute()
            event.update(kwargs)
            updated = self.service.events().update(
                calendarId=self.calendar_id, eventId=event_id, body=event
            ).execute()
            log.info("Обновлено событие: %s", event_id)
            return updated
        except HttpError as e:
            log.error("update_event ошибка %s для %s: %s", e.status_code, event_id, e.reason)
            raise

    def delete_event(self, event_id: str) -> None:
        """Удалить событие по ID."""
        try:
            self.service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()
            log.debug("Удалено событие: %s", event_id)
        except HttpError as e:
            if e.status_code == 404:
                log.warning("Событие %s не найдено (уже удалено?)", event_id)
            else:
                log.error("delete_event ошибка %s для %s: %s", e.status_code, event_id, e.reason)
                raise

    def get_freebusy(
        self, time_min: datetime, time_max: datetime, calendar_ids: list[str] | None = None
    ) -> list[tuple[datetime, datetime]]:
        """
        Использует FreeBusy API Google Calendar — точнее чем list_events,
        возвращает только занятые интервалы без деталей событий.
        """
        ids = calendar_ids or [self.calendar_id]
        body = {
            "timeMin": time_min.astimezone(timezone.utc).isoformat(),
            "timeMax": time_max.astimezone(timezone.utc).isoformat(),
            "items":   [{"id": cid} for cid in ids],
        }
        result = self.service.freebusy().query(body=body).execute()
        busy_raw = result.get("calendars", {}).get(ids[0], {}).get("busy", [])
        busy: list[tuple[datetime, datetime]] = []
        for b in busy_raw:
            s = datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
            e = datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
            busy.append((s, e))
        return sorted(busy)

    def get_free_slots_freebusy(
        self,
        time_min: datetime,
        time_max: datetime,
        duration_minutes: int = 60,
        buffer_minutes: int = 0,
    ) -> list[tuple[datetime, datetime]]:
        """
        Свободные слоты через FreeBusy API (предпочтительный метод).
        Быстрее list_events, не раскрывает детали событий.
        """
        busy = self.get_freebusy(time_min, time_max)
        free: list[tuple[datetime, datetime]] = []
        cursor = time_min

        for b_start, b_end in busy:
            b_end_buf = b_end + timedelta(minutes=buffer_minutes)
            if cursor + timedelta(minutes=duration_minutes) <= b_start:
                free.append((cursor, b_start))
            cursor = max(cursor, b_end_buf)

        if cursor + timedelta(minutes=duration_minutes) <= time_max:
            free.append((cursor, time_max))

        return free

    def delete_ai_events_for_week(self, week_start: datetime) -> int:
        """
        Удалить все события с префиксом [AI] за текущую неделю.
        Возвращает количество удалённых событий.
        Используется перед перепланированием недели.
        """
        week_end = week_start + timedelta(days=5)
        events   = self.list_events(week_start, week_end)
        deleted  = 0

        for ev in events:
            if (ev.get("summary") or "").startswith("[AI]"):
                self.delete_event(ev["id"])
                deleted += 1

        return deleted
