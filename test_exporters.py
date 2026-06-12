"""Быстрый тест конвертеров экспорта (без реальных API-вызовов)."""
from datetime import datetime, timedelta
from planner.exporters import (
    _markdown_to_notion_blocks,
    _markdown_to_docs_requests,
    review_to_markdown,
    _plan_to_markdown,
)

SAMPLE_REVIEW = """## Итоги недели
- **Deep Work:** 12ч 30м
- **Встречи:** 3ч 0м
- **Загрузка:** 72%

### Паттерны
Высокая продуктивность утром.

> Рекомендация: добавить буферы между блоками.

### Задачи
1. Написать архитектурный документ — выполнено
2. Код-ревью — выполнено
3. Встреча с клиентом — перенесена
"""

now = datetime.now()
week_start = now - timedelta(days=now.weekday())

blocks = _markdown_to_notion_blocks(SAMPLE_REVIEW)
print(f"Notion blocks: {len(blocks)}")
types = {}
for b in blocks:
    types[b["type"]] = types.get(b["type"], 0) + 1
for t, c in types.items():
    print(f"  {t}: {c}")

assert any(b["type"] == "heading_2" for b in blocks)
assert any(b["type"] == "bulleted_list_item" for b in blocks)
assert any(b["type"] == "heading_3" for b in blocks)
assert any(b["type"] == "quote" for b in blocks)
assert any(b["type"] == "numbered_list_item" for b in blocks)
print("[OK] Notion blocks")

reqs = _markdown_to_docs_requests(SAMPLE_REVIEW)
print(f"\nGoogle Docs requests: {len(reqs)}")
assert reqs[0]["insertText"]["text"].strip()
style_reqs = [r for r in reqs if "updateParagraphStyle" in r]
print(f"  Style updates: {len(style_reqs)}")
print("[OK] Google Docs requests")

md = review_to_markdown("Test Review", SAMPLE_REVIEW, week_start)
print(f"\nMarkdown: {len(md)} chars")
assert "# Test Review" in md
assert "> Дата:" in md
print("[OK] review_to_markdown")

dummy_plan = [
    {
        "title": "Написать документ",
        "task_type": "deep_work",
        "quadrant": "not_urgent_important",
        "start": week_start.replace(hour=9, minute=0),
        "end":   week_start.replace(hour=12, minute=0),
        "score": 0.95,
        "needs_buffer": True,
    },
    {
        "title": "Нерасписанная задача",
        "task_type": "shallow",
        "quadrant": "not_urgent_not_important",
        "unplaced": True,
    },
]
plan_md = _plan_to_markdown(dummy_plan, week_start, "Загрузка 72%")
print(f"\nPlan markdown: {len(plan_md)} chars")
assert "Написать документ" in plan_md
assert "Нерасписанная задача" in plan_md
assert "+15м буфер" in plan_md
print("[OK] _plan_to_markdown")

print("\n=== Все тесты пройдены ===")
