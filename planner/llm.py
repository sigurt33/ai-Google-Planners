"""
Единый LLM-клиент для НейроРитм.

Провайдеры (LLM_PROVIDER в .env):
    gemini      — Google Gemini, бесплатно 1500 req/day, aistudio.google.com
    grok        — xAI Grok, console.x.ai
    openrouter  — бесплатно, работает из РФ, openrouter.ai
    groq        — бесплатно, НЕ работает из РФ
    anthropic   — платно

Авто-fallback: gemini → grok → openrouter → anthropic при ошибке.

Ключи:
    GEMINI_API_KEY=AIza...       # aistudio.google.com → API Keys
    GROK_API_KEY=xai-...         # console.x.ai → API Keys
    OPENROUTER_API_KEY=sk-or-... # openrouter.ai → Keys
    GROQ_API_KEY=gsk_...
    ANTHROPIC_API_KEY=sk-ant-...
"""
from __future__ import annotations
import json
import os
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env", override=True)

from planner.logger import get_logger

log = get_logger("llm")

PROVIDER       = os.getenv("LLM_PROVIDER", "gemini").lower()
GEMINI_KEY     = os.getenv("GEMINI_API_KEY", "")
GROK_KEY       = os.getenv("GROK_API_KEY", "")
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "")
GROQ_KEY       = os.getenv("GROQ_API_KEY", "")
TOGETHER_KEY   = os.getenv("TOGETHER_API_KEY", "")
ANTHROPIC_KEY  = os.getenv("ANTHROPIC_API_KEY", "")

# Модели по умолчанию
GEMINI_MODEL     = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
TOGETHER_MODEL   = os.getenv("TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo")
GROK_MODEL       = os.getenv("GROK_MODEL", "grok-3-mini")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3-super-120b-a12b:free")
GROQ_MODEL       = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
ANTHROPIC_MODEL  = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# Цепочка fallback-провайдеров (пропускаем те, у которых нет ключа)
def _fallback_chain() -> list[str]:
    chain = []
    if TOGETHER_KEY:
        chain.append("together")
    if GEMINI_KEY:
        chain.append("gemini")
    if GROK_KEY:
        chain.append("grok")
    if OPENROUTER_KEY:
        chain.append("openrouter")
    if GROQ_KEY:
        chain.append("groq")
    if ANTHROPIC_KEY:
        chain.append("anthropic")
    # Гарантируем что основной провайдер первый
    if PROVIDER in chain and chain[0] != PROVIDER:
        chain.remove(PROVIDER)
        chain.insert(0, PROVIDER)
    return chain or [PROVIDER]


def chat(system: str, user: str, max_tokens: int = 2048) -> str:
    """Текстовый вызов LLM с автоматическим fallback."""
    last_err: Exception | None = None
    for provider in _fallback_chain():
        try:
            result = _chat_single(provider, system, user, max_tokens)
            if provider != PROVIDER:
                log.warning("Использован fallback провайдер: %s", provider)
            return result
        except Exception as e:
            log.warning("Провайдер %s недоступен: %s — пробую следующий", provider, e)
            last_err = e
    raise RuntimeError(f"Все LLM-провайдеры недоступны. Последняя ошибка: {last_err}")


def chat_with_tools(
    system: str,
    user: str,
    tools: list[dict],
    max_tokens: int = 3000,
) -> list[dict]:
    """
    Вызов LLM с инструментами, с автоматическим fallback.
    Возвращает: [{"name": "tool_name", "input": {...}}, ...]
    """
    last_err: Exception | None = None
    for provider in _fallback_chain():
        try:
            result = _tools_single(provider, system, user, tools, max_tokens)
            if provider != PROVIDER:
                log.warning("Tools: использован fallback провайдер: %s", provider)
            return result
        except Exception as e:
            log.warning("Tools: провайдер %s недоступен: %s — пробую следующий", provider, e)
            last_err = e
    raise RuntimeError(f"Все LLM-провайдеры недоступны. Последняя ошибка: {last_err}")


def active_provider() -> str:
    """Вернуть фактически используемый провайдер (первый доступный в цепочке)."""
    return _fallback_chain()[0]


def active_model() -> str:
    p = active_provider()
    if p == "together":
        return TOGETHER_MODEL
    if p == "gemini":
        return GEMINI_MODEL
    if p == "anthropic":
        return ANTHROPIC_MODEL
    if p == "groq":
        return GROQ_MODEL
    if p == "grok":
        return GROK_MODEL
    return OPENROUTER_MODEL


# ── Роутинг по провайдеру ────────────────────────────────────────────────

def _chat_single(provider: str, system: str, user: str, max_tokens: int) -> str:
    if provider == "together":
        return _together_chat(system, user, max_tokens)
    if provider == "gemini":
        return _gemini_chat(system, user, max_tokens)
    if provider == "anthropic":
        return _anthropic_chat(system, user, max_tokens)
    if provider == "groq":
        return _groq_chat(system, user, max_tokens)
    if provider == "grok":
        return _grok_chat(system, user, max_tokens)
    return _openrouter_chat(system, user, max_tokens)


def _tools_single(provider: str, system: str, user: str, tools: list[dict], max_tokens: int) -> list[dict]:
    if provider == "together":
        return _together_tools(system, user, tools, max_tokens)
    if provider == "gemini":
        return _gemini_tools(system, user, tools, max_tokens)
    if provider == "anthropic":
        return _anthropic_tools(system, user, tools, max_tokens)
    if provider == "groq":
        return _groq_tools(system, user, tools, max_tokens)
    if provider == "grok":
        return _grok_tools(system, user, tools, max_tokens)
    return _openrouter_tools(system, user, tools, max_tokens)


# ── Together.ai (OpenAI-compatible) ──────────────────────────────────────

def _together_client():
    if not TOGETHER_KEY:
        raise ValueError("TOGETHER_API_KEY не задан в .env\n"
                         "Получите $1 бесплатных кредитов на api.together.ai")
    from openai import OpenAI
    return OpenAI(api_key=TOGETHER_KEY, base_url="https://api.together.xyz/v1")


def _together_chat(system: str, user: str, max_tokens: int) -> str:
    client = _together_client()
    resp = client.chat.completions.create(
        model=TOGETHER_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    return resp.choices[0].message.content or ""


def _together_tools(system: str, user: str, tools: list[dict], max_tokens: int) -> list[dict]:
    """Together.ai поддерживает нативный tool calling (OpenAI format)."""
    client = _together_client()
    oai_tools = [
        {
            "type": "function",
            "function": {
                "name":        t["name"],
                "description": t.get("description", ""),
                "parameters":  t.get("input_schema", t.get("parameters", {})),
            },
        }
        for t in tools
    ]
    resp = client.chat.completions.create(
        model=TOGETHER_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        tools=oai_tools,
        tool_choice="required",
    )
    result: list[dict] = []
    msg = resp.choices[0].message
    if msg.tool_calls:
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result.append({"name": tc.function.name, "input": args})
    if not result and msg.content:
        result = _parse_json_tool_calls(msg.content, [t["name"] for t in tools])
    return result


# ── Google Gemini (OpenAI-compatible endpoint) ────────────────────────────

def _gemini_client():
    if not GEMINI_KEY:
        raise ValueError(
            "GEMINI_API_KEY не задан в .env\n"
            "Получите бесплатный ключ на aistudio.google.com → API Keys"
        )
    from openai import OpenAI
    return OpenAI(
        api_key=GEMINI_KEY,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )


def _gemini_chat(system: str, user: str, max_tokens: int) -> str:
    client = _gemini_client()
    resp = client.chat.completions.create(
        model=GEMINI_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    return resp.choices[0].message.content or ""


def _gemini_tools(system: str, user: str, tools: list[dict], max_tokens: int) -> list[dict]:
    """Gemini поддерживает нативный tool calling через OpenAI-совместимый endpoint."""
    client = _gemini_client()
    oai_tools = [
        {
            "type": "function",
            "function": {
                "name":        t["name"],
                "description": t.get("description", ""),
                "parameters":  t.get("input_schema", t.get("parameters", {})),
            },
        }
        for t in tools
    ]
    resp = client.chat.completions.create(
        model=GEMINI_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        tools=oai_tools,
        tool_choice="required",
    )
    result: list[dict] = []
    msg = resp.choices[0].message
    if msg.tool_calls:
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result.append({"name": tc.function.name, "input": args})
    # Fallback: если tool_calls пустой — парсим из текста
    if not result and msg.content:
        tool_names = [t["name"] for t in tools]
        result = _parse_json_tool_calls(msg.content, tool_names)
    return result


# ── Grok / xAI (OpenAI-compatible) ───────────────────────────────────────

def _grok_client():
    if not GROK_KEY:
        raise ValueError(
            "GROK_API_KEY не задан в .env\n"
            "Получите ключ на console.x.ai → API Keys"
        )
    from openai import OpenAI
    return OpenAI(api_key=GROK_KEY, base_url="https://api.x.ai/v1")


def _grok_chat(system: str, user: str, max_tokens: int) -> str:
    client = _grok_client()
    resp = client.chat.completions.create(
        model=GROK_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    return resp.choices[0].message.content or ""


def _grok_tools(system: str, user: str, tools: list[dict], max_tokens: int) -> list[dict]:
    """Grok поддерживает нативный tool calling (OpenAI format)."""
    client = _grok_client()
    oai_tools = [
        {
            "type": "function",
            "function": {
                "name":        t["name"],
                "description": t.get("description", ""),
                "parameters":  t.get("input_schema", t.get("parameters", {})),
            },
        }
        for t in tools
    ]
    resp = client.chat.completions.create(
        model=GROK_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        tools=oai_tools,
        tool_choice="auto",
    )
    result: list[dict] = []
    msg = resp.choices[0].message
    if msg.tool_calls:
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result.append({"name": tc.function.name, "input": args})
    return result


# ── OpenRouter (OpenAI-compatible, работает из РФ) ───────────────────────

def _openrouter_client():
    if not OPENROUTER_KEY:
        raise ValueError(
            "OPENROUTER_API_KEY не задан в .env\n"
            "Получите бесплатный ключ на openrouter.ai → Keys"
        )
    from openai import OpenAI
    return OpenAI(
        api_key=OPENROUTER_KEY,
        base_url="https://openrouter.ai/api/v1",
        default_headers={"HTTP-Referer": "https://neurorhythm.app"},
        timeout=45.0,
    )


_OPENROUTER_FALLBACK_MODELS = [
    "nvidia/nemotron-3-super-120b-a12b:free",
    "google/gemma-4-31b-it:free",
    "arcee-ai/trinity-large-thinking:free",
    "liquid/lfm-2.5-1.2b-instruct:free",
]


def _openrouter_chat(system: str, user: str, max_tokens: int) -> str:
    client = _openrouter_client()
    models = [OPENROUTER_MODEL] + [m for m in _OPENROUTER_FALLBACK_MODELS if m != OPENROUTER_MODEL]
    last_err: Exception | None = None
    for model in models:
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user",   "content": user},
                ],
            )
            if model != OPENROUTER_MODEL:
                log.warning("OpenRouter: использована резервная модель %s", model)
            return resp.choices[0].message.content or ""
        except Exception as e:
            log.warning("OpenRouter модель %s недоступна: %s", model, str(e)[:80])
            last_err = e
    raise RuntimeError(f"Все OpenRouter модели недоступны: {last_err}")


def _openrouter_tools(
    system: str, user: str, tools: list[dict], max_tokens: int
) -> list[dict]:
    """
    JSON-fallback для OpenRouter: просим модель вернуть JSON в тексте.
    Работает с любой моделью без нативного tool calling.
    """
    # Описываем схемы инструментов в system prompt
    tools_desc = "\n\n".join(
        f"Tool: {t['name']}\nDescription: {t.get('description','')}\n"
        f"Schema: {json.dumps(t.get('input_schema', {}), ensure_ascii=False)}"
        for t in tools
    )
    tool_names = [t["name"] for t in tools]

    augmented_system = (
        f"{system}\n\n"
        "## Инструкция по формату ответа\n"
        "Ты ДОЛЖЕН вызвать один из инструментов ниже. "
        "Верни ТОЛЬКО JSON-блок следующего формата — никакого другого текста:\n"
        "```json\n"
        '{"tool": "<имя инструмента>", "input": {<аргументы>}}\n'
        "```\n\n"
        f"## Доступные инструменты\n{tools_desc}"
    )

    client = _openrouter_client()
    models = [OPENROUTER_MODEL] + [m for m in _OPENROUTER_FALLBACK_MODELS if m != OPENROUTER_MODEL]
    last_err: Exception | None = None
    for model in models:
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": augmented_system},
                    {"role": "user",   "content": user},
                ],
            )
            if model != OPENROUTER_MODEL:
                log.warning("OpenRouter tools: использована резервная модель %s", model)
            raw = resp.choices[0].message.content or ""
            log.info("OpenRouter [%s] ответ (%d симв): %s", model, len(raw), raw[:500])
            result = _parse_json_tool_calls(raw, tool_names)
            if not result:
                log.warning("Парсер вернул 0 вызовов — пробую следующую модель")
                continue
            return result
        except Exception as e:
            log.warning("OpenRouter модель %s недоступна: %s", model, str(e)[:80])
            last_err = e
    raise RuntimeError(f"Все OpenRouter модели недоступны: {last_err}")


# ── Groq (OpenAI-compatible) ──────────────────────────────────────────────

def _groq_client():
    if not GROQ_KEY:
        raise ValueError(
            "GROQ_API_KEY не задан в .env\n"
            "Получите бесплатный ключ на console.groq.com"
        )
    from openai import OpenAI
    return OpenAI(api_key=GROQ_KEY, base_url="https://api.groq.com/openai/v1")


def _groq_chat(system: str, user: str, max_tokens: int) -> str:
    client = _groq_client()
    resp = client.chat.completions.create(
        model=GROQ_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system",  "content": system},
            {"role": "user",    "content": user},
        ],
    )
    return resp.choices[0].message.content or ""


def _groq_tools(
    system: str, user: str, tools: list[dict], max_tokens: int
) -> list[dict]:
    """Groq tool calling (OpenAI format)."""
    client = _groq_client()

    # Конвертация Anthropic input_schema → OpenAI function parameters
    oai_tools = []
    for t in tools:
        oai_tools.append({
            "type": "function",
            "function": {
                "name":        t["name"],
                "description": t.get("description", ""),
                "parameters":  t.get("input_schema", t.get("parameters", {})),
            },
        })

    resp = client.chat.completions.create(
        model=GROQ_MODEL,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        tools=oai_tools,
        tool_choice="auto",
    )

    result: list[dict] = []
    msg = resp.choices[0].message
    if msg.tool_calls:
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result.append({"name": tc.function.name, "input": args})

    return result


# ── JSON tool call parser (для text-based fallback) ──────────────────────

def _parse_json_tool_calls(raw: str, tool_names: list[str]) -> list[dict]:
    """
    Парсит JSON из текстового ответа модели.
    Обрабатывает все форматы которые выдают разные модели.
    """
    import re

    if not raw.strip():
        return []

    # Собираем кандидатов на парсинг в порядке приоритета
    candidates: list[str] = []

    # 1. ```json ... ``` блоки
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL):
        candidates.append(m.group(1))

    # 2. Все { ... } блоки (жадный и нежадный)
    for m in re.finditer(r"(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})", raw, re.DOTALL):
        candidates.append(m.group(1))

    # 3. Весь текст целиком как JSON
    candidates.append(raw.strip())

    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            # Попробовать починить обрезанный JSON
            data = _try_fix_json(candidate)
            if data is None:
                continue

        # Формат 1: {"tool": "name", "input": {...}}
        if "tool" in data and "input" in data and data["tool"] in tool_names:
            return [{"name": data["tool"], "input": data["input"]}]

        # Формат 2: {"name": "tool_name", "input": {...}}
        if "name" in data and "input" in data and data["name"] in tool_names:
            return [{"name": data["name"], "input": data["input"]}]

        # Формат 3: {"submit_tasks": {...}} или {"tasks": [...]}
        for name in tool_names:
            if name in data:
                return [{"name": name, "input": data[name] if isinstance(data[name], dict) else data}]

        # Формат 4: корень содержит tasks — это аргументы первого инструмента
        if "tasks" in data and tool_names:
            return [{"name": tool_names[0], "input": data}]

        # Формат 5: весь объект — аргументы первого инструмента (один объект-задача)
        if tool_names and any(k in data for k in ["title", "duration_minutes", "quadrant"]):
            # Не возвращаем сразу — сначала попробуем собрать ВСЕ объекты-задачи ниже
            pass

    # Формат 6: JSON оборван — ищем все полные объекты задач в тексте
    if tool_names:
        import re as _re
        task_objects: list[dict] = []
        for m in _re.finditer(r"(\{[^{}]*\})", raw, _re.DOTALL):
            try:
                obj = json.loads(m.group(1))
                if isinstance(obj, dict) and "title" in obj and ("quadrant" in obj or "task_type" in obj):
                    task_objects.append(obj)
            except json.JSONDecodeError:
                pass
        if task_objects:
            log.info("Формат 6: собрано %d объектов-задач из обрезанного JSON", len(task_objects))
            return [{"name": tool_names[0], "input": {"tasks": task_objects}}]

    log.warning("Не удалось распарсить JSON. Ответ модели:\n%s", raw[:600])
    return []


def _try_fix_json(text: str) -> dict | None:
    """Попытка починить обрезанный JSON — добавить закрывающие скобки."""
    # Считаем незакрытые скобки
    opens = text.count("{") - text.count("}")
    arr_opens = text.count("[") - text.count("]")
    if opens < 0 or arr_opens < 0:
        return None
    fixed = text + "]" * arr_opens + "}" * opens
    try:
        return json.loads(fixed)
    except json.JSONDecodeError:
        return None


# ── Anthropic ─────────────────────────────────────────────────────────────

def _anthropic_client():
    if not ANTHROPIC_KEY:
        raise ValueError("ANTHROPIC_API_KEY не задан в .env")
    import anthropic
    return anthropic.Anthropic(api_key=ANTHROPIC_KEY)


def _anthropic_chat(system: str, user: str, max_tokens: int) -> str:
    client = _anthropic_client()
    msg = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return msg.content[0].text


def _anthropic_tools(
    system: str, user: str, tools: list[dict], max_tokens: int
) -> list[dict]:
    client = _anthropic_client()
    resp = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=max_tokens,
        system=system,
        tools=tools,
        messages=[{"role": "user", "content": user}],
    )
    result: list[dict] = []
    for block in resp.content:
        if block.type == "tool_use":
            result.append({"name": block.name, "input": block.input})
    return result
