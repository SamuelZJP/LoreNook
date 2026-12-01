"""Episode memory prompts: the world's, and a role's own over the same range. Both share one set of keep-or-drop
principles, judged from the story's or the role's side. The rules sit in the system prompt; the user prompt
carries the material and closes with the task. The dates (and places) line is added by code, so the model writes
only the title and body."""

import re

import yaml

from backend.shared.content import extract_content
from backend.shared.summary_header import round_header

PRINCIPLES = """<principles>
记忆记下发生了什么，而不是复述原文。
判断标准只有一个：{{criterion}}会就保留，不会就舍弃。
- 通常要保留：行动及其结果；人物的经历、处境与关系的变化；承诺、约定与计划（写明尚未实现）；线索；事件之间的因果。
- 通常要舍弃：描写、气氛、动作过程、措辞，以及只在当下有意义的细节，如物品的来历、场所的样子。
- 一段对话写成它的作用——谁向谁透露、询问、提议、承诺了什么；不逐句转述。
- 不写某事没有发生，如“尚未回答”。
例：
转述：她说这件外套是去年在杭州买的，当时打折，颜色也衬她。
归纳：（与后续无关，舍弃）
转述：他说自己最近总是半夜醒来，醒来就看手机上的时间，然后再也睡不着。
归纳：他坦白近来夜里常醒、难再入睡。
长度只由信息量决定。
区分已经发生的事实与猜测；不加评价、解读、推测或总结。
</principles>"""

SYSTEM = """<role>
你是互动小说的记忆记录者。你把若干连续回合写成一个事件的记忆，供之后的写作与回忆使用。
</role>

{{principles}}

<perspective>
{{user}}是用户扮演的人物。原文旁白与{{user}}的输入中，“我”“你”都指{{user}}；对白中的人称按说话人理解。
记忆一律以名字称呼人物，不使用第一、第二人称。
</perspective>

<scope>
只写 <rounds> 范围内的事件。<previous_round> 属于上一事件，只用于衔接，不复述；范围末尾若已开启下一事件，不写入本事件。
</scope>

<output_format>
只输出一个 JSON 对象：{"title": "标题", "summary": "记忆正文"}
- title：不超过 20 字，点出事件最关键的情节或冲突。
- summary：一段话。不以日期、时间、地点开头，系统会自动添加。
不输出 JSON 以外的内容或代码围栏。
</output_format>"""

PROMPT = """<state>
{{state}}
</state>
{{previous}}
<rounds>
{{rounds}}
</rounds>

<instruction>
把 <rounds> 写成一个事件的记忆，并为它起标题。<state> 是最后一个回合结束时的世界状态，只用于理解；每个回合的 <memory> 是它已有的回合记忆。
</instruction>"""


def _fill(template: str, **values: str) -> str:
    # Replace only template placeholders, never placeholders inside supplied text.
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], template)


def render_system(user_name: str) -> str:
    principles = _fill(PRINCIPLES, criterion="忘掉这件事，后续剧情会写错或接不上吗？")
    return _fill(SYSTEM, user=user_name, principles=principles)


def _round_text(user_name: str, user_input: str, ai_output: str) -> str:
    user_input = user_input.strip()
    parts = [f"<{user_name}>\n{user_input}\n</{user_name}>"] if user_input else []
    return "\n\n".join([*parts, f"<plot>\n{extract_content(ai_output).strip()}\n</plot>"])


def render_prompt(context) -> str:
    user = context.user_name
    rounds = []
    if context.first_message:
        first = extract_content(context.first_message) if "<content>" in context.first_message else context.first_message
        rounds.append(f"<opening>\n{first.strip()}\n</opening>")
    for record in context.rounds:
        rounds.append(
            f'<round number="{record.round_no}" end="{round_header(record.state)}">\n'
            f"<memory>\n{record.summary.strip()}\n</memory>\n\n"
            f"{_round_text(user, record.user_input, record.ai_output)}\n</round>"
        )
    previous = ""
    if context.bridge is not None:
        bridge = context.bridge
        previous = (f"\n<previous_round>\n<memory>\n{bridge.summary.strip()}\n</memory>\n\n"
                    f"{_round_text(user, bridge.user_input, bridge.ai_output)}\n</previous_round>\n")
    return _fill(
        PROMPT, state=yaml.safe_dump(context.rounds[-1].state, allow_unicode=True, sort_keys=False).strip(),
        previous=previous, rounds="\n\n".join(rounds),
    )


ROLE_SYSTEM = """<role>
你是互动小说的记忆记录者。你把{{name}}在一段时间里的经历写成一个事件的记忆，供{{name}}之后回忆。
</role>

<material>
<memories> 按时间顺序排列。<scene> 是{{name}}在场时发生的事；<action> 是{{name}}不在场时自己做的事，省略的主语都是{{name}}。
</material>

{{principles}}

<perspective>
记忆一律以名字称呼人物，{{name}}也不例外，不使用第一、第二人称。
</perspective>

<output_format>
只输出一个 JSON 对象：{"title": "标题", "summary": "记忆正文"}
- title：不超过 20 字，点出{{name}}在这段时间里最关键的经历。
- summary：一段话。不以日期、时间开头，系统会自动添加。
不输出 JSON 以外的内容或代码围栏。
</output_format>"""

ROLE_PROMPT = """<memories>
{{memories}}
</memories>

<instruction>
把 <memories> 写成{{name}}的一个事件的记忆，并为它起标题。
</instruction>"""


def render_role_system(name: str) -> str:
    principles = _fill(PRINCIPLES, criterion=f"忘掉这件事，{name}之后会想错、做错或接不上吗？")
    return _fill(ROLE_SYSTEM, name=name, principles=principles)


def render_role_prompt(context) -> str:
    """Each unit in its tag, header included: `<scene>` where the role was present, `<action>` where absent."""
    memories = "\n".join(f"<{unit.kind}>\n{unit.text.strip()}\n</{unit.kind}>" for unit in context.units)
    return _fill(ROLE_PROMPT, memories=memories, name=context.role)
