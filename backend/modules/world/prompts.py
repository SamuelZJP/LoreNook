"""TEMPORARY prompts for the three engine models: just enough to run the pipeline.

They will be rewritten after the engine is done; the previous state-update prompt is kept in `prompt-backup/`.
Each prompt is plain tagged sections, rendered last from data the engine already decided.
"""

import re

WORLD_SYSTEM = "你是世界引擎的主时空模型。"
WORLD_PROMPT = """<world_entries>
{{world_entries}}
</world_entries>

<user_entries>
{{user_entries}}
</user_entries>

<reference>
{{reference}}
</reference>

<state>
{{state}}
</state>

<main_scene>
{{scene}}
</main_scene>

<update_rules>
{{update_rules}}
</update_rules>

<instruction>
根据 <main_scene> 把 <state> 更新到本轮结束时。主要角色：{{roles}}。
你负责除主要角色以外的全部变量，以及每个主要角色的“在场”（与主时空产生互动即为在场）。
</instruction>

<output_format>
<JSONPatch>JSON Patch 数组，仅用 add、replace、remove</JSONPatch>
</output_format>"""

ROLE_SYSTEM = "你是世界中的一个角色。"
ROLE_PROMPT = """<world_entries>
{{world_entries}}
</world_entries>

<role_identity name="{{name}}">
{{role_entries}}
</role_identity>

<role_state>
{{role_state}}
</role_state>

<memory>
{{memory}}
</memory>

<time_span>{{time_span}}</time_span>
{{scene}}
<instruction>
你就是{{name}}。根据你所知道的一切，更新你自己的变量。
{{tasks}}
</instruction>

<output_format>
{{output_format}}
</output_format>"""

ARBITER_SYSTEM = "你是世界引擎的裁决者。"
ARBITER_PROMPT = """<world_entries>
{{world_entries}}
</world_entries>

<main_scene>
{{scene}}
</main_scene>

<previous_state>
{{previous}}
</previous_state>

<candidate_state>
{{candidate}}
</candidate_state>

<role_actions>
{{actions}}
</role_actions>

<instruction>
<candidate_state> 由多个模型分别更新而成。只修正其中互相矛盾的事实，不新增情节，不改动没有冲突的变量。没有冲突时输出空数组。
</instruction>

<output_format>
<JSONPatch>JSON Patch 数组，仅用 add、replace、remove</JSONPatch>
</output_format>"""


def render(template: str, **values: str) -> str:
    # Replace only template placeholders, never placeholders inside supplied text.
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], template).strip()
