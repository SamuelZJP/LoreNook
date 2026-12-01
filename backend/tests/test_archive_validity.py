"""BE-001: summary headers, blank answers, and full JSON state comparison at generation boundaries."""

import json

import httpx
import pytest

from backend.workflows.world_update import run_world_update

from backend.repository.models import Character, Round
from backend.repository.archive import ArchiveRepository
from backend.repository.queries import Repository
from backend.llm.client import ModelClient
from backend.modules.episode_summary.generate import generate_episode_summary
from backend.modules.round_summary.generate import generate_summary
from backend.schemas.episode_summary import EpisodeBridgeRound
from backend.shared.errors import EpisodeSummaryError
from backend.shared.summary_header import episode_header, round_header, with_header
from backend.tests.test_catalog_api import run_api
from backend.tests.test_round_summary import summary_round, text_response as round_response
from backend.tests.test_episode_summary import pending_episode, text_response as episode_response
from backend.tests.test_state import state_round, patch_response
from backend.tests.test_archive_workflow import archive_chat, payload, seed_history, step_of, successful_handler, response
from backend.schemas.archive import ArchiveConfirm
from backend.shared.errors import ArchiveExecutionError
from backend.workflows.archive import confirm_archive, retry_archive
from backend.workflows.episode_summary import _context as episode_context
from backend.workflows.round_summary import _context as round_context


def test_headers_come_from_world_state():
    day = {"日期": "2026-10-20", "时间": "09:30", "地点": "教室"}
    state = lambda **changes: {"世界": day | changes}
    assert round_header(state()) == "2026-10-20—09:30—教室"
    assert round_header(state(地点="")) == "2026-10-20—09:30"
    assert round_header({}) == ""
    rounds = [state(), state(地点="操场"), state(地点=""), state(日期="2026-10-21")]
    assert episode_header(rounds) == "2026-10-20—2026-10-21—教室、操场"
    assert episode_header([state(地点="")]) == "2026-10-20"
    assert with_header("2026-10-20", " \n正文\n ") == "2026-10-20\n正文"
    assert with_header("", " 正文 ") == "正文"


@pytest.mark.parametrize("kind", ["round", "episode"])
def test_blank_summary_preserves_progress_then_retries(database, request, kind):
    ids = request.getfixturevalue("summary_round" if kind == "round" else "pending_episode")
    calls = []
    def handler(request):
        calls.append(request)
        summary = " \r\n " if len(calls) == 1 else " 短短一句。\n"
        body = round_response(summary) if kind == "round" else episode_response(
            "```json\n" + json.dumps({"title": "事件", "summary": summary}) + "\n```")
        return httpx.Response(200, json=body)
    async def scenario(client):
        root = f"/api/chats/{ids['chat_id']}/rounds/{ids['round_id']}"
        before = (await client.get(root)).json()
        path = root + ("/round-summary" if kind == "round" else "/episode-summary")
        failed = await client.post(path)
        assert failed.status_code == 422, failed.text
        progress = (await client.get(root)).json()
        before["round"]["archive_error"] = progress["round"]["archive_error"]
        assert progress == before
        retry = await client.post(path)
        assert retry.status_code == 200, retry.text
        result = retry.json()
        summary = result["summary"] if kind == "round" else result["episode"]["summary"]
        header, body = summary.split("\n")
        assert header[:4].isdigit() and body == "短短一句。"
        assert result["archive_step"] == ("episode_decision" if kind == "round" else "complete")
    run_api(database, scenario, llm_transport=httpx.MockTransport(handler))
    assert len(calls) == 2


def test_round_summary_header_from_its_state(database, summary_round):
    with database.read() as session:
        context = round_context(Repository(session), summary_round["chat_id"], summary_round["round_id"], 3)
    world = {"日期": "2026-10-19", "星期": "星期一", "时间": "08:00", "地点": "教室"}
    context = context.model_copy(update={"user_input": "一" * 500, "state": {"世界": world}})
    client = ModelClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=round_response("短。"))))
    try:
        assert generate_summary(context, client) == "2026-10-19—08:00—教室\n短。"
    finally:
        client.close()


def test_episode_header_spans_its_rounds(database, pending_episode):
    with database.read() as session:
        context = episode_context(ArchiveRepository(session), pending_episode["chat_id"], pending_episode["round_id"])
    world = {"日期": "2026-10-19", "星期": "星期一", "时间": "08:00", "地点": "教室"}
    first = context.rounds[0].model_copy(update={"state": {"世界": world}})
    last = context.rounds[0].model_copy(update={"state": {"世界": world | {"日期": "2026-10-20", "地点": "操场"}}})
    context = context.model_copy(update={"rounds": [first, last], "first_message": "首", "bridge": EpisodeBridgeRound(
        id="bridge", round_no=0, summary="旧摘要", user_input="旧输入", ai_output="<content>旧正文</content>")})
    body = episode_response(json.dumps({"title": "标题", "summary": "短。"}))
    client = ModelClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    try:
        assert generate_episode_summary(context, client).summary == "2026-10-19—2026-10-20—教室、操场\n短。"
    finally:
        client.close()


@pytest.mark.parametrize("old,new", [(1, True), (1, 1.0), ([1, 2], [2, 1]), ({"a": 1}, {"a": True})])
def test_state_json_types_and_array_order_are_real_changes(database, state_round, old, new):
    chat_id, character_id, rid = state_round
    with database.transaction() as session:
        repo = Repository(session)
        repo.get(Character, character_id).state_schema = ""
        state = repo.latest_state(character_id)
        state.content = state.content | {"测试": old}
    client = ModelClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=patch_response([
        {"op": "replace", "path": "/测试", "value": new}]))))
    try:
        run_world_update(database, client, chat_id, rid)
    finally:
        client.close()
    with database.read() as session:
        assert json.dumps(Repository(session).state_for_round(chat_id, rid).content["测试"]) == json.dumps(new)


@pytest.mark.parametrize("step,error_type", [("world_update", "StateUpdateError"),
    ("round_summary", "RoundSummaryError"), ("episode_summary", "EpisodeSummaryError")])
def test_invalid_content_records_workflow_failure_and_retry_attempt(database, archive_chat, tmp_path, step, error_type):
    previous = seed_history(database, archive_chat) if step == "episode_summary" else []
    calls, failed = [], False
    good = successful_handler(calls, new_day=bool(previous))
    def handler(request):
        nonlocal failed
        if step_of(request) == step and not failed:
            failed = True
            calls.append(step)
            if step == "world_update":
                return response("没有 JSONPatch 标签的回答")
            return response(json.dumps({"title": "事件", "summary": " "}) if step == "episode_summary" else " ")
        return good(request)
    client = ModelClient(transport=httpx.MockTransport(handler), recording_directory=tmp_path)
    try:
        with pytest.raises(ArchiveExecutionError) as caught:
            confirm_archive(database, client, archive_chat, ArchiveConfirm(**payload(previous[-1] if previous else None)))
        assert caught.value.progress.round.archive_step == step
        result = retry_archive(database, client, archive_chat, caught.value.progress.round.id, step)
        assert result.round.archive_step == "complete"
    finally:
        client.close()
    logs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(tmp_path.glob("*/metadata.json"))]
    attempts = [record for record in logs if record["purpose"] == step]
    assert [record["attempt"] for record in attempts] == [1, 2]
    assert attempts[0]["result"] == "success"  # HTTP succeeded; content validation failed.
    assert attempts[0]["workflow_result"] == "error" and attempts[0]["workflow_error_type"] == error_type
    assert attempts[1]["workflow_result"] == "success"
