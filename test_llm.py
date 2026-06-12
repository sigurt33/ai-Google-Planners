"""Тест LLM-клиента: text + tool calling."""
from dotenv import load_dotenv
load_dotenv()

from planner.llm import chat, chat_with_tools, active_provider, active_model

print(f"Провайдер: {active_provider()}")
print(f"Модель: {active_model()}")

# Тест 1: простой текст
print("\n[1] Текстовый вызов...")
result = chat("Отвечай кратко.", "Назови столицу России одним словом.", max_tokens=20)
print(f"Ответ: {result}")

# Тест 2: tool calling
print("\n[2] Tool calling...")
tool = {
    "name": "submit_tasks",
    "description": "Передать задачи планировщику",
    "input_schema": {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "duration_minutes": {"type": "integer"},
                        "quadrant": {"type": "string"},
                        "task_type": {"type": "string"},
                    },
                    "required": ["title", "duration_minutes", "quadrant", "task_type"],
                },
            }
        },
        "required": ["tasks"],
    },
}

calls = chat_with_tools(
    system="You are a planner. Parse tasks and call submit_tasks tool. Respond ONLY with JSON.",
    user="Write report — 2 hours, urgent important. Reply to email — 30 min, not urgent.",
    tools=[tool],
    max_tokens=2000,
)
print(f"Tool calls: {len(calls)}")
for c in calls:
    print(f"  name={c['name']}, tasks={len(c['input'].get('tasks', []))}")
    for t in c["input"].get("tasks", []):
        print(f"    - {t['title']} ({t['duration_minutes']}м)")

print("\n=== Тест пройден ===")
