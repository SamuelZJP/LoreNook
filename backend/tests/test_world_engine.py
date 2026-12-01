"""The world engine: main timeline, isolated roles, arbiter, and what each role remembers."""

import json
import re

import httpx
import pytest

from backend.llm.client import ModelClient
from backend.modules.memory.layout import witnessed_layout
from backend.modules.memory.render import render_dated
from backend.modules.memory.sources import MemorySources
from backend.modules.world.apply import apply_role, forget
from backend.modules.world.contract import with_roles
from backend.modules.world.plan import plan_role
from backend.modules.world.scope import role_scope, within, world_scope
from backend.repository.archive import ArchiveRepository
from backend.repository.models import Character, ChatModelBinding, Definition, ModelConfig
from backend.repository.queries import Repository
from backend.schemas.archive import ArchiveConfirm
from backend.schemas.memory import ArchivedRound, EpisodeMemory, MemoryLayout, MemorySegment
from backend.shared.errors import ArchiveExecutionError
from backend.tests.state_fixtures import WORLD
from backend.tests.test_catalog_api import run_api
from backend.workflows.archive import confirm_archive, retry_archive


def role(present=False, actions=(), memories=(), **extra):
    return {"在场": present, "行动": list(actions), "记忆": list(memories), **extra}


def state(time="08:00", date="2026-10-19", **roles):
    return {"世界": WORLD | {"时间": time, "日期": date}, **roles}


# Plain data: plan, apply, scopes

@pytest.mark.parametrize("before,after,log,date,acts,consolidate", [
    (False, False, ["a"], "2026-10-19", True, False),
    (False, False, ["a"], "2026-10-20", True, True),
    (False, False, [], "2026-10-20", True, False),
    (False, True, ["a"], "2026-10-19", True, True),
    (True, True, ["a"], "2026-10-20", False, True),
    (True, False, [], "2026-10-19", True, False),
])
def test_plan_decides_acting_and_consolidation(before, after, log, date, acts, consolidate):
    turn = plan_role("甲", state(甲=role(before, log)), state("09:00", date, 甲=role(after, log)))
    assert (turn.acts, turn.consolidate, turn.log_date) == (acts, consolidate, "2026-10-19")
    assert turn.sees_round == (before or after)
    assert (turn.span.start_time, turn.span.end_date, turn.span.end_time) == ("08:00", date, "09:00")


def test_forget_keeps_important_and_newest_unimportant():
    items = [{"日期": "2026-10-19", "内容": str(n), "重要": n in (0, 3)} for n in range(6)]
    assert [item["内容"] for item in forget(items, 2)] == ["0", "3", "4", "5"]
    assert [item["内容"] for item in forget(items, 0)] == ["0", "3"]


def test_apply_consolidates_forgets_appends_and_protects_system_fields():
    old = [{"日期": "2026-10-18", "内容": "旧事", "重要": False}]
    field = role(False, ["吃冰激凌", "散步"], old, 服装="校服")
    turn = plan_role("甲", state(甲=field), state(date="2026-10-20", 甲=field))
    result, skipped = apply_role(field, turn, actions=["睡觉"], events=[("吃冰激凌后散步", False), ("约定", True)],
                                 operations=[{"op": "replace", "path": "/甲/服装", "value": "睡衣"},
                                             {"op": "replace", "path": "/甲/记忆", "value": []},
                                             {"op": "replace", "path": "/甲/在场", "value": True},
                                             {"op": "replace", "path": "/乙/服装", "value": "x"},
                                             {"op": "replace", "path": "", "value": {}}],
                                 memory_limit=1)
    assert skipped == 4
    assert result["服装"] == "睡衣" and result["在场"] is False and result["行动"] == ["睡觉"]
    assert [item["内容"] for item in result["记忆"]] == ["吃冰激凌后散步", "约定"]


def test_role_in_main_timeline_all_round_adds_no_actions():
    field = role(True, [])
    turn = plan_role("甲", state(甲=field), state(甲=field))
    result, _ = apply_role(field, turn, actions=["不该出现"], events=[], operations=[], memory_limit=5)
    assert result["行动"] == []


def test_world_scope_keeps_roles_to_presence():
    operations = [{"op": "replace", "path": "/世界/时间", "value": "09:00"},
                  {"op": "replace", "path": "/甲/在场", "value": True},
                  {"op": "replace", "path": "/甲/服装", "value": "x"},
                  {"op": "replace", "path": "/甲", "value": {}},
                  {"op": "replace", "path": "", "value": {}},
                  {"op": "replace", "path": "/灾难", "value": "地震"}, "坏操作"]
    kept, dropped = within(operations, world_scope(["甲"]))
    assert dropped == 3 and [item if isinstance(item, str) else item["path"] for item in kept] == [
        "/世界/时间", "/甲/在场", "/灾难", "坏操作"]
    assert within([{"op": "add", "path": "/甲/新", "value": 1}, {"op": "add", "path": "/甲~1x/a", "value": 1}],
                  role_scope("甲"))[1] == 1


def test_with_roles_fills_and_checks_system_fields():
    assert with_roles({"世界": WORLD, "甲": {}}, ["甲"])["甲"] == role()
    for bad in ({"世界": WORLD}, {"世界": WORLD, "甲": {"在场": "是"}},
                {"世界": WORLD, "甲": {"记忆": [{"日期": "坏", "内容": "x", "重要": True}]}},
                {"世界": WORLD, "甲": {"行动": [1]}}):
        with pytest.raises(ValueError):
            with_roles(bad, ["甲"])


# Memory a role witnessed

def sources(count=6):
    rounds = [ArchivedRound(id=f"r{n}", round_no=n, user_input=f"输入{n}", ai_output=f"<content>正文{n}</content>",
                            summary=f"摘要{n}", world=WORLD | {"日期": f"2026-10-{18 + n:02}"}) for n in range(1, count + 1)]
    episodes = [] if count < 4 else [EpisodeMemory(id="e1", start_round_id="r1", end_round_id="r2", start_round_no=1, end_round_no=2,
                              summary="情节一"),
                EpisodeMemory(id="e2", start_round_id="r3", end_round_id="r4", start_round_no=3, end_round_no=4,
                              summary="情节二")]
    return MemorySources.build(rounds, episodes)


def test_witnessed_layout_keeps_whole_episodes_splits_partial_and_drops_unseen():
    layout = MemoryLayout(memory=[MemorySegment(kind="episode", numbers=[1, 2]), MemorySegment(kind="summary", numbers=[5])],
                          recent_rounds=[6])
    seen = witnessed_layout(layout, sources(), {1, 2, 4, 6})
    assert seen == MemoryLayout(memory=[MemorySegment(kind="episode", numbers=[1]), MemorySegment(kind="summary", numbers=[4])],
                                recent_rounds=[6])
    assert witnessed_layout(layout, sources(), set()) == MemoryLayout(memory=[], recent_rounds=[])


def test_dated_memory_puts_own_memories_first_on_the_same_date():
    layout = MemoryLayout(memory=[MemorySegment(kind="summary", numbers=[1, 2])], recent_rounds=[3])
    text = render_dated(layout, sources(3), [("2026-10-20", "2026-10-20 自己的事"), ("2026-10-30", "2026-10-30 后来")], "我")
    assert text.index("摘要1") < text.index("自己的事") < text.index("摘要2") < text.index("<plot>\n正文3") < text.index("后来")


# The whole pipeline

ROLES = ["甲", "乙"]


@pytest.fixture
def world_chat(database, chat):
    chat_id, character_id = chat
    with database.transaction() as session:
        repo = Repository(session)
        character = repo.get(Character, character_id)
        character.roles = ROLES
        repo.add(Definition(character_id=character_id, content="世界公共词条"))
        repo.add(Definition(character_id=character_id, content="甲的秘密", role="甲"))
        repo.add(Definition(character_id=character_id, content="乙的秘密", role="乙"))
        repo.latest_state(character_id).content = state(甲=role(True, 服装="校服"), 乙=role(False, ["上学"]))
        model = repo.add(ModelConfig(chat_id=chat_id, name="引擎", api_type="google_generate_content",
                                     base_url="https://provider.test/v1beta", model="test"))
        for purpose in ("world", "role", "arbiter", "round_summary", "episode_summary"):
            repo.add(ChatModelBinding(chat_id=chat_id, purpose=purpose, model_config_id=model.id))
    return chat_id, character_id


def text_response(text):
    return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]})


def engine_handler(prompts, *, fail_role=None, new_day=False):
    failed = set()

    def handler(request):
        body = json.loads(request.content)
        system = body["systemInstruction"]["parts"][0]["text"]
        prompt = body["contents"][0]["parts"][0]["text"]
        if "主时空" in system:
            prompts.setdefault("world", []).append(prompt)
            prompts.setdefault("world_system", []).append(system)
            patch = [{"op": "replace", "path": "/世界/时间", "value": "09:00"},
                     {"op": "replace", "path": "/乙/服装", "value": "越界"}]
            if new_day:
                patch.append({"op": "replace", "path": "/世界/日期", "value": "2026-10-20"})
            return text_response(f"<Analysis>过了一小时。</Analysis>\n"
                                 f"<JSONPatch>{json.dumps(patch, ensure_ascii=False)}</JSONPatch>")
        if "一个角色" in system:
            name = re.search(r'<role_identity name="(.+?)">', prompt)[1]
            prompts.setdefault(name, []).append(prompt)
            if name == fail_role and name not in failed:
                failed.add(name)
                return text_response("没有标签")
            parts = [f'<JSONPatch>[{{"op": "add", "path": "/{name}/心情", "value": "好"}}]</JSONPatch>']
            if "<Actions>" in prompt:
                parts.append(f'<Actions>["{name}写作业"]</Actions>')
            if "<Events>" in prompt:
                parts.append('<Events>[{"内容": "上了一天学", "重要": false}]</Events>')
            return text_response("".join(parts))
        if "裁决者" in system:
            prompts.setdefault("arbiter", []).append(prompt)
            return text_response('<JSONPatch>[{"op": "replace", "path": "/甲/心情", "value": "平静"}]</JSONPatch>')
        prompts.setdefault("summary", []).append(prompt)
        return text_response("2026/10/19—09:00—教室\n" + "甲和乙各自度过了这一段时间，互不知情。" * 10)
    return handler


def confirm(database, chat_id, handler, previous=None):
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        return confirm_archive(database, client, chat_id, ArchiveConfirm(
            user_input="你好", ai_output="<content>甲在教室里和用户说话。</content>", based_on_round_id=previous))
    finally:
        client.close()


def test_round_runs_world_then_isolated_roles_then_arbiter(database, world_chat):
    chat_id, character_id = world_chat
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, new_day=True))
    assert progress.round.archive_step == "complete"
    saved = progress.state.content
    assert saved["世界"]["时间"] == "09:00"
    # The main timeline cannot reach inside a role; the arbiter can.
    assert "服装" not in saved["乙"] and saved["甲"]["心情"] == "平静" and saved["乙"]["心情"] == "好"
    # 甲 was in the main timeline all round: frozen sub-timeline. 乙 lived its own time and its day became memory.
    assert saved["甲"]["行动"] == [] and saved["甲"]["服装"] == "校服"
    assert saved["乙"]["行动"] == ["乙写作业"]
    assert saved["乙"]["记忆"] == [{"日期": "2026-10-19", "内容": "上了一天学", "重要": False}]
    # Each role sees the world and only its own entries; only the role in the scene sees the plot.
    first, second = prompts["甲"][0], prompts["乙"][0]
    assert "世界公共词条" in first and "甲的秘密" in first and "乙的秘密" not in first
    assert "乙的秘密" in second and "甲的秘密" not in second
    assert "甲在教室里和用户说话" in first and "甲在教室里和用户说话" not in second
    assert "<Actions>" not in first and "<Actions>" in second and "<Events>" in second
    assert "乙写作业" in prompts["arbiter"][0]
    # The main timeline: rules in the system prompt with the user's name, material then the task.
    world, system = prompts["world"][0], prompts["world_system"][0]
    assert "{{" not in system and "<principles>" in system and "<principles>" not in world
    assert "<recent_memories>\n（无）" in world and "<roles>甲、乙</roles>" in world
    assert world.index("<state>") < world.index("<round>") < world.index("<instruction>")
    with database.read() as session:
        assert Repository(session).archive_parts(progress.round.id) == {}


def test_failed_role_is_retried_alone(database, world_chat):
    chat_id, _ = world_chat
    prompts = {}
    handler = engine_handler(prompts, fail_role="乙")
    with pytest.raises(ArchiveExecutionError) as caught:
        confirm(database, chat_id, handler)
    progress = caught.value.progress
    assert progress.round.archive_step == "role_update" and progress.round.archive_error.startswith("乙：")
    with database.read() as session:
        assert set(Repository(session).archive_parts(progress.round.id)) == {"world", "甲"}
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        result = retry_archive(database, client, chat_id, progress.round.id, "role_update")
    finally:
        client.close()
    assert result.round.archive_step == "complete"
    assert len(prompts["world"]) == 1 and len(prompts["甲"]) == 1 and len(prompts["乙"]) == 2


def test_role_remembers_only_rounds_it_witnessed(database, world_chat):
    chat_id, character_id = world_chat
    with database.transaction() as session:
        repo = ArchiveRepository(session)
        for number, (甲, 乙) in enumerate([(True, False), (True, False)], start=1):
            record = repo.create_round(chat_id, f"输入{number}", f"<content>第{number}轮正文</content>")
            repo.save_state(record.id, state(f"08:0{number}", 甲=role(甲), 乙=role(乙)))
            repo.save_summary(record.id, f"摘要{number}")
            repo.save_decision(record.id)
        previous = record.id
    prompts = {}
    confirm(database, chat_id, engine_handler(prompts), previous)
    assert "第1轮正文" in prompts["甲"][0] and "第2轮正文" in prompts["甲"][0]
    assert "第1轮正文" not in prompts["乙"][0] and "第2轮正文" not in prompts["乙"][0]
    assert "<recent_memories>\n摘要1\n摘要2\n</recent_memories>" in prompts["world"][0]


def test_card_without_roles_saves_after_the_main_timeline(database, chat):
    chat_id, _ = chat
    with database.transaction() as session:
        repo = Repository(session)
        model = repo.add(ModelConfig(chat_id=chat_id, name="引擎", api_type="google_generate_content",
                                     base_url="https://provider.test/v1beta", model="test"))
        for purpose in ("world", "round_summary"):
            repo.add(ChatModelBinding(chat_id=chat_id, purpose=purpose, model_config_id=model.id))
    prompts = {}
    assert confirm(database, chat_id, engine_handler(prompts)).round.archive_step == "complete"
    assert set(prompts) == {"world", "world_system", "summary"}


def test_roster_and_entry_roles_are_checked(database):
    async def scenario(client):
        state_value = {"世界": WORLD, "甲": {}}
        base = {"name": "世界卡", "scenes": [{"name": "开场", "initial_state": state_value}]}
        assert (await client.post("/api/characters", json=base | {"roles": ["世界"]})).status_code == 422
        assert (await client.post("/api/characters", json=base | {"roles": ["甲", "甲"]})).status_code == 422
        unknown = base | {"roles": ["甲"], "definitions": [{"content": "x", "role": "乙"}]}
        assert (await client.post("/api/characters", json=unknown)).status_code == 422
        missing = base | {"roles": ["甲", "乙"]}
        assert (await client.post("/api/characters", json=missing)).status_code == 422
        created = await client.post("/api/characters", json=base | {"roles": ["甲"], "definitions": [{"content": "x", "role": "甲"}]})
        assert created.status_code == 201, created.text
        path = f"/api/characters/{created.json()['id']}"
        assert (await client.patch(path, json={"roles": []})).status_code == 409
        definitions = f"{path}/definitions"
        assert (await client.post(definitions, json={"content": "y", "role": "乙"})).status_code == 409
        assert (await client.post(definitions, json={"content": "y", "role": "甲"})).status_code == 201
        identity = await client.post("/api/user-identities", json={"name": "我", "definitions": [{"content": "x", "role": "甲"}]})
        assert identity.status_code == 422
        chat = await client.post("/api/chats", json={"title": "聊天", "character_id": created.json()["id"],
                                                      "user_identity_id": (await client.post("/api/user-identities", json={"name": "我"})).json()["id"]})
        assert chat.status_code == 201, chat.text
        assert chat.json()["latest_state"]["content"]["甲"] == role()
        assert chat.json()["character"]["roles"] == ["甲"]
    run_api(database, scenario)
