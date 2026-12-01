"""Read the tagged sections of an engine model's answer. Any structural problem raises ValueError."""

import json
import re


def sections(text: str, tags: list[str]) -> dict[str, str]:
    """Each tag exactly once and closed; text outside the tags is ignored."""
    found = {}
    for tag in tags:
        if text.count(f"<{tag}>") != 1 or text.count(f"</{tag}>") != 1:
            raise ValueError(f"<{tag}> 必须恰好出现一次并正确闭合")
        match = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.DOTALL)
        if match is None:
            raise ValueError(f"<{tag}> 标签顺序错误")
        found[tag] = match[1]
    return found


def json_array(text: str, tag: str) -> list:
    def invalid_constant(value):
        raise ValueError(f"<{tag}> 包含非有限数值")

    try:
        value = json.loads(text, parse_constant=invalid_constant)
    except json.JSONDecodeError:
        raise ValueError(f"<{tag}> 必须是 JSON 数组") from None
    if not isinstance(value, list):
        raise ValueError(f"<{tag}> 必须是 JSON 数组")
    return value


def json_object(text: str, tag: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError(f"<{tag}> 必须是 JSON 对象") from None
    if not isinstance(value, dict):
        raise ValueError(f"<{tag}> 必须是 JSON 对象")
    return value


def rewrites(text: str) -> dict[str, str]:
    value = json_object(text, "Actions")
    if not all(isinstance(item, str) and item.strip() for item in value.values()):
        raise ValueError("<Actions> 的每个值必须是非空字符串")
    return {name: item.strip() for name, item in value.items()}


def text(value: str, tag: str) -> str:
    if not value.strip():
        raise ValueError(f"<{tag}> 不能为空")
    return value.strip()
