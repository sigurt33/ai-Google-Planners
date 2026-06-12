"""
Настройка OAuth2 для Google Calendar API.

ИНСТРУКЦИЯ (выполнить один раз перед первым запуском планировщика):

Шаг 1 — Создать проект в Google Cloud Console
─────────────────────────────────────────────
1. Открыть: https://console.cloud.google.com/
2. Нажать "Выбрать проект" → "Новый проект" → назвать "AI-Planner" → Создать
3. Убедиться, что выбран именно этот проект (вверху страницы)

Шаг 2 — Включить Google Calendar API
──────────────────────────────────────
1. Перейти: APIs & Services → Enable APIs & Services
2. Найти "Google Calendar API" → Включить

Шаг 3 — Настроить OAuth consent screen
─────────────────────────────────────────
1. Перейти: APIs & Services → OAuth consent screen
2. User Type: External → Создать
3. Заполнить:
   - App name: НейроРитм
   - User support email: ваш email
   - Developer contact email: ваш email
4. Нажать "Сохранить и продолжить" на всех шагах (Scopes и Test users можно пропустить)
5. На последнем шаге — "Вернуться на Dashboard"

Шаг 4 — Создать OAuth 2.0 Client ID
──────────────────────────────────────
1. Перейти: APIs & Services → Credentials
2. Нажать "+ Create Credentials" → OAuth client ID
3. Application type: Desktop app
4. Name: AI-Planner Desktop
5. Нажать Создать
6. Нажать "Download JSON" → сохранить файл как credentials.json в корень проекта
   (рядом с этим файлом setup_oauth.py)

Шаг 5 — Запустить этот скрипт
───────────────────────────────
   python setup_oauth.py

Откроется браузер → войдите в Google-аккаунт → разрешите доступ.
После успешной авторизации создастся .google_token.json — токен сохранится автоматически.
"""

import sys
import webbrowser
from pathlib import Path

# Проверяем зависимости до импорта
try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from dotenv import load_dotenv
    import os
except ImportError as e:
    print(f"\n[!] Не установлены зависимости: {e}")
    print("    Выполните: pip install -r requirements.txt\n")
    sys.exit(1)

load_dotenv()

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
]

CREDENTIALS_PATH = Path(os.getenv("GOOGLE_CREDENTIALS_PATH", "credentials.json"))
TOKEN_PATH = Path(os.getenv("GOOGLE_TOKEN_PATH", ".google_token.json"))
TIMEZONE = os.getenv("TIMEZONE", "Europe/Moscow")


def check_credentials_file() -> bool:
    if not CREDENTIALS_PATH.exists():
        print(f"""
╔══════════════════════════════════════════════════════════════════╗
║  Файл credentials.json не найден!                               ║
║                                                                  ║
║  Выполните Шаги 1-4 из инструкции выше, затем:                 ║
║  • Скачайте credentials.json из Google Cloud Console            ║
║  • Положите его в: {str(CREDENTIALS_PATH):<42} ║
╚══════════════════════════════════════════════════════════════════╝
""")
        print("Открыть Google Cloud Console в браузере? (да/нет): ", end="")
        if input().strip().lower() in ("да", "yes", "y"):
            webbrowser.open("https://console.cloud.google.com/apis/credentials")
        return False
    return True


def authorize() -> Credentials:
    """Запустить OAuth flow и получить/обновить токен."""
    creds: Credentials | None = None

    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        if creds and creds.valid:
            print(f"\n[✓] Токен уже существует и действителен: {TOKEN_PATH}")
            return creds
        if creds and creds.expired and creds.refresh_token:
            print("\n[→] Токен истёк — обновляю автоматически...")
            creds.refresh(Request())
            TOKEN_PATH.write_text(creds.to_json())
            print(f"[✓] Токен обновлён: {TOKEN_PATH}")
            return creds

    print("\n[→] Запускаю OAuth авторизацию...")
    print("    Сейчас откроется браузер. Войдите в Google-аккаунт и разрешите доступ.")
    print("    Если браузер не открылся — скопируйте ссылку из терминала вручную.\n")

    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", open_browser=True)

    TOKEN_PATH.write_text(creds.to_json())
    print(f"\n[✓] Токен сохранён: {TOKEN_PATH}")
    return creds


def verify_access(creds: Credentials) -> None:
    """Проверить доступ: получить список ближайших событий из Calendar."""
    print("\n[→] Проверяю доступ к Google Calendar...")

    service = build("calendar", "v3", credentials=creds)

    # Получить список доступных календарей
    calendars_result = service.calendarList().list().execute()
    calendars = calendars_result.get("items", [])

    print(f"\n[✓] Доступ подтверждён! Найдено календарей: {len(calendars)}")
    print("\nДоступные календари:")
    for cal in calendars:
        primary_mark = " ← основной (primary)" if cal.get("primary") else ""
        print(f"  • {cal['summary']}{primary_mark}")
        print(f"    ID: {cal['id']}")

    # Получить ближайшие 3 события
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    events_result = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=now_iso,
            maxResults=3,
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    events = events_result.get("items", [])

    if events:
        print(f"\nБлижайшие события ({len(events)}):")
        for ev in events:
            start = ev["start"].get("dateTime", ev["start"].get("date", "—"))
            print(f"  • {ev.get('summary', '(без названия)')} — {start}")
    else:
        print("\n  (нет предстоящих событий)")


def create_env_if_missing() -> None:
    """Создать .env из .env.example если .env ещё не существует."""
    env_path = Path(".env")
    example_path = Path(".env.example")

    if env_path.exists():
        return

    if example_path.exists():
        env_path.write_text(example_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"\n[✓] Создан .env из .env.example")
        print(f"    Откройте .env и заполните ANTHROPIC_API_KEY и другие настройки.\n")
    else:
        print("\n[!] Файл .env.example не найден — создайте .env вручную.\n")


def main() -> None:
    print("=" * 60)
    print("  НейроРитм — Настройка Google OAuth2")
    print("=" * 60)

    create_env_if_missing()

    if not check_credentials_file():
        sys.exit(1)

    try:
        creds = authorize()
        verify_access(creds)
    except Exception as e:
        print(f"\n[✗] Ошибка авторизации: {e}")
        print("\nВозможные причины:")
        print("  • credentials.json повреждён или от не того проекта")
        print("  • Google Calendar API не включён в Cloud Console")
        print("  • Нет интернета")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("  Настройка завершена! Теперь можно запускать планировщик:")
    print("  python -m planner.main")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
