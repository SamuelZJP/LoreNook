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


def actions(text: str) -> list[str]:
    value = json_array(text, "Actions")
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("<Actions> 的每一项必须是非空字符串")
    return [item.strip() for item in value]


def events(text: str) -> list[tuple[str, bool]]:
    value = json_array(text, "Events")
    if not all(isinstance(item, dict) and set(item) == {"内容", "重要"} and isinstance(item["内容"], str)
               and item["内容"].strip() and isinstance(item["重要"], bool) for item in value):
        raise ValueError("<Events> 的每一项必须是 {\"内容\": 非空字符串, \"重要\": 布尔值}")
    return [(item["内容"].strip(), item["重要"]) for item in value]
