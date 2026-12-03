"""Generate and validate a structured episode memory for its frozen range."""

import json
import re

from backend.llm.client import ModelClient
from backend.llm.generation import text_request, response_text
from backend.modules.episode_summary.prompts import render_prompt, render_role_prompt, render_role_system, render_system
from backend.schemas.episode_summary import GeneratedEpisode, EpisodeSummaryContext, RoleEpisodeContext
from backend.shared.errors import EpisodeSummaryError, StateUpdateError
from backend.shared.summary_header import dates_header, episode_header, with_header

def parse_episode(text: str) -> GeneratedEpisode:
    payload = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", payload, re.DOTALL | re.IGNORECASE)
    if fence:
        payload = fence[1]

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("重复字段")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("非有限数值")

    try:
        value = json.loads(payload, object_pairs_hook=pairs, parse_constant=invalid_constant)
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return GeneratedEpisode.model_validate(value)
    except (ValueError, TypeError, RecursionError) as error:
        raise EpisodeSummaryError("情节摘要必须是仅含非空 title（不超过20字）与 summary 的JSON对象") from error


def generate_episode_summary(context: EpisodeSummaryContext, client: ModelClient) -> GeneratedEpisode:
    """The model writes the title and body; the dates and places line comes from the rounds' world states."""
    if not context.rounds or any(not record.summary.strip() for record in context.rounds):
        raise EpisodeSummaryError("情节范围缺少有效回合摘要")
    try:
        prompt = render_prompt(context)
    except StateUpdateError as error:
        raise EpisodeSummaryError(str(error)) from error
    generated = _call(client, context.connection, render_system(context.user_name), prompt)
    header = episode_header([record.state for record in context.rounds])
    return generated.model_copy(update={"summary": with_header(header, generated.summary)})


def generate_role_episode(context: RoleEpisodeContext, client: ModelClient) -> GeneratedEpisode:
    """A role's own episode over the world episode's range; the dates line comes from the range's states."""
    if not context.units:
        raise EpisodeSummaryError(f"{context.role} 在情节范围内没有记忆")
    generated = _call(client, context.connection, render_role_system(context.role), render_role_prompt(context))
    return generated.model_copy(update={"summary": with_header(dates_header(context.states), generated.summary)})


def _call(client: ModelClient, connection, system: str, prompt: str) -> GeneratedEpisode:
    def read(response: dict) -> GeneratedEpisode:
        try:
            text = response_text(connection.api_type, response)
        except ValueError as error:
            raise EpisodeSummaryError("情节摘要响应必须是正常完成的单个候选，并提供非空文本") from error
        return parse_episode(text)

    return client.ask(connection, text_request(connection.api_type, system, prompt, json_output=True), read)
