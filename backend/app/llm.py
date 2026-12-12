from __future__ import annotations

import json
import re
import tempfile
import urllib.error
import urllib.request

from .config import (
    CURSOR_API_KEY,
    CURSOR_MODEL,
    DEEPSEEK_API_KEY,
    DEEPSEEK_BASE_URL,
    DEEPSEEK_MODEL,
    LLM_PROVIDER,
)

ROLES = {"主食", "蛋白质", "蔬菜", "套餐", "饮品", "其他"}
KINDS = {"", "蛋", "豆制品", "鸡", "鱼", "其他荤"}


class LlmError(Exception):
    pass


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            raise LlmError("没有找到 JSON")
        return json.loads(match.group(0))


def _deepseek(system: str, user: str, timeout: int) -> str:
    if not DEEPSEEK_API_KEY:
        raise LlmError("没有 DeepSeek 密钥")
    payload = {
        "model": DEEPSEEK_MODEL or "deepseek-chat",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        f"{DEEPSEEK_BASE_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise LlmError(f"DeepSeek HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise LlmError(str(exc)) from exc
    return body["choices"][0]["message"]["content"]


def _cursor(system: str, user: str, timeout: int) -> str:
    if not CURSOR_API_KEY:
        raise LlmError("没有 Cursor 密钥")
    try:
        from cursor_sdk import Agent
    except ImportError as exc:
        raise LlmError("未安装 cursor SDK，不能调用 Cursor API") from exc
    prompt = f"{system}\n\n{user}\n\n只返回一个 JSON 对象，不要改任何文件。"
    with tempfile.TemporaryDirectory(prefix="canteen-plan-") as directory:
        try:
            result = Agent.prompt(
                prompt,
                api_key=CURSOR_API_KEY,
                model=CURSOR_MODEL or "composer-2.5",
                local={"cwd": directory},
            )
        except TypeError:
            result = Agent.prompt(prompt, api_key=CURSOR_API_KEY, model={"id": CURSOR_MODEL or "composer-2.5"})
    text = getattr(result, "result", None) or getattr(result, "text", None) or str(result)
    if not text:
        raise LlmError("Cursor 没有返回文本")
    return text


def complete_json(system: str, user: str, timeout: int = 45) -> dict:
    provider = LLM_PROVIDER
    if provider == "cursor":
        raw = _cursor(system, user, timeout)
    elif provider == "deepseek":
        raw = _deepseek(system, user, timeout)
    else:
        raise LlmError(f"未知 LLM_PROVIDER: {provider}")
    return _extract_json(raw)


def explain_plate(facts: dict) -> str | None:
    from .prompts import REASON_TASK
    allowed = [item["name"] for item in facts.get("items", [])]
    system = REASON_TASK
    user = json.dumps({key: value for key, value in facts.items() if key != "forbidden_names"}, ensure_ascii=False)
    try:
        # Reuse the configured compatible text provider for explanations too.
        from .vision import model_key, model_json
        if model_key():
            data = model_json(system + "\n食物事实：" + user, model_key(), timeout=20)
        else:
            data = complete_json(system, user, timeout=45)
    except Exception:
        return None
    reason = data.get("reason", "") if isinstance(data, dict) else ""
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 240:
        return None
    reason = reason.strip()
    if any(phrase in reason for phrase in ("未提供", "无法精确", "无法准确", "缺少具体", "缺乏具体")):
        return None
    for name in facts.get("forbidden_names") or []:
        if name and name not in allowed and name in reason:
            return None
    return reason


def template_reason(items: list[dict], goal: str) -> str:
    names = "、".join(item["name"] for item in items)
    roles = {item.get("role") for item in items}
    if {"主食", "蛋白质", "蔬菜"} <= roles:
        return f"这一餐搭配{names}，兼顾主食能量、蛋白质来源和蔬菜。"
    return f"这一餐搭配{names}，结合当前餐次、预算和饮食偏好选择。"
