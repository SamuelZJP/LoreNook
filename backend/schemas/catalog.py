from datetime import datetime
from typing import Annotated

from pydantic import Field, JsonValue, model_validator

from backend.schemas.common import Contract, Name, NonnegativeInt, PatchContract, StateScriptHistory


def check_roster(names: list[str]) -> list[str]:
    """Main role names. Raises ValueError."""
    for name in names:
        if not name.strip() or name != name.strip():
            raise ValueError("主要角色名不能为空，且首尾不能有空白")
        if name == "世界":
            raise ValueError("「世界」不能作为主要角色名")
    if len(set(names)) != len(names):
        raise ValueError("主要角色名不能重复")
    return names


def check_rule_roles(roles: list[str], rule_roles) -> None:
    """Role rules exist only for listed roles. Raises ValueError."""
    unknown = sorted(set(rule_roles) - set(roles))
    if unknown:
        raise ValueError(f"角色状态规则的角色不在主要角色表中：{'、'.join(unknown)}")


class RoleRules(Contract):
    """One role's own state reference and update rules, read by that role's model only."""
    reference: str = ""
    update_rules: str = ""


def check_entry_roles(roles: list[str], entry_roles) -> None:
    """Every entry belongs to the world (None) or to a listed role. Raises ValueError."""
    unknown = sorted({role for role in entry_roles if role is not None and role not in roles})
    if unknown:
        raise ValueError(f"词条归属的角色不在主要角色表中：{'、'.join(unknown)}")


class DefinitionInput(Contract):
    order: NonnegativeInt = 0
    enabled: bool = True
    has_template: bool = False
    # Replaces the state YAML in writing materials; see DefinitionRenderer.resolve.
    is_variable: bool = False
    content: str
    # On a world card: the role this entry belongs to, or None for the whole world. Always None on an identity.
    role: str | None = None


class DefinitionRead(DefinitionInput):
    id: str
    character_id: str | None
    user_identity_id: str | None


class IdentityCreate(Contract):
    name: Name
    avatar: str | None = None
    portrait: str | None = None
    description: str = ""
    definitions: list[DefinitionInput] = Field(default_factory=list)

    def entry_roles(self) -> list[str]:
        return []

    @model_validator(mode="after")
    def check_entries(self):
        check_entry_roles(self.entry_roles(), [item.role for item in self.definitions])
        return self


class IdentityPatch(PatchContract):
    nullable_fields = frozenset({"avatar", "portrait"})
    name: Name | None = None
    avatar: str | None = None
    portrait: str | None = None
    description: str | None = None
    definitions: list[DefinitionInput] | None = None


class IdentityRead(IdentityCreate):
    id: str
    chat_id: str | None
    created_at: datetime
    definitions: list[DefinitionRead]


class SceneInput(Contract):
    order: NonnegativeInt = 0
    name: Name
    description: str = ""
    first_message: str = ""
    # Partial state; the character's Schema fills defaults and validates the result.
    initial_state: dict[str, JsonValue] = Field(default_factory=dict)


class SceneRead(SceneInput):
    id: str
    character_id: str


Scenes = Annotated[list[SceneInput], Field(min_length=1)]


class CharacterCreate(IdentityCreate):
    scenes: Scenes = Field(default_factory=lambda: [SceneInput(name="默认")])
    state_schema: str = ""
    state_reference: str = ""
    state_update_rules: str = ""
    state_script: str = ""
    state_script_history: StateScriptHistory = 0
    # Main roles; each is a top-level state key. Empty keeps the engine to the main timeline alone.
    roles: list[str] = Field(default_factory=list)
    # Each role's own state reference and update rules; `state_reference`/`state_update_rules` are the world's.
    role_rules: dict[str, RoleRules] = Field(default_factory=dict)

    def entry_roles(self) -> list[str]:
        return check_roster(self.roles)

    @model_validator(mode="after")
    def check_role_rules(self):
        check_rule_roles(self.roles, self.role_rules)
        return self


class CharacterPatch(IdentityPatch):
    scenes: Scenes | None = None
    state_schema: str | None = None
    state_reference: str | None = None
    state_update_rules: str | None = None
    state_script: str | None = None
    state_script_history: StateScriptHistory | None = None
    roles: list[str] | None = None
    role_rules: dict[str, RoleRules] | None = None


class CharacterRead(CharacterCreate):
    id: str
    chat_id: str | None
    created_at: datetime
    definitions: list[DefinitionRead]
    scenes: list[SceneRead]


class InitialStatePreview(Contract):
    state_schema: str = ""
    initial_state: dict[str, JsonValue] = Field(default_factory=dict)
