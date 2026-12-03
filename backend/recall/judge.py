"""One recall pass: candidates in, chosen numbers out."""

import json
import re

from backend.llm.client import ModelClient
from backend.llm.generation import response_text, text_request
from backend.recall.errors import RecallError
from backend.recall.prompts import SYSTEM, render_prompt
from backend.recall.schemas import RecallContext


def parse_ids(text: str) -> list[str]:
    payload = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", payload, re.DOTALL | re.IGNORECASE)
    if fence:
        payload = fence[1]
    try:
        ids = json.loads(payload)["ids"]
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise RecallError("记忆召回响应必须是包含 ids 数组的 JSON 对象") from error
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        raise RecallError("记忆召回响应的 ids 必须是编号字符串数组")
    return ids


def judge(context: RecallContext, stage: str, candidates: dict[str, str], limit: int, client: ModelClient) -> list[int]:
    """`candidates` maps a label such as E2 or R15 to its text. No candidates or a zero limit means no model call.
    Returns the chosen numbers in the model's order. Made-up labels and repeats don't count; past `limit` is dropped."""
    if not candidates or limit == 0:
        return []
    lines = [f"[{label}] {text}" for label, text in candidates.items()]
    request = text_request(context.connection.api_type, SYSTEM, render_prompt(context, stage, lines, limit), json_output=True)

    def read(response: dict) -> list[str]:
        try:
            text = response_text(context.connection.api_type, response)
        except ValueError as error:
            raise RecallError("记忆召回响应必须是正常完成的单个候选，并提供非空文本") from error
        return parse_ids(text)

    chosen = [label for label in dict.fromkeys(client.ask(context.connection, request, read)) if label in candidates]
    return [int(label[1:]) for label in chosen[:limit]]
