from backend.tests.state_fixtures import WORLD
from copy import deepcopy
import json
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import update

from backend.modules.state.patch import apply_operations
from backend.modules.characters.service import initial_state
from backend.modules.state.schema import python_initial_state, validate_state
from backend.repository.archive import ArchiveRepository
from backend.repository.models import Character, Chat, ChatModelBinding, ModelConfig, Round, StateSnapshot, UserIdentity
from backend.repository.queries import Repository
from backend.shared.content import extract_content
from backend.shared.errors import (
    ConflictError, ModelCallError, NotFoundError, StateInitializationError, StateSchemaError, StateUpdateError,
)
from backend.tests.test_catalog_api import run_api
from backend.workflows.edit_state import replace_latest_state
from backend.workflows.world_update import run_world_update
from backend.llm.client import ModelClient

SCHEMA = '''
from __future__ import annotations
from pydantic import BaseModel, Field, ConfigDict, field_validator

class World(BaseModel):
    日期: str = "2026-10-19"
    时间: str = "08:00"
    星期: str = "星期一"
    地点: str = ""

class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)
    世界: World = Field(default_factory=World)
    年龄: int = 16
    好感度: int = 0
    列表: list[str] = Field(default_factory=list)

    @field_validator("好感度")
    @classmethod
    def clamp(cls, value):
        return max(0, min(100, value))
'''


# The main timeline always moves time on; a test's own operations follow and may set the time again.
MOVED_ON = {"op": "replace", "path": "/世界/时间", "value": "08:30"}


def patch_response(operations):
    return {"candidates": [{"finishReason": "STOP", "content": {"parts": [
        {"text": "<UpdateVariable>\n<Analysis>时间及变量结算结论。</Analysis>\n<JSONPatch>" +
         json.dumps([MOVED_ON, *operations], ensure_ascii=False) + "</JSONPatch>\n</UpdateVariable>"}
    ]}}]}


def test_schema_defaults_nested_fields_corrections_and_module_cleanup():
    before = set(sys.modules)
    initial = python_initial_state(SCHEMA)
    assert initial == {"世界": {"日期": "2026-10-19", "时间": "08:00", "星期": "星期一", "地点": ""}, "年龄": 16, "好感度": 0, "列表": []}
    initial["列表"].append("一个")
    assert python_initial_state(SCHEMA)["列表"] == []
    result = validate_state(SCHEMA, {"世界": {"日期": "2026-10-20"}, "好感度": 999})
    assert result["好感度"] == 100 and result["世界"]["时间"] == "08:00"
    assert not any(name.startswith("lorenook_state_") for name in set(sys.modules) - before)
    assert validate_state("", {"世界": WORLD, "嵌套": [True, None, 4]}) == {"世界": WORLD, "嵌套": [True, None, 4]}


@pytest.mark.parametrize("source", ["not valid python ?", "Schema = 1", "class Schema: pass", "raise RuntimeError('失败')",
    "from pydantic import BaseModel\nclass Schema(BaseModel):\n    required: int"])
def test_invalid_schema_initialization_is_explicit(source):
    with pytest.raises(StateInitializationError):
        python_initial_state(source)
    assert not any(name.startswith("lorenook_state_") for name in sys.modules)


@pytest.mark.parametrize("value", [{"年龄": "不是数字"}, {"未知字段": 1}, {"好感度": float("nan")}, [], None])
def test_schema_validation_failure_does_not_mutate_input(value):
    original = deepcopy(value)
    with pytest.raises(StateSchemaError):
        validate_state(SCHEMA, value)
    if isinstance(value, dict) and "好感度" in value:
        assert str(value) == str(original)
    else:
        assert value == original


def test_patch_standard_array_insert_and_pointers_preserve_original():
    old = {"arr": ["a", "b"], "a/b": {"~key": 1}, "": "空键"}
    operations = [
        {"op": "add", "path": "/arr/1", "value": "inserted"},
        {"op": "add", "path": "/arr/-", "value": "last"},
        {"op": "replace", "path": "/a~1b/~0key", "value": 2},
        {"op": "replace", "path": "/", "value": "改空键"},
        {"op": "remove", "path": "/arr/0"},
    ]
    before = deepcopy((old, operations))
    result, skipped = apply_operations(old, operations)
    assert result == {"arr": ["inserted", "b", "last"], "a/b": {"~key": 2}, "": "改空键"}
    assert skipped == 0 and (old, operations) == before


@pytest.mark.parametrize("bad", [
    None, 3, [], {"op": []}, {"op": "move", "path": "/x"},
    {"op": "replace", "path": "/missing", "value": 1}, {"op": "add", "path": "/missing/x", "value": 1},
    {"op": "remove", "path": "/missing"}, {"op": "add", "path": "/x"},
    {"op": "add", "path": "bad", "value": 1}, {"op": "add", "path": "/bad~2", "value": 1},
    {"op": "replace", "path": "/arr/-", "value": 1}, {"op": "replace", "path": "/arr/01", "value": 1},
    {"op": "remove", "path": "/arr/-1"}, {"op": "add", "path": "/arr/4", "value": 1},
    {"op": "add", "path": "/arr/١", "value": 1}, {"op": "remove", "path": ""},
    {"op": "replace", "path": "", "value": []},
])
def test_invalid_patch_is_skipped_and_following_operation_runs(bad):
    value, skipped = apply_operations({"arr": [0], "x": 0}, [bad, {"op": "replace", "path": "/x", "value": 2}])
    assert value == {"arr": [0], "x": 2} and skipped == 1


def test_patch_root_object_and_escaped_token_order():
    result, skipped = apply_operations({"old": 1}, [
        {"op": "replace", "path": "", "value": {"~1": 1}},
        {"op": "replace", "path": "/~01", "value": 2},
    ])
    assert result == {"~1": 2} and skipped == 0


@pytest.mark.parametrize("text", ["无标签", "<content>未闭合", "</content><content>x", "<content> </content>",
    "<content>a</content><content>b</content>"])
def test_invalid_ai_content(text):
    with pytest.raises(StateUpdateError):
        extract_content(text)


def test_ai_content_exact_text():
    assert extract_content("<report_nya~>分析</report_nya~><content> 正文\r\n </content><other>x</other>") == " 正文\r\n "


@pytest.fixture
def state_round(database, chat):
    with database.transaction() as session:
        repo = ArchiveRepository(session)
        character = repo.get(Character, chat[1])
        character.state_schema = SCHEMA
        character.state_reference, character.state_update_rules = "参考{{char}}设定", "限制{{ user }}好感度"
        repo.latest_state(character.id).content = python_initial_state(SCHEMA)
        model = repo.add(ModelConfig(chat_id=chat[0], name="状态模型", api_type="google_generate_content",
                                     base_url="https://provider.test/v1beta", api_key="state-key", model="test-model"))
        repo.add(ChatModelBinding(chat_id=chat[0], purpose="world", model_config_id=model.id))
        record = repo.create_round(chat[0], " 用户输入\r\n", "<report_nya~>不得提供</report_nya~><content> 正文\r\n </content>")
        return chat[0], chat[1], record.id


def world_update(database, chat_id, round_id, handler):
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        return run_world_update(database, client, chat_id, round_id)
    finally:
        client.close()


def test_world_step_saves_snapshot_and_progress_atomically(database, state_round):
    chat_id, character_id, round_id = state_round
    calls = []
    def handler(request):
        assert database.engine.pool.checkedout() == 0
        calls.append(request)
        body = json.loads(request.content)
        text = body["contents"][0]["parts"][0]["text"]
        assert "参考角色设定" in text and "限制身份好感度" in text
        assert "<身份>\n用户输入\n</身份>" in text and "<plot>\n正文\n</plot>" in text and "不得提供" not in text
        assert "好感度: 0" in text and "身份" in text
        assert body["generationConfig"]["responseMimeType"] == "text/plain"
        return httpx.Response(200, json=patch_response([
            {"op": "replace", "path": "/好感度", "value": 150},
            {"op": "replace", "path": "/不存在", "value": 1},
            {"op": "add", "path": "/列表/0", "value": "新增"},
        ]))
    result = world_update(database, chat_id, round_id, handler)
    assert result.archive_step == "round_summary"
    assert len(calls) == 1
    with database.read() as session:
        repo = Repository(session)
        assert repo.get(Round, round_id).archive_step == "round_summary"
        assert repo.get(Round, round_id).archive_error is None
        state = repo.latest_state(character_id)
        assert state.round_id == round_id and state.content["好感度"] == 100 and state.content["列表"] == ["新增"]
    with pytest.raises(ConflictError):
        world_update(database, chat_id, round_id, handler)


@pytest.mark.parametrize("operations", [[], [{"op": "replace", "path": "/年龄", "value": 16}]])
def test_world_where_only_time_moves_is_a_valid_result(database, state_round, operations):
    chat_id, character_id, round_id = state_round
    world_update(database, chat_id, round_id, lambda request: httpx.Response(200, json=patch_response(operations)))
    initial = python_initial_state(SCHEMA)
    with database.read() as session:
        repo = Repository(session)
        assert repo.state_for_round(chat_id, round_id).content == initial | {"世界": initial["世界"] | {"时间": "08:30"}}
        assert repo.get(Round, round_id).archive_step == "round_summary"


@pytest.mark.parametrize("failure,error", [("model", ModelCallError), ("json", StateUpdateError),
    ("candidate", StateUpdateError), ("schema", StateSchemaError), ("bad_part", StateUpdateError),
    ("content", StateUpdateError), ("world", StateUpdateError)])
def test_update_failure_keeps_old_state_and_records_retry_error(database, state_round, failure, error):
    chat_id, character_id, round_id = state_round
    if failure == "content":
        with database.transaction() as session:
            Repository(session).get(Round, round_id).ai_output = "缺少正文标签"
    calls = []
    def handler(request):
        calls.append(request)
        if failure == "model":
            return httpx.Response(429, json={"error": "state-key"})
        if failure == "json":
            value = patch_response([])
            value["candidates"][0]["content"]["parts"][0]["text"] = "not-json"
        elif failure == "candidate":
            value = {"candidates": []}
        elif failure == "bad_part":
            value = {"candidates": [{"finishReason": "STOP", "content": {"parts": [1]}}]}
        elif failure == "world":
            value = patch_response([{"op": "replace", "path": "/世界/时间", "value": "25:00"}])
        else:
            value = patch_response([{"op": "replace", "path": "/年龄", "value": "bad"}])
        return httpx.Response(200, json=value)
    with pytest.raises(error):
        world_update(database, chat_id, round_id, handler)
    assert len(calls) == (0 if failure == "content" else 1)
    with database.read() as session:
        repo = Repository(session)
        assert repo.latest_state(character_id).round_id is None
        record = repo.get(Round, round_id)
        assert record.archive_step == "world_update"
        assert (record.archive_error is None) == (failure == "content")
        assert "state-key" not in (record.archive_error or "")


def test_stale_generation_does_not_overwrite_newer_input(database, state_round):
    chat_id, character_id, round_id = state_round
    def handler(request):
        with database.transaction() as session:
            Repository(session).latest_state(character_id).content = python_initial_state(SCHEMA) | {"好感度": 9}
        return httpx.Response(200, json=patch_response([{"op": "replace", "path": "/好感度", "value": 5}]))
    with pytest.raises(ConflictError):
        world_update(database, chat_id, round_id, handler)
    with database.read() as session:
        repo = Repository(session)
        assert repo.latest_state(character_id).content["好感度"] == 9
        assert repo.get(Round, round_id).archive_step == "world_update"


def test_default_app_creates_schema_state_and_edits_initial_snapshot(database):
    async def scenario(client):
        character = (await client.post("/api/characters", json={"name": "角色", "state_schema": SCHEMA})).json()
        identity = (await client.post("/api/user-identities", json={"name": "用户"})).json()
        created = await client.post("/api/chats", json={"title": "聊天", "character_id": character["id"], "user_identity_id": identity["id"]})
        assert created.status_code == 201, created.text
        chat_id = created.json()["id"]
        assert created.json()["latest_state"]["content"] == python_initial_state(SCHEMA)
        path = f"/api/chats/{chat_id}/state"
        edited = await client.put(path, json={"content": {"好感度": -3}})
        assert edited.status_code == 200 and edited.json()["content"]["好感度"] == 0
        assert edited.json()["id"] == created.json()["latest_state"]["id"]
        invalid = await client.put(path, json={"content": {"年龄": "bad"}})
        assert invalid.status_code == 422
        assert (await client.get(path)).json() == edited.json()
        assert (await client.get("/api/chats/missing/state")).status_code == 404
    run_api(database, scenario)


def test_manual_edit_blocks_pending_archive_then_updates_latest_completed_state(database, state_round):
    chat_id, character_id, round_id = state_round
    async def scenario(client):
        path = f"/api/chats/{chat_id}/state"
        assert (await client.put(path, json={"content": {}})).status_code == 409
        with database.transaction() as session:
            repo = ArchiveRepository(session)
            repo.save_state(round_id, python_initial_state(SCHEMA))
            repo.save_summary(round_id, "摘要")
            repo.save_decision(round_id)
        result = await client.put(path, json={"content": {"好感度": 500}})
        assert result.status_code == 200 and result.json()["content"]["好感度"] == 100
        assert result.json()["round_id"] == round_id
    run_api(database, scenario)


def test_manual_edit_detects_race_after_validation(database, chat):
    def validator(source, content):
        with database.transaction() as session:
            Repository(session).latest_state(chat[1]).content = {"竞争": True}
        return content
    with pytest.raises(ConflictError, match="状态或 Schema 已变化"):
        replace_latest_state(database, chat[0], {"世界": WORLD, "新状态": True}, validator=validator)
    with database.read() as session:
        assert Repository(session).latest_state(chat[1]).content == {"竞争": True}


def test_retry_after_failure_clears_error(database, state_round):
    chat_id, character_id, round_id = state_round
    with pytest.raises(ModelCallError):
        world_update(database, chat_id, round_id, lambda request: httpx.Response(429, json={}))
    world_update(database, chat_id, round_id, lambda request: httpx.Response(200, json=patch_response([
        {"op": "replace", "path": "/好感度", "value": 1}])))
    with database.read() as session:
        repo = Repository(session)
        assert repo.get(Round, round_id).archive_error is None
        assert repo.latest_state(character_id).round_id == round_id


def test_world_step_scope_and_missing_binding_fail_before_model(database, state_round):
    chat_id, character_id, round_id = state_round
    with database.transaction() as session:
        repo = Repository(session)
        other = repo.add(Chat(title="另一个聊天")).id
        repo.add(Character(chat_id=other, name="其他角色"))
        repo.add(UserIdentity(chat_id=other, name="其他身份"))
        repo.delete(repo.model_binding(chat_id, "world"))
    calls = []
    def handler(request):
        calls.append(request)
    with pytest.raises(NotFoundError):
        world_update(database, other, round_id, handler)
    with pytest.raises(ConflictError):
        world_update(database, chat_id, round_id, handler)
    with pytest.raises(NotFoundError):
        world_update(database, chat_id, "missing", handler)
    assert calls == []


def test_state_save_failure_rolls_back_snapshot_and_step(database, state_round, monkeypatch):
    chat_id, character_id, round_id = state_round
    original = ArchiveRepository.save_state
    def fail_after_save(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise RuntimeError("保存后提交前失败")
    monkeypatch.setattr(ArchiveRepository, "save_state", fail_after_save)
    with pytest.raises(RuntimeError):
        world_update(database, chat_id, round_id, lambda request: httpx.Response(200, json=patch_response([
            {"op": "replace", "path": "/好感度", "value": 1}])))
    with database.read() as session:
        repo = Repository(session)
        assert repo.latest_state(character_id).round_id is None
        assert repo.get(Round, round_id).archive_step == "world_update"


def test_invalid_unicode_state_is_rejected():
    with pytest.raises(StateSchemaError):
        validate_state("", {"value": "\ud800"})


def test_manual_edit_detects_json_type_change(database, chat):
    with database.transaction() as session:
        Repository(session).latest_state(chat[1]).content = {"值": 1}
    def validator(source, content):
        with database.transaction() as session:
            state = Repository(session).latest_state(chat[1])
            session.execute(update(StateSnapshot).where(StateSnapshot.id == state.id).values(content={"值": True}))
        return content
    with pytest.raises(ConflictError):
        replace_latest_state(database, chat[0], {"世界": WORLD, "值": 2}, validator=validator)


def test_manual_edit_persists_integer_to_boolean_change(database, chat):
    with database.transaction() as session:
        Repository(session).latest_state(chat[1]).content = {"值": 1}
    replace_latest_state(database, chat[0], {"世界": WORLD, "值": True})
    with database.read() as session:
        assert Repository(session).latest_state(chat[1]).content["值"] is True


def test_editable_schema_example():
    source = (Path(__file__).parents[1] / "modules/state/examples/basic.py").read_text(encoding="utf-8")
    assert python_initial_state(source)["世界"]["地点"] == "未知"
    result = validate_state(source, {"角色": {"好感度": 150, "关系": "恋人"}})
    assert result["角色"]["好感度"] == 100 and result["角色"]["关系"] == "恋人"
    assert validate_state(source, {"角色": {"好感度": -1, "关系": "恋人"}})["角色"]["关系"] == "朋友"
    # On a world card, presence lives in 世界 and must pass the Schema on every later round.
    state = initial_state(python_initial_state, source, {"世界": {"在场": {"角色": True}}}, ["角色"])
    assert state["世界"]["在场"] == {"角色": True} and state["世界"]["地点"] == "未知"
    assert validate_state(source, state)["世界"]["在场"] == {"角色": True}


def test_state_history_lists_newest_snapshots_oldest_first(database, state_round):
    chat_id, _character_id, round_id = state_round
    later = {**python_initial_state(SCHEMA), "好感度": 30}
    with database.transaction() as session:
        ArchiveRepository(session).save_state(round_id, later)
    async def scenario(client):
        path = f"/api/chats/{chat_id}/state/history"
        both = (await client.get(path)).json()
        assert [entry["round_no"] for entry in both] == [0, 1]
        assert both[0]["content"] == python_initial_state(SCHEMA)
        assert both[1]["content"] == later
        assert [entry["round_no"] for entry in (await client.get(path, params={"limit": 1})).json()] == [1]
        assert (await client.get(path, params={"limit": 0})).status_code == 422
        assert (await client.get("/api/chats/missing/state/history")).status_code == 404
    run_api(database, scenario)
