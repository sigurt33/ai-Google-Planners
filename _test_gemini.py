from planner.llm import chat, chat_with_tools, active_provider, active_model

print(f"Провайдер: {active_provider()} / {active_model()}")

# Тест 1: простой чат
print("\n--- Тест 1: chat ---")
resp = chat(system="Отвечай кратко.", user="Скажи 'Привет, НейроРитм!' и ничего больше.")
print(f"Ответ: {resp}")

# Тест 2: tool calling с 4 задачами
print("\n--- Тест 2: tool calling (4 задачи) ---")
tool = {
    "name": "submit_tasks",
    "description": "Передать задачи планировщику.",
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
                        "quadrant":         {"type": "string", "enum": ["urgent_important","not_urgent_important","urgent_not_important","not_urgent_not_important"]},
                        "task_type":        {"type": "string", "enum": ["deep_work","shallow","meeting","admin","personal"]},
                    },
                    "required": ["title","duration_minutes","quadrant","task_type"],
                }
            }
        },
        "required": ["tasks"],
    }
}

calls = chat_with_tools(
    system="Ты планировщик задач. Разбери задачи и вызови submit_tasks. Включи ВСЕ задачи.",
    user="1. Написать отчёт — срочно, 2 часа\n2. Встреча с командой — 30 мин\n3. Почитать документацию — 1 час\n4. Ответить на письма — 20 мин",
    tools=[tool],
)

if calls:
    tasks = calls[0]["input"].get("tasks", [])
    print(f"Получено задач: {len(tasks)}")
    for t in tasks:
        print(f"  • [{t['quadrant'][:2]}] {t['title']} — {t['duration_minutes']}м")
else:
    print("ОШИБКА: tool calls пустые")
