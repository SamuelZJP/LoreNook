"""The world engine: main timeline, isolated roles, arbiter, and role memory on the world memory's track."""

import json
import re
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from backend.llm.client import ModelClient
from backend.modules.episode_summary.prompts import render_role_prompt, render_role_system
from backend.modules.memory.role import RoleSources, absent_roles, away_items, render_role, role_items
from backend.modules.memory.service import MemoryService
from backend.modules.memory.sources import MemorySources
from backend.modules.world.apply import apply_role
from backend.modules.world.contract import directive, moved_on, pending, with_roles
from backend.modules.world.plan import plan_role
from backend.modules.world.scope import role_scope, roles_scope, within, world_scope
from backend.repository.archive import ArchiveRepository
from backend.repository.models import (
    Character, Chat, ChatModelBinding, Definition, ModelConfig, RoleAction, RoleEpisode, Round, StateSnapshot, User,
)
from backend.repository.queries import Repository
from backend.schemas.archive import ArchiveConfirm
from backend.schemas.episode_summary import RoleEpisodeUnit
from backend.schemas.memory import ActionMemory, ArchivedRound, EpisodeMemory, MemoryLayout, MemorySegment
from backend.shared.errors import ArchiveExecutionError, ConflictError
from backend.shared.summary_header import dates_header, span_header
from backend.tests.state_fixtures import WORLD
from backend.tests.test_catalog_api import run_api
from backend.workflows.archive import confirm_archive, redo_archive, retry_archive


def state(time="08:00", date="2026-10-19", present=None, **roles):
    world = WORLD | {"时间": time, "日期": date}
    if present is not None:
        world["在场"] = present
    return {"世界": world, **roles}


# Plain data: plan, headers, scopes, contract

def test_plan_reads_presence_and_the_time_span():
    turn = plan_role("甲", state(), state("09:30", present={"甲": True}))
    assert (turn.present, turn.span) == (True, "2026-10-19 08:00—09:30")
    turn = plan_role("甲", state("22:00"), state("07:00", "2026-10-20", present={"甲": False}))
    assert (turn.present, turn.span) == (False, "2026-10-19 22:00—2026-10-20 07:00")


def test_role_episode_header_has_dates_only():
    assert dates_header([state(), state(date="2026-10-21")]) == "2026-10-19—2026-10-21"
    assert dates_header([state(), state("23:00")]) == "2026-10-19"
    assert span_header(state(), state("08:30")) == "2026-10-19 08:00—08:30"


def test_scopes_keep_each_model_to_its_part():
    operations = [{"op": "replace", "path": "/世界/时间", "value": "09:00"},
                  {"op": "replace", "path": "/世界/在场/甲", "value": True},
                  {"op": "replace", "path": "/甲/服装", "value": "x"},
                  {"op": "replace", "path": "/甲", "value": {}},
                  {"op": "replace", "path": "", "value": {}},
                  {"op": "replace", "path": "/灾难", "value": "地震"}, "坏操作"]
    kept, dropped = within(operations, world_scope(["甲"]))
    assert dropped == 3 and [item if isinstance(item, str) else item["path"] for item in kept] == [
        "/世界/时间", "/世界/在场/甲", "/灾难", "坏操作"]
    kept, dropped = within(operations, roles_scope(["甲"]))
    assert [item if isinstance(item, str) else item["path"] for item in kept] == ["/甲/服装", "坏操作"]
    assert within([{"op": "add", "path": "/甲/新", "value": 1}, {"op": "add", "path": "/乙/a", "value": 1}],
                  role_scope("甲"))[1] == 1


def test_apply_role_keeps_to_its_own_object():
    result, skipped = apply_role({"服装": "校服"}, "甲", [
        {"op": "replace", "path": "/甲/服装", "value": "睡衣"}, {"op": "replace", "path": "/世界/在场/甲", "value": True},
        {"op": "replace", "path": "/甲/不存在", "value": 1}])
    assert result == {"服装": "睡衣"} and skipped == 2


def test_with_roles_fills_and_checks_presence():
    filled = with_roles({"世界": WORLD, "甲": {}, "乙": {}}, ["甲", "乙"])
    assert filled["世界"]["在场"] == {"甲": False, "乙": False} and filled["甲"] == {}
    assert "在场" not in with_roles({"世界": WORLD}, [])["世界"]
    for bad in ({"世界": WORLD}, {"世界": WORLD | {"在场": {"甲": "是"}}, "甲": {}},
                {"世界": WORLD | {"在场": {"丙": True}}, "甲": {}}, {"世界": WORLD | {"在场": []}, "甲": {}}):
        with pytest.raises(ValueError):
            with_roles(bad, ["甲"])
    with pytest.raises(ValueError, match="世界.在场.甲 仍为待定"):
        with_roles({"世界": WORLD | {"在场": {"甲": "待定"}}, "甲": {}}, ["甲"])


def test_main_timeline_starts_from_every_role_pending():
    previous = state(present={"甲": True, "乙": False}, 甲={}, 乙={})
    assert pending(previous, ["甲", "乙"])["世界"]["在场"] == {"甲": "待定", "乙": "待定"}
    assert previous["世界"]["在场"] == {"甲": True, "乙": False}
    assert "在场" not in pending(state(), [])["世界"]


def test_main_timeline_moves_time_on_by_a_minute_at_least():
    moved_on(state("08:00"), state("08:01"))
    moved_on(state("23:59"), state("00:00", "2026-10-20"))
    for later in (state("08:00"), state("07:59"), state("09:00", "2026-10-18")):
        with pytest.raises(ValueError, match="世界时间必须晚于上一状态"):
            moved_on(state("08:00"), later)


def test_directive_keeps_the_card_order_and_needs_text_and_roles():
    assert directive(["甲", "乙"], " 去图书馆 ", ["乙", "甲"]).model_dump() == {"text": "去图书馆", "roles": ["甲", "乙"]}
    assert directive(["甲"], "  ", ["甲"]) is None and directive(["甲"], "去", []) is None
    with pytest.raises(ConflictError, match="丙"):
        directive(["甲"], "去", ["丙"])


# Plain data: a role's memory is the world layout, item by item

def sources(presence):
    """Rounds 1–6 on consecutive days; `presence` is 甲's per round. Episodes: 1–2 and 3–4."""
    rounds = [ArchivedRound(id=f"r{n}", round_no=n, user_input=f"输入{n}", ai_output=f"<content>正文{n}</content>",
                            summary=f"摘要{n}", world=WORLD | {"日期": f"2026-10-{18 + n:02}", "在场": {"甲": present}})
              for n, present in enumerate(presence, start=1)]
    episodes = [EpisodeMemory(id="e1", start_round_id="r1", end_round_id="r2", start_round_no=1, end_round_no=2,
                              summary="情节一"),
                EpisodeMemory(id="e2", start_round_id="r3", end_round_id="r4", start_round_no=3, end_round_no=4,
                              summary="情节二")]
    return MemorySources.build(rounds, episodes)


def actions(*numbers):
    return {n: ActionMemory(id=f"r{n}", round_no=n, summary=f"行动{n}") for n in numbers}


def memory_text(world, own):
    return render_role(role_items(LAYOUT, world, own), world, "我")


LAYOUT = MemoryLayout(memory=[MemorySegment(kind="episode", numbers=[1, 2]), MemorySegment(kind="summary", numbers=[5])],
                      recent_rounds=[6])


def test_role_memory_substitutes_each_item():
    world = sources([True, True, True, False, False, True])
    own = RoleSources(name="甲", actions=actions(4, 5),
                      episodes={2: world.episodes[2].model_copy(update={"summary": "甲的情节二"})})
    text = memory_text(world, own)
    # Present throughout: the world's episode. Absent somewhere: its own. Absent rounds: its actions.
    assert text == "情节一\n甲的情节二\n行动5\n\n2026-10-24—08:00\n\n<我>\n输入6\n</我>\n\n<plot>\n正文6\n</plot>"


def test_role_memory_before_role_episodes_falls_back_to_units():
    world = sources([True, True, True, False, False, False])
    text = memory_text(world, RoleSources(name="甲", actions=actions(4, 6), episodes={}))
    # Episode 2 has no role episode: round 3 as summary, round 4 as action. Round 5 has no action: left out.
    assert text == "情节一\n摘要3\n行动4\n行动6"


def test_writing_gets_each_role_time_away_only():
    world = sources([True, True, True, False, False, True])

    def away(own):
        return render_role(away_items(LAYOUT, world, own), world, "我")

    own = {2: world.episodes[2].model_copy(update={"summary": "甲的情节二"})}
    offscreen = {2: world.episodes[2].model_copy(update={"summary": "甲的场外二"})}
    # Present throughout and present rounds: nothing. Present and absent: its off-screen episode, else its actions.
    assert away(RoleSources(name="甲", actions=actions(4, 5), episodes=own, offscreen=offscreen)) == "甲的场外二\n行动5"
    assert away(RoleSources(name="甲", actions=actions(4, 5), episodes=own)) == "行动4\n行动5"
    world = sources([False, False, True, True, True, True])
    own = {1: world.episodes[1].model_copy(update={"summary": "甲的情节一"})}
    # Absent throughout: its own episode, which is all time away.
    assert away(RoleSources(name="甲", actions=actions(1, 2), episodes=own)) == "甲的情节一"


def test_role_episode_prompt_tags_each_unit_and_judges_from_the_role():
    units = [RoleEpisodeUnit(kind="scene", text="2026-10-19—08:00—教室\n乙和林远说话。"),
             RoleEpisodeUnit(kind="action", text="2026-10-19 08:00—12:00\n煮了面。")]
    prompt = render_role_prompt(SimpleNamespace(role="乙", units=units))
    assert prompt.startswith("<memories>\n<scene>\n2026-10-19—08:00—教室\n乙和林远说话。\n</scene>\n<action>\n")
    system = render_role_system("乙")
    assert "{{" not in system and "乙之后会想错、做错或接不上吗" in system and "后续剧情" not in system


def test_absent_roles_need_their_own_episode():
    worlds = [WORLD | {"在场": {"甲": True, "乙": False}}, WORLD | {"在场": {"甲": True, "乙": True}}]
    assert absent_roles(["甲", "乙"], worlds) == ["乙"]


# The whole pipeline

ROLES = ["甲", "乙"]


@pytest.fixture
def world_chat(database, chat):
    chat_id, character_id = chat
    with database.transaction() as session:
        repo = Repository(session)
        character = repo.get(Character, character_id)
        character.roles = ROLES
        character.role_rules = {"甲": {"reference": "甲的变量说明", "update_rules": "甲的更新规则"}}
        repo.add(Definition(character_id=character_id, has_template=True,
                            content="世界公共词条{% if state['世界']['在场']['乙'] %}·乙在{% endif %}"))
        repo.add(Definition(character_id=character_id, content="甲的秘密", role="甲"))
        # Trimmed for writing while 乙 is absent; 乙 is always present to itself.
        repo.add(Definition(character_id=character_id, role="乙", has_template=True,
                            content="{% if state['世界']['在场']['乙'] %}乙的秘密{% else %}乙不在{% endif %}"))
        repo.latest_state(character_id).content = state(present={"甲": True, "乙": False}, 甲={"服装": "校服"}, 乙={})
        model = repo.add(ModelConfig(chat_id=chat_id, name="引擎", api_type="google_generate_content",
                                     base_url="https://provider.test/v1beta", model="test"))
        for purpose in ("world", "role", "arbiter", "round_summary", "episode_summary"):
            repo.add(ChatModelBinding(chat_id=chat_id, purpose=purpose, model_config_id=model.id))
    return chat_id, character_id


def text_response(text):
    return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]})


def engine_handler(prompts, *, fail_role=None, new_day=False, time="09:00", keep_time=0, bad_mood=0, undecided=0):
    """`keep_time`: how many main-timeline answers leave the time as it was; `undecided`: how many leave 乙's
    presence pending; `bad_mood`: how many arbiter answers give 甲 a mood the state script rejects."""
    failed = set()
    counts = {"world": 0, "arbiter": 0}

    def handler(request):
        body = json.loads(request.content)
        system = body["systemInstruction"]["parts"][0]["text"]
        prompt = body["contents"][0]["parts"][0]["text"]
        if "主时空" in system and "裁决者" not in system:
            prompts.setdefault("world", []).append(prompt)
            prompts.setdefault("world_system", []).append(system)
            counts["world"] += 1
            patch = [{"op": "replace", "path": "/世界/时间", "value": "08:00" if counts["world"] <= keep_time else time},
                     {"op": "replace", "path": "/世界/在场/甲", "value": True},
                     {"op": "replace", "path": "/乙/服装", "value": "越界"}]
            if counts["world"] > undecided:
                patch.append({"op": "replace", "path": "/世界/在场/乙", "value": False})
            if new_day:
                patch.append({"op": "replace", "path": "/世界/日期", "value": "2026-10-20"})
            return text_response(f"<Analysis>过了一小时。</Analysis>\n"
                                 f"<JSONPatch>{json.dumps(patch, ensure_ascii=False)}</JSONPatch>")
        if "<knowledge>" in system:
            name = re.match(r"<role>\n你是(.+?)。", system)[1]
            prompts.setdefault(name, []).append(prompt)
            prompts.setdefault(f"{name}_system", []).append(system)
            if name == fail_role and name not in failed:
                failed.add(name)
                return text_response("没有标签")
            parts = [f"<Action>{name}写作业</Action>"] if "<Action>" in system else []
            parts.append(f'<JSONPatch>[{{"op": "add", "path": "/{name}/心情", "value": "好"}}]</JSONPatch>')
            return text_response("".join(parts))
        if "裁决者" in system:
            prompts.setdefault("arbiter", []).append(prompt)
            prompts.setdefault("arbiter_system", []).append(system)
            rewrites = {"乙": "在家写作业", "甲": "甲没有行动，改不了"} if "乙写作业" in prompt else {}
            counts["arbiter"] += 1
            mood = "坏" if counts["arbiter"] <= bad_mood else "平静"
            return text_response('<Analysis>乙的行动与主时空矛盾。</Analysis>\n'
                                 f'<JSONPatch>[{{"op": "replace", "path": "/甲/心情", "value": "{mood}"}},'
                                 '{"op": "replace", "path": "/世界/地点", "value": "裁决者改不了"}]</JSONPatch>\n'
                                 f"<Actions>{json.dumps(rewrites, ensure_ascii=False)}</Actions>")
        if "<memories>" in prompt:
            prompts.setdefault("role_episode", []).append(prompt)
            return text_response(json.dumps({"title": "乙的日子", "summary": "乙独自过了几天。"}, ensure_ascii=False))
        if "<rounds>" in prompt:
            prompts.setdefault("episode", []).append(prompt)
            return text_response(json.dumps({"title": "情节", "summary": "几天的事。"}, ensure_ascii=False))
        prompts.setdefault("summary", []).append(prompt)
        return text_response("甲和乙各自度过了这一段时间，互不知情。")
    return handler


def confirm(database, chat_id, handler, previous=None, **instruction):
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        return confirm_archive(database, client, chat_id, ArchiveConfirm(
            user_input="你好", ai_output="<content>甲在教室里和用户说话。</content>", based_on_round_id=previous,
            **instruction))
    finally:
        client.close()


def test_round_runs_world_then_isolated_roles_then_arbiter(database, world_chat):
    chat_id, character_id = world_chat
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, new_day=True))
    assert progress.round.archive_step == "complete"
    saved = progress.state.content
    assert saved["世界"]["时间"] == "09:00" and saved["世界"]["在场"] == {"甲": True, "乙": False}
    # The main timeline cannot reach inside a role; the arbiter can, and only there.
    assert "服装" not in saved["乙"] and saved["甲"]["心情"] == "平静" and saved["乙"]["心情"] == "好"
    assert saved["世界"]["地点"] == "" and saved["甲"]["服装"] == "校服"
    # Only the absent role writes an action; the arbiter may rewrite it; it is kept with its time span as header.
    with database.read() as session:
        actions = [(row.role, row.summary) for row in session.query(RoleAction)]
    assert actions == [("乙", "2026-10-19 08:00—2026-10-20 09:00\n在家写作业")]
    # Each role sees the world and only its own entries and rules; only the present role sees the plot.
    first, second = prompts["甲"][0], prompts["乙"][0]
    # Entries are rendered with the role present to itself, though 乙 is absent from the main timeline.
    assert "世界公共词条\n" in first and "甲的秘密" in first and "乙的秘密" not in first
    assert "世界公共词条·乙在" in second and "乙的秘密" in second and "乙不在" not in second
    assert "甲的秘密" not in second
    assert "<reference>\n甲的变量说明\n</reference>" in first and "<reference>\n（无）\n</reference>" in second
    assert "甲在教室里和用户说话" in first and "甲在教室里和用户说话" not in second
    assert "<time_span>2026-10-19 08:00—2026-10-20 09:00</time_span>" in first
    first_system, second_system = prompts["甲_system"][0], prompts["乙_system"][0]
    assert "<Action>" not in first_system and "<Action>" in second_system
    assert "{{" not in first_system + second_system and "路径以 /乙/ 开头" in second_system
    # The arbiter: the round, the main timeline's result, the span, then each role in its own block.
    arbiter, arbiter_system = prompts["arbiter"][0], prompts["arbiter_system"][0]
    assert "{{" not in arbiter_system and "<conflicts>" in arbiter_system
    assert "<time_span>2026-10-19 08:00—2026-10-20 09:00</time_span>" in arbiter
    assert '<role name="乙" present="false">' in arbiter and "<action>\n乙写作业\n</action>" in arbiter
    # Each role's block carries its own entries, as the role sees them, and its reference; world entries stay out.
    assert ('<role name="甲" present="true">\n<role_identity>\n甲的秘密\n</role_identity>\n'
            "<reference>\n甲的变量说明\n</reference>\n<state>") in arbiter
    assert ('<role name="乙" present="false">\n<role_identity>\n乙的秘密\n</role_identity>\n'
            "<reference>\n（无）\n</reference>\n<state>") in arbiter
    assert "世界公共词条" not in arbiter and "<role_identity>" in arbiter_system
    world_state = arbiter[arbiter.index("<world_state>"):arbiter.index("</world_state>")]
    assert "服装" not in world_state and "在场" in world_state
    # The main timeline: rules in the system prompt with the user's name, material then the task.
    world, system = prompts["world"][0], prompts["world_system"][0]
    assert "{{" not in system and "<principles>" in system and "<principles>" not in world
    assert "<recent_memories>\n（无）" in world and "<roles>甲、乙</roles>" in world
    # Presence is decided afresh: the previous round's is not shown.
    assert "在场:\n    甲: 待定\n    乙: 待定" in world
    assert world.index("<state>") < world.index("<round>") < world.index("<instruction>")
    # Without a temporary instruction no model hears of one.
    assert not any("<plan>" in text for texts in prompts.values() for text in texts)
    with database.read() as session:
        assert Repository(session).archive_parts(progress.round.id) == {}


def test_instruction_reaches_its_roles_and_the_arbiter_across_a_retry(database, world_chat):
    chat_id, _ = world_chat
    prompts = {}
    handler = engine_handler(prompts, fail_role="乙")
    with pytest.raises(ArchiveExecutionError) as caught:
        confirm(database, chat_id, handler, instruction=" 乙去图书馆 ", instruction_roles=["乙"])
    round_id = caught.value.progress.round.id
    with database.read() as session:
        assert set(Repository(session).archive_parts(round_id)) == {"world", "甲"}
        record = session.get(Round, round_id)
        assert (record.instruction, record.instruction_roles) == ("乙去图书馆", ["乙"])
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        assert retry_archive(database, client, chat_id, round_id, "role_update").round.archive_step == "complete"
    finally:
        client.close()
    # The role in scope sees it as its plan, after the time span and before the task; nothing else is added.
    role = prompts["乙"][1]
    assert role.index("<time_span>") < role.index("<plan>\n乙去图书馆\n</plan>") < role.index("<instruction>")
    assert "<plan>" not in prompts["乙_system"][1] and "图书馆" not in prompts["乙_system"][1]
    # Out of scope: the other role and the main timeline never see it; the arbiter sees it in that role's block.
    assert "图书馆" not in prompts["甲"][0] + prompts["甲_system"][0] + prompts["world"][0]
    arbiter = prompts["arbiter"][0]
    assert "<action>\n乙写作业\n</action>\n<plan>\n乙去图书馆\n</plan>\n</role>" in arbiter
    assert arbiter.count("<plan>") == 1 and "图书馆" not in prompts["arbiter_system"][0]
    with database.read() as session:
        assert Repository(session).archive_parts(round_id) == {}


@pytest.mark.parametrize("text, roles", [("乙去图书馆", []), ("  ", ["乙"])])
def test_instruction_without_text_or_roles_reaches_no_engine_model(database, world_chat, text, roles):
    prompts = {}
    confirm(database, world_chat[0], engine_handler(prompts), instruction=text, instruction_roles=roles)
    assert not any("<plan>" in text for texts in prompts.values() for text in texts)


def test_instruction_for_an_unknown_role_saves_nothing(database, world_chat):
    calls = []
    with pytest.raises(ConflictError, match="丙"):
        confirm(database, world_chat[0], lambda request: calls.append(request),
                instruction="丙出场", instruction_roles=["乙", "丙"])
    with database.read() as session:
        assert calls == [] and Repository(session).latest_round(world_chat[0]) is None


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


def history(database, chat_id, count, date="2026-10-19", jia_absent=()):
    """`count` archived rounds: 甲 present except in `jia_absent`, 乙 absent; each absent role with an action."""
    with database.transaction() as session:
        repo = ArchiveRepository(session)
        for number in range(1, count + 1):
            record = repo.create_round(chat_id, f"输入{number}", f"<content>第{number}轮正文</content>")
            jia = number not in jia_absent
            repo.save_state(record.id, state(f"08:0{number}", date, present={"甲": jia, "乙": False}, 甲={}, 乙={}),
                            actions={"乙": f"乙第{number}轮的事"} | ({} if jia else {"甲": f"甲第{number}轮的事"}))
            repo.save_summary(record.id, f"摘要{number}")
            repo.save_decision(record.id)
        return record.id


def test_each_role_remembers_its_own_track(database, world_chat):
    chat_id, _ = world_chat
    previous = history(database, chat_id, 2)
    prompts = {}
    confirm(database, chat_id, engine_handler(prompts), previous)
    assert "第1轮正文" in prompts["甲"][0] and "第2轮正文" in prompts["甲"][0] and "乙第1轮的事" not in prompts["甲"][0]
    assert "第1轮正文" not in prompts["乙"][0] and "乙第1轮的事\n乙第2轮的事" in prompts["乙"][0]
    assert "<recent_memories>\n摘要1\n摘要2\n</recent_memories>" in prompts["world"][0]


def test_episode_gives_each_role_absent_from_it_its_own(database, world_chat):
    chat_id, _ = world_chat
    previous = history(database, chat_id, 5)
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, new_day=True), previous)
    assert progress.round.archive_step == "complete" and progress.episode is not None
    # 甲 was present throughout, so the world episode is its own; 乙 gets one from its actions.
    assert len(prompts["role_episode"]) == 1
    assert "<action>\n乙第1轮的事\n</action>\n<action>\n乙第2轮的事\n</action>" in prompts["role_episode"][0]
    with database.read() as session:
        rows = [(row.role, row.episode_id, row.title, row.summary) for row in session.query(RoleEpisode)]
    assert rows == [("乙", progress.episode.id, "乙的日子", "2026-10-19\n乙独自过了几天。")]

    async def scenario(client):
        world = (await client.get(f"/api/chats/{chat_id}/memory")).json()
        own = (await client.get(f"/api/chats/{chat_id}/memory?role=乙")).json()
        assert [item["kind"] for item in world["items"]] == ["summary"] + ["round"] * 5
        assert [(item["kind"], item.get("round_no")) for item in own["items"]] == [("action", n) for n in range(1, 7)]
        assert (await client.get(f"/api/chats/{chat_id}/memory?role=丙")).status_code == 404
    run_api(database, scenario)


@pytest.mark.parametrize("limit", [2, 3])
def test_off_screen_episode_past_the_raw_action_limit(database, world_chat, limit):
    chat_id, _ = world_chat
    with database.transaction() as session:
        chat = Repository(session).get(Chat, chat_id)
        chat.recent_rounds, chat.min_summaries, chat.raw_action_limit = 0, 0, limit
    previous = history(database, chat_id, 5, jia_absent=(2, 3, 4))
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, new_day=True), previous)
    assert progress.round.archive_step == "complete"
    offscreen = [prompt for prompt in prompts["role_episode"] if "<scene>" not in prompt and "甲" in prompt]
    with database.read() as session:
        rows = sorted((row.role, row.kind, row.summary) for row in session.query(RoleEpisode))
        roles = MemoryService(Repository(session)).materials(chat_id).role_memories
    if limit == 3:
        # Three actions are within the limit: no off-screen episode, writing reads them as they are.
        assert offscreen == [] and [row[:2] for row in rows] == [("乙", "own"), ("甲", "own")]
        assert roles[0].name == "甲" and roles[0].memory == "甲第2轮的事\n甲第3轮的事\n甲第4轮的事"
        return
    # Only 甲's actions, dated by their spans; 乙, absent throughout, needs none.
    assert offscreen == ["<memories>\n" + "\n".join(f"<action>\n甲第{n}轮的事\n</action>" for n in (2, 3, 4))
                         + "\n</memories>\n\n<instruction>\n把 <memories> 写成甲的一个事件的记忆，并为它起标题。\n</instruction>"]
    assert [row[:2] for row in rows] == [("乙", "own"), ("甲", "offscreen"), ("甲", "own")]
    assert rows[1][2] == "2026-10-19\n乙独自过了几天。"
    # Writing: 甲's off-screen episode; 乙's own episode, then its action in round 6. 甲 is present in round 6.
    assert [role.name for role in roles] == ["甲", "乙"]
    assert roles[0].memory == "2026-10-19\n【乙的日子】\n乙独自过了几天。"
    assert roles[1].memory.startswith("2026-10-19\n【乙的日子】\n乙独自过了几天。\n") and "在家写作业" in roles[1].memory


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


def test_roster_entry_roles_and_role_rules_are_checked(database):
    async def scenario(client):
        state_value = {"世界": WORLD, "甲": {}}
        base = {"name": "世界卡", "scenes": [{"name": "开场", "initial_state": state_value}]}
        assert (await client.post("/api/characters", json=base | {"roles": ["世界"]})).status_code == 422
        assert (await client.post("/api/characters", json=base | {"roles": ["甲", "甲"]})).status_code == 422
        unknown = base | {"roles": ["甲"], "definitions": [{"content": "x", "role": "乙"}]}
        assert (await client.post("/api/characters", json=unknown)).status_code == 422
        rules = base | {"roles": ["甲"], "role_rules": {"乙": {"reference": "x"}}}
        assert (await client.post("/api/characters", json=rules)).status_code == 422
        missing = base | {"roles": ["甲", "乙"]}
        assert (await client.post("/api/characters", json=missing)).status_code == 422
        created = await client.post("/api/characters", json=base | {
            "roles": ["甲"], "definitions": [{"content": "x", "role": "甲"}], "role_rules": {"甲": {"reference": "r"}}})
        assert created.status_code == 201, created.text
        assert created.json()["role_rules"] == {"甲": {"reference": "r", "update_rules": ""}}
        path = f"/api/characters/{created.json()['id']}"
        assert (await client.patch(path, json={"roles": []})).status_code == 409
        assert (await client.patch(path, json={"role_rules": {"乙": {}}})).status_code == 409
        definitions = f"{path}/definitions"
        assert (await client.post(definitions, json={"content": "y", "role": "乙"})).status_code == 409
        assert (await client.post(definitions, json={"content": "y", "role": "甲"})).status_code == 201
        identity = await client.post("/api/user-identities", json={"name": "我", "definitions": [{"content": "x", "role": "甲"}]})
        assert identity.status_code == 422
        chat = await client.post("/api/chats", json={"title": "聊天", "character_id": created.json()["id"],
                                                      "user_identity_id": (await client.post("/api/user-identities", json={"name": "我"})).json()["id"]})
        assert chat.status_code == 201, chat.text
        latest = chat.json()["latest_state"]["content"]
        assert latest["甲"] == {} and latest["世界"]["在场"] == {"甲": False}
        assert chat.json()["character"]["roles"] == ["甲"]
    run_api(database, scenario)


# Automatic retries: an engine answer counts only once it is accepted

def with_retries(database, count):
    with database.transaction() as session:
        session.scalar(select(User)).model_retries = count


def test_main_timeline_that_keeps_the_time_is_retried(database, world_chat):
    chat_id, _ = world_chat
    with_retries(database, 1)
    prompts = {}
    assert confirm(database, chat_id, engine_handler(prompts, keep_time=1)).round.archive_step == "complete"
    assert len(prompts["world"]) == 2


def test_main_timeline_that_leaves_a_role_pending_is_retried(database, world_chat):
    chat_id, _ = world_chat
    with_retries(database, 1)
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, undecided=1))
    assert progress.state.content["世界"]["在场"] == {"甲": True, "乙": False} and len(prompts["world"]) == 2
    with pytest.raises(ArchiveExecutionError) as caught:
        confirm(database, chat_id, engine_handler({}, undecided=2), previous=progress.round.id)
    assert "世界.在场.乙 仍为待定" in caught.value.progress.round.archive_error


def test_main_timeline_that_never_moves_time_on_fails_its_step(database, world_chat):
    with pytest.raises(ArchiveExecutionError) as caught:
        confirm(database, world_chat[0], engine_handler({}, keep_time=1))
    progress = caught.value.progress
    assert progress.round.archive_step == "world_update"
    assert "世界时间必须晚于上一状态（2026-10-19 08:00 → 2026-10-19 08:00）" in progress.round.archive_error


def test_arbiter_answer_the_final_checks_reject_is_retried(database, world_chat):
    chat_id, character_id = world_chat
    with database.transaction() as session:
        session.get(Character, character_id).state_script = (
            "def process(state, previous, history):\n"
            "    if state['甲'].get('心情') == '坏':\n"
            "        raise ValueError('心情不能是坏')\n"
            "    return state\n")
    with_retries(database, 1)
    prompts = {}
    progress = confirm(database, chat_id, engine_handler(prompts, bad_mood=1))
    assert progress.round.archive_step == "complete" and progress.state.content["甲"]["心情"] == "平静"
    assert len(prompts["arbiter"]) == 2 and len(prompts["world"]) == 1


# Re-archive: the latest completed round, all of it

def redo(database, chat_id, round_id, handler):
    client = ModelClient(transport=httpx.MockTransport(handler))
    try:
        return redo_archive(database, client, chat_id, round_id)
    finally:
        client.close()


def saved_results(database, round_id):
    with database.read() as session:
        return ArchiveRepository(session).archived_results(round_id).model_dump()


def test_redo_archives_the_round_again_with_its_instruction(database, world_chat):
    chat_id, _ = world_chat
    round_id = confirm(database, chat_id, engine_handler({}), instruction="乙去图书馆", instruction_roles=["乙"]).round.id
    prompts = {}
    progress = redo(database, chat_id, round_id, engine_handler(prompts, time="10:00"))
    assert progress.round.archive_step == "complete" and progress.state.content["世界"]["时间"] == "10:00"
    assert "<plan>\n乙去图书馆\n</plan>" in prompts["乙"][0] and "<plan>" not in prompts["甲"][0]
    with database.read() as session:
        assert [row.summary for row in session.scalars(select(RoleAction))] == ["2026-10-19 08:00—10:00\n在家写作业"]
        assert len(session.scalars(select(StateSnapshot).where(StateSnapshot.round_id == round_id)).all()) == 1
        assert Repository(session).archive_parts(round_id) == {}


def test_failed_redo_puts_back_what_the_round_had(database, world_chat):
    chat_id, _ = world_chat
    round_id = confirm(database, chat_id, engine_handler({}, new_day=True), history(database, chat_id, 5)).round.id
    before = saved_results(database, round_id)
    assert before["episode"]["role_episodes"] == {"乙": ("乙的日子", "2026-10-19\n乙独自过了几天。")}
    working = engine_handler({}, new_day=True, time="10:00")

    def failing_episode(request):
        if "<rounds>" in json.loads(request.content)["contents"][0]["parts"][0]["text"]:
            return text_response("不是 JSON")
        return working(request)

    with pytest.raises(ArchiveExecutionError) as caught:
        redo(database, chat_id, round_id, failing_episode)
    progress = caught.value.progress
    assert progress.round.archive_step == "complete" and progress.round.archive_error is None
    assert progress.state.content["世界"]["时间"] == "09:00" and progress.episode is not None
    assert saved_results(database, round_id) == before


def test_only_the_latest_completed_round_is_archived_again(database, world_chat):
    chat_id, _ = world_chat
    first = history(database, chat_id, 1)
    calls = []
    with pytest.raises(ArchiveExecutionError) as caught:
        confirm(database, chat_id, engine_handler({}, fail_role="乙"), first)
    pending = caught.value.progress.round.id
    for round_id in (first, pending):
        with pytest.raises(ConflictError, match="只能重新归档已完成的最新回合"):
            redo(database, chat_id, round_id, lambda request: calls.append(request))
    assert calls == []
