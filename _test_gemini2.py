import os
from dotenv import load_dotenv
from pathlib import Path
load_dotenv(Path(__file__).parent / ".env", override=True)

key = os.getenv("GEMINI_API_KEY")
print(f"Key: {key[:20]}...")

from openai import OpenAI
client = OpenAI(
    api_key=key,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)

# Список доступных моделей
print("\n--- Доступные модели ---")
try:
    models = client.models.list()
    for m in models.data:
        print(f"  {m.id}")
except Exception as e:
    print(f"Ошибка: {e}")

# Тест разных имён модели
for model_name in ["gemini-2.0-flash", "gemini-2.0-flash-lite", "gemini-1.5-flash", "gemini-1.5-flash-8b"]:
    try:
        resp = client.chat.completions.create(
            model=model_name,
            max_tokens=50,
            messages=[{"role": "user", "content": "Say 'OK'"}],
        )
        print(f"\n✓ {model_name}: {resp.choices[0].message.content}")
        break
    except Exception as e:
        print(f"✗ {model_name}: {str(e)[:100]}")
