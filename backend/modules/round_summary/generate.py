"""Summarize only the confirmed current round, using its updated state."""

from backend.llm.client import ModelClient
from backend.llm.generation import text_request, response_text
from backend.modules.round_summary.prompts import render_prompt, render_system
from backend.schemas.round_summary import RoundSummaryContext
from backend.shared.content import extract_content
from backend.shared.errors import RoundSummaryError, StateUpdateError
from backend.shared.summary_header import round_header, with_header


def generate_summary(context: RoundSummaryContext, client: ModelClient) -> str:
    """The model writes the body; the date and place line comes from the round's world state."""
    try:
        content = extract_content(context.ai_output)
    except StateUpdateError as error:
        raise RoundSummaryError(str(error)) from error
    request = text_request(context.connection.api_type, render_system(context.user_name),
                           render_prompt(context, content))

    def read(response: dict) -> str:
        try:
            return response_text(context.connection.api_type, response)
        except ValueError as error:
            raise RoundSummaryError("回合摘要响应必须是正常完成的单个候选，并提供非空文本") from error

    return with_header(round_header(context.state), client.ask(context.connection, request, read))
