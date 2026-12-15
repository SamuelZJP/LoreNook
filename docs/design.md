# LoreNook Design

The concepts, rules and reasons behind the code. For *how* something is implemented, read the code; this covers what the code can't easily tell you.

## Concepts

| Concept | Meaning |
| --- | --- |
| Chat | One conversation between a user identity and a character. Owns its rounds, state and memory. |
| World card (Character) / User identity | The world being played (stored as a character; a classic character card is a world card with one main role) and the user's persona. Each has a name, avatar, an optional 3:4 portrait (the cover on cards and pages), description and definitions. |
| Main role | A person on a world card simulated by its own isolated model. Its name is a top-level state key. |
| Role memory | A main role's own memory, on the world memory's track: the world's round where it was present, its own action where it was absent. Writing gets its time away. |
| Definition | A setting entry (incl. worldbook-style lore) owned by a world card or identity. On a world card it belongs to one main role or to the whole world. Optionally a Jinja2 template. |
| Scene | One of a character's openings: a First Message plus initial-state overrides. A chat is created from exactly one scene. |
| First Message | The selected scene's opening text, shown as entry 0 and always passed to the preset. |
| Round | One user input plus one user-approved AI output. |
| State | A JSON snapshot at the end of a round: time, place, character attributes, any variables. |
| State script (状态脚本) | Optional character Python that runs on each generated state with the states before it, and can change or reject it. |
| Round summary | Factual memory of one round, as short as its information allows. |
| Episode | Title + memory of a continuous range of rounds. |
| Memory recall | A per-request judgment that expands relevant old memories in place before writing. |
| Writing preset | JavaScript that builds the model request and parses/validates the response. |
| World engine | The state steps of archiving: main timeline → every main role at once → arbiter. |
| Archiving | The steps that run after the user confirms a round: world engine → round summary → episode → role episodes. |
| Image workflow | A ComfyUI workflow with placeholders for what LoreNook provides. |
| Cast | The people on a character card who can be drawn, each with an appearance and optional reference image. |
| Image item | One kind of image a chat draws per round: a name, a granularity (the whole scene, or each present role) and a workflow. |
| Main characters | Who a whole-scene image centers on, chosen from the cast and the user identity. |
| Status bar | Character-authored HTML at the foot of a reply, drawn from the state that round ended in. |
| Character card file | A character exported as one `.lorenook` file, importable as a new library character. |
| User | A built-in account (administrator or user). There is no sign-up; users are created on the command line. |
| Demo link | A one-time link that gives a visitor a temporary copy of a template account for a limited time. |
| Chat template (聊天配置) | Named starting values for a new chat's parameters: presets, model bindings, memory settings and each feature's settings. One may be the default. |

**Chats are fully independent.** Creating a chat copies the selected character (with only the selected scene), identity, definitions, presets and model configs into chat-owned records with new IDs. Editing a library resource never changes an existing chat. Library records have `chat_id = NULL`.

**Users are fully separate.** Every chat, library resource, template and uploaded image belongs to one user, and nobody sees or reaches another user's data, administrators included. Each user brings their own model and ComfyUI addresses.

**Chat templates only prefill the new-chat form.** They never set the character, identity or scene, and creation still goes through the same request. They store library IDs as plain references, so a deleted preset or model is dropped (with a notice) when the template is used. Each optional feature stores its own entry under `features.<name>` and is the only code that reads it; the backend checks only that it is a JSON object.

## Round lifecycle

1. User sends input. Memory recall decides the memory layout if it is on. Enabled definitions are rendered against the latest state, memory is rendered, the preset builds a request, the writing model is called **once** (retried on failure, see Model calls), and the preset parses the response.
2. The result is shown as an unconfirmed **candidate**. It lives only in browser memory — not in the database. The user can edit the AI output (full raw text, tags included) or regenerate (optionally after editing the input). The edited text is what gets saved and archived.
3. On confirm, the round text is saved and archiving runs:

```text
world_update → role_update → arbitration → round_summary → episode_decision → episode_summary → role_episode → complete
     └─ no main roles ──────→ round_summary                         └─ not needed → complete   └─ none needed → complete
```

- Each step's result and the `archive_step` transition commit together. Model calls never hold a DB transaction.
- A failed step records `archive_error` and stops. Retry resumes at that step; earlier results are kept, nothing is duplicated.
- **The next round is blocked until the current archive is complete.**
- After completion, only the latest round's summary, state and the episode it created can be edited from the chat UI. Edits don't trigger recomputation.
- **Re-archive**: the latest completed round can be archived again, all of it, from the world engine, with the temporary instruction it was confirmed with. What it saved is set aside and put back if a step fails, so the round is complete again and the error is shown; a server restart mid-way loses it, and continuing finishes with new results.

Archive modules are built-in Python, not presets. They read only the `<content>` body of the AI output; user input is supplied separately.

### World engine

The writing model only performs the main timeline. The state is the world, and the engine moves it on. Each step keeps its result (`archive_parts`) until the round's state is saved, so a retry repeats only what failed. Every answer must finish normally and have each required tag exactly once and closed. An answer counts only once it is read, applied and checked, all within the model call, so any rejection is retried like a failed call (see Model calls); the step that saves the round's state adds its final checks there too. Nothing need change, except that the main timeline's time is always later than before: the story flows by a minute at least. Operations outside a model's scope are skipped. Its prompts are in `modules/world/prompts.py`.

**Main timeline** (`world`): sees the world entries, the user's entries, the reference and update rules, the latest 3 round summaries, every non-role variable, and the round. It writes everything outside the roles' objects, the user's field and `世界.在场` included. It writes a short `<Analysis>` before its patch; the engine ignores it. `世界.在场` says, for each role, whether it appeared in the round and interacted directly with the user's scene, a phone call or message included; being mentioned or remembered does not count, nor time passed over without being written. It is decided afresh every round: the main timeline sees every role as `待定`, must set each to true or false, and states each verdict in its `<Analysis>`; one left `待定` is rejected. It is the only thing role memory is decided by.

**Roles** (`role`, all at once): each role model is that role and is never told it is in a story. It sees the world entries and its own entries (rendered against the state with itself present: a role is always present to itself, so entries trimmed for writing while it is absent stay whole), its own reference and update rules (`role_rules`), its own memory, its own object, and the time span from the state before the round to the main timeline's new time. A present role also sees the round. An absent role first writes `<Action>`: what it did during the time span, as one memory, with intentions towards people in the main timeline written as plans. Then any role writes a patch inside its own object, which has no system fields.

**Arbiter** (`arbiter`): only finds conflicts and fixes them, so it gets little context: the round, the state outside the roles after the main timeline, the time span, and each role's own entries (rendered as for the role), its reference, its object and an absent role's action. Its fixes must fit the role's entries. It handles two kinds: a role's result interfering with the main timeline, and roles contradicting each other. The main timeline is fact; it fixes only the roles, as little as possible, by patching their objects and rewriting absent roles' actions. It writes a short `<Analysis>` first; the engine ignores it. Then the saved state goes through Schema, the world and role contracts, and the state script. The state and the actions, each with its time span as header, are saved together.

A world card without main roles runs only the main timeline and saves after it.

**Temporary instruction**: one text with a scope of writing and any main roles. Writing gets it with each generation; the roles get it with the confirmation, as it stands then, kept with the round for the engine alone. A role in scope sees it as its `<plan>`, with no other rule; the arbiter sees the same `<plan>` in each such role's block. The main timeline never sees it: the round already carries whatever writing made of it.

### State script

A character may carry a Python `state_script` defining `process(state, previous, history)`. It runs on the round's final state, after the last engine step:

```text
final patch → Schema + world + roles → process → Schema + world + roles → save
```

- `state` is the new state, `previous` the state before this round (the initial state for round 1). `history` is the latest N earlier snapshots, oldest first and ending with `previous`, as `{round_no, state}` with the initial state as 0. N is the character's `state_script_history` (0–100, default 0).
- It returns the state to save. Raising fails the step with its message; retry reruns the whole step, model call included.
- It runs only on generated updates: not on initial states, chat-UI edits or data management. Saving a character only checks that it defines `process`.
- Like the Schema it is ordinary unsandboxed Python, copied into chats with the card. Example: `backend/modules/state/examples/script.py`.

### Round summary

Input: current input, AI body, the updated state, recent round summaries. Output: the body only; the code puts `日期—时间—地点` from the round's `世界` above it.

### Episode decision (no model call)

- Candidates are uncovered rounds, chronologically, excluding the latest round.
- Fewer than 5 candidates → no episode.
- Otherwise compare `世界.日期` of the last two candidates. Same date → no episode. Different (forward or backward) → episode covers all candidates up to, not including, the last one.
- Episodes always start at the earliest uncovered round. Invalid dates fail the step.

### Episode summary

Input: the range's round summaries, inputs and AI bodies, the last round's state; First Message for the first episode; the previous episode's last round as a bridge (not re-covered). Output: JSON with `title` (≤ 20 chars) and `summary`. The code puts the first and last dates (one if equal) and each place in order above the summary. Coverage advances only once the episode is saved; retries reuse the saved range.

### Role episodes

A role present in every round of the new episode shares it. Each role absent in at least one gets its own episode over the same range (`role_episode`, all at once, with the `episode_summary` model), written from its units there, in order: round summaries where it was present (`<scene>`), its actions where it was absent (`<action>`). It keeps the episode summary's principles, judged by what the role would later get wrong rather than the story, and names the role like everyone else. The code puts the first and last dates above it, no places, since those are the main timeline's. Results are kept one by one until all are saved, so a retry asks only the ones that failed.

A role also present in the episode and absent from more of its rounds than the chat's raw action limit (`raw_action_limit`, default 2) gets an **off-screen episode** in the same step, for writing: the same prompt given only its actions, dated by their time spans. A role absent throughout needs none, since its own episode is exactly that. The limit only decides what archiving writes; it is never applied to past episodes.

### Summary rules (both)

- No length target or minimum: a summary keeps every thread of the plot and drops whatever later writing doesn't need. An empty answer fails.
- Narration's "我" and "你" mean the user; summaries name everyone and never use the first or second person.
- Rules sit in the system prompt; the user prompt is the material, then the task.

## State

State is free-form JSON, but top-level `世界` is required:

```json
{
  "世界": {"日期": "2024-11-14", "星期": "星期四", "时间": "17:53", "地点": "校门外"},
  "江清月": {"年龄": 16, "姿势": "坐在车后座"}
}
```

- Each main role has a top-level object, which belongs wholly to it. `世界.在场` holds one bool per role; missing ones are filled with `false`, and unknown names are an error. A main role missing from a state is an error. A Schema that models `世界` must allow `在场`.
- `日期` strict `YYYY-MM-DD` and a real date; `星期` is 星期一…星期六 or 星期日; `时间` strict `HH:mm`, 00:00–23:59; `地点` any string. No trimming or guessing; weekday isn't cross-checked against date.
- **These Chinese keys are part of the contract** — episode decisions read `世界.日期`. Don't translate them.
- `characters.state_schema` is Python source exporting a Pydantic model named `Schema`. Its validators check and correct every state. Example: `backend/modules/state/examples/basic.py`.
- **Initial state** = the selected scene's `initial_state` (a partial JSON object, e.g. `{"世界": {"地点": "教室"}}`) run through the Schema, which fills defaults, then the world contract. With an empty Schema the override is the whole state.
- A library character has at least one scene; a chat-owned character has exactly one. Saving scenes or the Schema validates every scene's initial state, so a Schema edit can't silently break another scene. Editing a chat copy's scene doesn't recompute its existing state.
- Generated states and chat-UI edits go through Schema + world contract. Data management writes check only the world contract (no Schema execution).
- Templates read state with `state["世界"]["时间"]`.

### State display

The chat's state panel is drawn from the state plus the JSON Schema exported from the chat's `Schema`, so no character needs display code:

- **Scene line** on top from `世界`, the same for every character.
- **One card per other top-level object** (usually a person); other top-level values go in a final 其他 card.
- **Display hints**, optional, in the field's `json_schema_extra={"display": ...}`: `bar` (number, with `max`, default 100), `tags` (list of strings), `group` (object as a collapsible group), `hidden`. Pydantic `title`/`description` become the label and tooltip.
- **Fallback by value type** when there is no hint: number and string as text, boolean as a dot, list of scalars as tags, object as a group, empty values hidden.
- **原始数据** at the bottom keeps the JSON editor; editing happens there.

On wide screens the panel sits on the right; on phones it is a bottom sheet opened from the scene line.

## Visual design

"Ink and paper, by candlelight": a cabin corner lit by a candle. Calm, reading first.

- **Floating islands.** The app shell is a warm wood-toned ground; sidebar, reading area and side panel are rounded cards on it with small gaps, not full-height columns split by rules.
- **One accent, candle amber** (`#A85C14` light, `#E8A04A` dark), used for the send action, the current selection and dialogue marks only. Everything else is ink and paper neutrals. Dark mode (walnut ground, candlelit paper text) is the primary look.
- **Reading column** ~720px, serif body, dialogue marked by a thin left rule instead of a box.
- **Tokens only.** Colors, font sizes, spacing and radii come from `frontend/src/styles/tokens.css`; components don't write raw values. Dark values are defined once.
- **Avatars** use the image, falling back to the first character of the name.

## Memory assembly

History uses three representations, oldest to newest: **episodes → round summaries → full rounds**. Each archived round appears in exactly one.

The first two are `<memory>`, the distant and earlier past, assembled by the backend. The full rounds are `recent_rounds`, separate from it. Everything is decided first as plain numbers and only then rendered:

```text
sources (validated records) → layout (episode and round numbers, no text) → render (text)
```

```python
MemoryLayout(memory=[episode [1, 2], summary [9, 10, …, 15]], recent_rounds=[16, 17, 18, 19, 20])
```

With `T` archived rounds, `X` = chat's `recent_rounds`, `Y` = `min_summaries`:

- The latest `min(T, X)` rounds are always full.
- Everything older starts as round summaries.
- Saved episodes then replace summaries, oldest first, **stopping before an episode would leave fewer than `Y` summaries**. Never skip an episode to use a later one.

Example: T=20, X=5, Y=6, episodes A(1–4) B(5–8) C(9–12) → A, B, summaries 9–15, full 16–20. C would leave only 3 summaries, so it waits.

Episode coverage (for decisions) and episode use (in context) are independent: a saved episode may not be in the prompt yet.

### Role memory

Every round, each main role has exactly one unit: the world's round where it was present, its own action where it was absent. Its episodes share the world's ranges, so **a role's layout is the world layout**; only the items differ:

| Layout item | Present | Absent |
| --- | --- | --- |
| full round / summary n | the world's | its action n |
| episode e | the world's, if present throughout | otherwise its own episode e |

An action has a header with the role's time span and no place. Rounds archived before role memory existed may have no action; they are left out, and an episode without a role episode shows the role's units one by one. The memory panel can show each role's.

**Writing gets each role's time away**, the part of its memory the world's lacks, so a role coming back has lived what it did and its plans can reach the main timeline. Full role memory would repeat the world's: a role absent from one round of an episode would bring a near copy of it. So writing gets, on the same layout (recall included), only:

| Layout item | Role's item for writing |
| --- | --- |
| full round / summary n | its action n, where absent |
| episode e, present throughout | nothing |
| episode e, absent throughout | its own episode e |
| episode e, both | its off-screen episode e, or else its actions there |

Each role's text goes to the preset under its name, tagged by the preset as that role's alone. The role models stay isolated: they never see the world's rounds they were absent from.

## Memory recall

Before writing, a model can expand parts of `<memory>` **in place**, like a clear stretch surfacing from a river of memory. An episode expands into its round summaries; a summary expands into its complete round. Nothing moves, each round still appears exactly once, and `recent_rounds` is never affected.

```python
memory=[episode [1, 2, 3], summary [15, 16, 17]]
memory=[episode [1], summary [4], round [5], summary [6], episode [3], summary [15], round [16], summary [17]]
```

- **Recall basis**: the latest D complete rounds (recall depth, per chat) plus the latest input. A complete round is a `日期—时间—地点` header taken from the state the round ended in, then `<用户名>` holding the input and `<plot>` holding the story body, separated by blank lines. An empty location or input is left out. This is also how an expanded round appears in memory, with a blank line before and after it.
- **Two passes**, each judging one kind only. Pass 1 judges episodes and returns the IDs to expand. Pass 2 judges summaries: the original ones plus those just expanded. A pass with no candidates makes no call.
- **Criterion**: memories that may be relevant to the plot's development. Summaries are judged far more strictly than episodes.
- **Hard limits** per pass, default 2 episodes and 5 summaries. Each is stated in that pass's prompt, then enforced by keeping the first IDs the model returned, so the prompt asks for most important first. A limit of 0 skips the pass.
- **The temporary instruction outranks every judging rule**: memories it refers to are chosen unconditionally at both passes and listed first. The hard limits still apply.
- **Per request.** `POST /recall` returns the layout and the panel updates; `POST /writing` takes the layout. Nothing is saved, and archiving never sees it. Regenerating reuses the layout unless the input or instruction changed. A layout that no longer fits the history is a conflict.
- **Failure** stops before writing and offers retry or writing without recall. IDs the model made up are skipped.
- **Off** unless the chat's switch is on and it has a recall model. Off is the default.

It is a separate feature: `backend/recall/` and `frontend/src/features/recall/`. The core only accepts an optional layout for a request and a generic step before writing.

## Definitions

- Ordered entries with `enabled`, `has_template`, `is_variable`, `content`. Exactly one of `character_id` / `user_identity_id` is set.
- A variable entry (`is_variable`) takes over the state YAML: in writing materials the enabled variable entries, rendered, the character's then the identity's, each by order, joined by `\n`, become `state_yaml`; with none it is the whole state as YAML. They are left out of `character_definitions` / `user_definitions` and of the world engine's entries.
- Templates use Jinja2 (`ImmutableSandboxedEnvironment` + `StrictUndefined`). Any failing template fails the send before the model is called.
- Rendered text is used for that request only; the stored definition is never overwritten.
- `{{user}}` / `{{char}}` (case-insensitive, inner spaces allowed) become the chat's identity and character names before any preset or archive prompt sees them. Applies to all definitions (plain text by literal replacement, templates as variables `user` / `char`), First Message, state reference info and update rules. Character text must use these instead of a hard-coded user name, since one character can be paired with any identity.

## Writing presets

JavaScript executed by QuickJS, fresh context per call, no network/filesystem/DB, synchronous only. Limits: 0.5 s CPU, 32 MiB memory, 512 KiB stack, 2 M chars in/out.

```javascript
function build(materials) { return {api_type: 'google_generate_content', body: {...}}; }
function parse(response)  { return 'full AI output text'; }  // throw Error to fail
```

`materials`: `character_name`, `user_identity_name`, `character_definitions`, `user_definitions`, `variable_definitions`, `first_message`, `memory`, `recent_rounds`, `role_memories`, `user_input`, `state`, `state_yaml`.

- `memory` is finished text with no tags, empty when there is nothing older than the recent rounds. An episode with a title shows `【标题】` on the line after its date and location. It may contain expanded rounds. The preset defines the `<memory>` tags and placement; it never assembles memory itself.
- `recent_rounds` is a list of `{id, round_no, user_input, ai_output}`, so the preset can build whatever structure it wants from them.
- `role_memories` is a list of `{name, memory}`: each main role's time away (see Role memory), in roster order, finished text with no tags; a role without one is left out.

- `user_input` ends with a `<instruction>` block when the user adds a temporary instruction with writing in its scope. It is plot guidance for that one request: absent from history and summaries; main roles in its scope get it at archiving (see World engine). The composer clears it and its scope after each confirmed round unless the user turns on keep, which holds both as they were at confirmation for later rounds in the same chat.
- The preset decides roles, message layout, whether to send First Message, and which stored tags to resend. The stored AI output keeps all its tags.
- A custom `<think>` tag is ordinary text, unrelated to a model's native thinking output.
- Example: `backend/modules/presets/examples/google_tool.js` — forces a `game_content(content)` tool call to carry the output, requires `<content>` and a report tag, and includes First Message until `memory` is non-empty.

## Model calls

- Supported `api_type`: `google_generate_content`, `deepseek_chat_completions`. The preset's `api_type` must match the config exactly; requests are never converted.
- `base_url` is the API root including version (e.g. `https://generativelanguage.googleapis.com/v1beta`).
- Config `default_parameters` are merged recursively into the request; explicit preset values win (including `false`, `0`, `""`, `null`); arrays replace whole.
- Config `timeout_seconds` (10–1800, default 300) is how long a call may go without receiving data. Without streaming that caps the wait for the whole response.
- **Retries** are an account setting (`model_retries`, 0–10, default 3), the same for every call. A failed call is tried again after a second: timeouts, network errors, 408, 429, 5xx, provider error objects, invalid JSON, and a response the caller cannot read or accept (no normal finish, empty text, a preset parse failure, an engine answer that fails its checks). Configuration errors, other 4xx and oversized responses are not. Only the last error reaches the user, noted with the retry count.
- Config `streaming` (default off) receives the response as server-sent events, for gateways that cut off a request with no data for too long. The switch owns DeepSeek's `stream` and Google's `streamGenerateContent?alt=sse`; chunks are joined into the non-streaming response shape, so presets and parsers don't change. The browser still gets one complete response.
- Each chat binds a config to each purpose: `writing`, `world`, `role`, `arbiter`, `round_summary`, `episode_summary` (role episodes too). Purposes may share a config.
- `LORENOOK_LLM_RECORDING_DIRECTORY` (optional) records full requests/responses. Off by default; records contain chat content. The HTTP client ignores `HTTP(S)_PROXY`.

## Illustrations

Optional illustrations per archived round: LoreNook sends the round's context and reference images to a local ComfyUI, the workflow turns them into images, the chat shows them. Only locally deployed ComfyUI is supported.

LoreNook decides when to illustrate, who each image is of, and what context it gets, and states what happened. What an image shows is the workflow's business: LoreNook doesn't write image prompts; enhancement, image reverse-inference and external model calls belong to ComfyUI nodes.

It is a separate feature: `backend/illustrations/` and `frontend/src/features/illustrations/`. The feature depends on the core, never the reverse. The core connects to it only through the list in `backend/features.py` and the generic hooks in `shared/hooks.py` (round archived, chat created, chat deleted). The feature registers its own tables with data management. On the frontend, core views place a few of its components and otherwise know nothing about it. It keeps its own tables and endpoints; chat responses don't include it.

### Image items

A chat's **image items** are an ordered list; a chat without any has illustrations off. Each has:

- **Name**, free, e.g. 全景图, 手部特写.
- **Granularity**: `scene` (one image of the whole round) or `per_role` (one image per main role present in the round, `世界.在场`, in roster order; the user's persona is not one). A card without main roles gets no per-role images.
- **Trigger**: `every_round`, `scene_change` or `manual`. `scene_change` fires when `世界.地点` or `世界.日期` differs from the previous round's state (the initial state for round 1), or when the item has no image yet. Pausing an item means setting it to `manual`.
- **Image workflow**: one of the chat's workflows, which also gives the size. A workflow an item uses can't be deleted.

An image's **slot** is (round, item, role; no role for `scene`). Deleting an item keeps its images, under the name they had, but they can't be redrawn. The new-chat form edits the same list from library workflows; a chat template carries it, and each workflow it names is imported once.

### Image workflows

An image workflow is a library resource (imported into chats as a copy) holding a ComfyUI **API-format** workflow, the ComfyUI address and the image size.

- **Placeholders** go in any workflow string, and anything else is rejected. A string that is exactly one placeholder takes the raw value (a seed stays an integer); otherwise it's text substitution.
  - `{{prompt}}` (required) is the rendered context below.
  - `{{images}}` (optional) is the uploaded reference images as a JSON array inside a string, `[]` when there are none. A real array would be read by ComfyUI as a node link.
  - `{{seed}}`, `{{width}}`, `{{height}}` are numbers.
- **The prompt** has a fixed format with no instructions, since those live in the workflow: `## 用户输入`, `## 剧情内容`, `## 状态信息`, `## 人物外貌`, `## 中心人物`, then a closing line asking for the prompt text. Character definitions aren't included. `## 状态信息` leaves out every `年龄` key at any depth, since an age number skews how old the image model draws a character.
- **人物外貌** lists main characters first, then everyone else. Each entry is `<名字>…</名字>` with `参考图：图 N` if an image was sent, then the appearance. Someone with neither is left out.
- **A per-role image's context is narrowed to its role**: the story text stays whole, so the workflow can find the moment, but `## 状态信息` holds only `世界` (without `在场`) and the role's own object, and `## 人物外貌`, `## 中心人物` and `{{images}}` hold only the role. Its appearance and reference image come from the cast member of the same name; without one it has only its name, and the settings warn.
- **Size**: the workflow's width and height fields reserve the plate's space, so a workflow should take its size from `{{width}}` and `{{height}}` rather than fix its own. The editor warns otherwise.
- **Prompt enhancement nodes** should take `{{seed}}`: ComfyUI caches a node whose inputs didn't change, so regenerating would reuse the same prompt.

### Cast and main characters

- A **cast** (画像人物) belongs to a character card: name, appearance, optional reference image. A multi-protagonist card lists each protagonist; the card's own name isn't a person. A user identity has one appearance and optional reference image. Both are copied into chats with their owner.
- **Main characters** apply to `scene` items only. They decide who `## 中心人物` names and whose reference images come first. With no choice and a cast, `## 中心人物` holds a fixed line asking the workflow to pick them from the story; a card without a cast is its own default. A chat's manual choice overrides the default, and one attempt can override both when regenerating.
- **More than two is allowed and warned about**: models usually do best with one or two. A main character with neither appearance nor reference image is also warned about.
- **Reference images**: a `scene` image's `{{images}}` carries everyone's, not just the main characters', because the workflow decides who appears. Up to 8 are sent, and people sharing a file share a number. A missing image is not an error, and a workflow without `{{images}}` gets none.

### Uploads

Avatars and reference images are uploaded through `/api/media` (PNG, JPEG, WebP; validated by content; up to 16 MB) and stored under `LORENOOK_MEDIA_DIRECTORY` (default `data/media`). Files are named by content hash, so copies in chats share one file; files nothing points at are left in place. Avatars may still be plain URLs. This is core, since avatars don't depend on illustrations.

### Jobs

- After an archive completes, every item whose trigger fires queues its images: one for `scene`, one per present role for `per_role`, in item order.
- A job is one image. Jobs run in a single in-process queue (`pending → rendering → ready | failed`). **It never blocks the next round** and never shows as an archive error. One active job per slot. Jobs don't survive a restart; unfinished ones are marked failed at startup.
- **One request draws one image**: a slot, given as item and role. The round's drawable slots (items × present roles) are listed for the UI, which requests each missing one when asked for a whole item or for everything.
- **Live progress.** While rendering, the backend reads ComfyUI's WebSocket (current node, sampler steps) and streams each running job's state to the open chat as server-sent events. Progress is in memory only and purely informative: the outcome always comes from ComfyUI's history, so without a socket a job still finishes, just without the bar. The stream is open only while a job runs, and a slow list refetch covers a stream that can't get through.
- Redrawing adds a new attempt to that slot only; earlier attempts are kept and the newest is shown. A per-role slot keeps its role even if a re-archive changed who was present.
- Generated files live under `LORENOOK_IMAGE_DIRECTORY` (default `data/images`), one folder per chat, removed with the chat.

### Display

- **Inline plate.** A round's images share one plate at the head of its reading page, framed like a book plate, above the round's scene line. The plate shows one selected image, by default the first slot that isn't hidden; space is reserved at its workflow's aspect ratio, and a portrait image narrows the plate rather than being cropped.
- **Strip.** With more than one slot (or more items to draw), a strip above the image, so it stays put when a taller image is picked, groups the round's slots by item, a per-role slot labelled with its role; each shows whether it is drawing, failed or hidden, and selecting one shows it above. Its `+` draws an item, or everything, the round doesn't have yet. When every slot is hidden, the plate is a thin line that brings them back.
- **Full-screen scene view.** Clicking a plate opens it full-screen with the caption (item, role) and round summary; the chat's visible images are browsed in order of round, item, role, with a strip of them below, a gap between rounds.
- **Ambient backdrop** (preference: off / subtle / strong, default off): the latest round's first ready `scene` image (any image if none), blurred and dimmed, behind the chat column. Always off on phones.
- Per-image actions apply to the selected image: full screen, redraw, change main characters (`scene` only), view prompt, hide. On touch screens they fold into one toggle so they don't cover the image.

## Reading a round

A reply's reading page is, top to bottom: the illustrations (if any), the **scene line**, the body, the status bar (if any), then the round's buttons.

- **Scene line**: `日期 · 时间 · 地点` from `世界` of the state the round ended in, sent as the round's `scene`. Never parsed from the summary, so it doesn't depend on how the model wrote the header. Absent until the world engine has saved the round's state.
- **Height cap** (browser preference, % of the chat area, default 100, can be off): past it, only the body scrolls, so the illustration and status bar stay in view. The body keeps a few lines at least, so a tall illustration can push a reply past the cap.

## Status bar

A character may carry status bar code: one HTML document, copied into chats with the card and editable there. It renders in a frame sandboxed without same-origin, and its CSP blocks requests and form posts, so the code can draw but can't reach LoreNook. It may load scripts (e.g. Vue from a CDN).

- `lorenook.onData(cb)` delivers `{state, round_no, character, identity, theme}`, where `state` is the full state that round ended in. The app's theme variables are set on the frame's root.
- **Public theme variables** are a contract with authors and keep their names: `--page-bg`, `--page-text`, `--page-muted`, `--page-em`, `--page-border`, `--page-rule`, `--text`, `--text-muted`, `--border`, `--accent`, `--danger`, `--warn`, `--font-reading`, `--reading-size`. Other app tokens may change freely.
- The frame is transparent and inherits the reading font, so a bar reads as part of the page.
- **Which rounds**: the newest round that has a state always shows its bar; earlier rounds open theirs on demand, to keep the number of frames small.
- **Per-chat switch**, on by default, only offered when the chat's character has code.

It is a separate feature: `backend/status_bar/` and `frontend/src/features/status_bar/`.

## Character card files

A `.lorenook` file is a zip holding `card.json` and the images it refers to under `media/`:

```json
{
  "format": "lorenook.character",
  "character": {"id": "…", "name": "…", "avatar": "media/<hash>.png", "scenes": [{"name": "默认", "initial_state": {}}], "…": "…"},
  "features": {"illustrations": {"cast": [{"name": "…", "appearance": "…", "reference_image": "media/<hash>.webp"}]},
               "status_bar": {"code": "…"}}
}
```

- **`character` mirrors `CharacterCreate`** plus the character's `id`, without other IDs or `order` fields: list order is the order. It carries `roles`, `role_rules` and each definition's `role`. Uploaded images become package paths; outside avatar URLs stay as they are.
- **`features.<name>` belongs to that feature**, which registers how to export and import it. The core checks only that each is an object. Sections no installed feature reads are skipped, and the import says so.
- **No version.** A wrong `format` is refused. The format changes in place, breaking freely: cards from an older LoreNook may not import.
- **Export** works for a library character (all scenes) and a chat's copy (its one scene). It writes what is saved.
- **Import always creates a new library character** with a new `id`, returned in the response; the card's `id` is ignored. Names may repeat. Every image is checked by content and stored by hash. A missing or invalid image, or invalid feature data, fails the whole import.
- **Code is dropped unless the user keeps it.** `state_schema` and `state_script` are unsandboxed Python, so the import first shows whether the card has them. Kept code runs at import as on any save. Dropping the Schema skips the scene checks, since scenes usually rely on its defaults; creating a chat still checks the scene.
- Limits: 64 MB per file, 256 entries, 16 MB for `card.json` and for each image. Entries outside `card.json` and `media/` are ignored.

## Data management

`/api/admin/data` (administrators only) reads and batch-edits every business table of every user, including history. A batch commits or rolls back as a whole, guarded by a read revision against stale writes. Final consistency is checked (references, continuous round numbers, complete archive results, gap-free non-overlapping episode coverage, a role's actions only in saved rounds it was absent from, its episodes only over episodes it was absent somewhere in, and off-screen ones only where it was also present). No models, Schemas, templates or presets run.

The UI (聊天数据) is scoped by owner: one chat at a time (its history plus its copied resources; definitions belong to their owner's chat), or 资源库原始数据 for rows with `chat_id = NULL`. Pending changes stay global, so one batch can span scopes. 资源库 remains the normal editor for library resources.

Imported episodes may have `created_by_round_id = NULL`; they work normally for memory and coverage.

## Accounts and ownership

- **Sign-in.** A server-side session in an HttpOnly, Secure, SameSite=Lax cookie, valid 30 days and extended while used. Changing a password or disabling a user ends their sessions. Failed sign-ins make that username (and the visitor's public address, when known) wait, longer each time. Writes from another origin are refused.
- **Every route needs sign-in** except the public home data, health, sign-in and sign-out. The check is application-wide, so a new route is protected without opting in.
- **Ownership lives in the storage session.** Owned tables carry `owner_id`; every statement on them is filtered to the current user and new rows take the current user as owner. Other tables are reached through an owned parent: an ID in the path (chat, character, preset…) must belong to the user, and queries under a chat also filter by that chat. Code that touches owned rows without a scope fails rather than seeing everything.
- **Uploaded images** are stored once by content hash; `media_files` records who may read each. A card export packs only images its user may read.
- **Administrators** additionally get data management (all users' rows, raw) and illustrations, whose renders run on the server's own ComfyUI. Demo accounts get illustrations too (see Demo links). New rows created in data management belong to the acting administrator.
- **Character Python** (state Schema and script) is for administrators only; see Security.
- **Model addresses.** A user's model request may only reach public addresses: the host is resolved, every address must be public, and the connection is pinned to the checked one. Administrators may use private addresses.

## Demo links

A separate feature (`backend/demo/`, `frontend/src/features/demo/`) for showing LoreNook to someone without an account.

- **A link** (`/try/<token>`) is made on the command line with a note, a duration (default 60 minutes), a writing allowance (40) and a drawing allowance (20). Only its hash is stored. Unopened, it stops working after 7 days.
- **Opening it shows one button.** The link is redeemed by that click, never by loading the page, so link previews in chat apps cannot start it. The first click starts the demo; later clicks while it runs, on any device, sign in to the same account with the same end time and allowances. The link is bound to that account, so forwarding it costs nothing extra.
- **Redeeming** creates a `demo` account and copies the template account (`LORENOOK_DEMO_TEMPLATE`) into it: every row it owns and every row that references those, through the table metadata, so features' tables come along without being listed. IDs get new values and every reference to them follows, in columns and inside JSON. Illustrations of copied chats keep pointing at the template's image files. The visitor is signed in until the demo ends, then lands in the newest copied chat.
- **A demo account plays, it doesn't configure.** It reads everything it owns, but a write is refused unless its route is on the feature's allowed list: chats, writing, archiving, state, episodes, recall and illustrations. Models, presets, workflows, characters, identities and uploads stay as the template made them. A new route is refused until listed.
- **Allowances** are spent per writing request and per requested drawing, before the request runs. Automatic drawing follows archived rounds, so the writing allowance bounds it.
- **The end.** A demo session is never extended. At the end every request answers 401; within minutes the account is disabled and signed out; 24 hours later its rows are deleted, along with its chats' image folders. The user row stays, disabled.
- The template's model must be at a public address: demo accounts are not administrators, so the model address rule applies to them.

## Security

State Schemas and state scripts execute arbitrary Python on the server, so only administrators may save them, preview them, or keep them when importing a card; other users' characters have none, and their scenes must give the whole `世界`. The admin API can reveal every user's model API keys.

## Out of scope

Saving candidates across reloads, streaming, self-service sign-up (demo links aside), speech generation, regenerating the text of an already-archived round.
