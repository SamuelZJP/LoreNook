from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, JsonValue, field_validator

from backend.illustrations.placeholders import validate_workflow
from backend.schemas.common import Contract, Name, PatchContract
from backend.schemas.models import validate_base_url

ItemGranularity = Literal["scene", "per_role"]
ItemTrigger = Literal["every_round", "scene_change", "manual"]
IllustrationStatus = Literal["pending", "rendering", "ready", "failed"]
ACTIVE_STATUSES = ("pending", "rendering")
ImageSize = Annotated[int, Field(ge=64, le=8192)]
# A main character is a cast member id, or one of these two.
FOCUS_CHAR, FOCUS_USER = "char", "user"


class ImageWorkflowCreate(Contract):
    name: Name
    base_url: str
    workflow: dict[str, JsonValue]
    width: ImageSize = 1344
    height: ImageSize = 768

    @field_validator("base_url")
    @classmethod
    def check_url(cls, value):
        return validate_base_url(value)

    @field_validator("workflow")
    @classmethod
    def check_workflow(cls, value):
        return validate_workflow(value)


class ImageWorkflowPatch(PatchContract):
    name: Name | None = None
    base_url: str | None = None
    workflow: dict[str, JsonValue] | None = None
    width: ImageSize | None = None
    height: ImageSize | None = None

    @field_validator("base_url")
    @classmethod
    def check_url(cls, value):
        return validate_base_url(value) if value is not None else value

    @field_validator("workflow")
    @classmethod
    def check_workflow(cls, value):
        return validate_workflow(value) if value is not None else value


class ImageWorkflowRead(Contract):
    id: str
    chat_id: str | None
    name: str
    base_url: str
    workflow: dict[str, JsonValue]
    width: int
    height: int
    created_at: datetime


class ImageWorkflowImport(Contract):
    source_id: str


class IllustrationSettings(Contract):
    # Main characters of scene items; empty means the default. More than two is allowed, the UI warns.
    focus: list[str] = Field(default_factory=list)


class ImageItemInput(Contract):
    # Present for an existing item, so its images stay with it across edits.
    id: str | None = None
    name: Name
    granularity: ItemGranularity = "scene"
    trigger: ItemTrigger = "manual"
    image_workflow_id: str


class ImageItemRead(Contract):
    id: str
    name: str
    granularity: ItemGranularity
    trigger: ItemTrigger
    image_workflow_id: str


class ImageItemsReplace(Contract):
    items: list[ImageItemInput]


class ImageItemSetup(Contract):
    name: Name
    granularity: ItemGranularity = "scene"
    trigger: ItemTrigger = "manual"
    # A library workflow; each one named is copied into the chat once.
    image_workflow_id: str


class IllustrationSetup(Contract):
    """Image items for a new chat, made from library workflows."""
    items: list[ImageItemSetup] = Field(default_factory=list)


class CastMemberInput(Contract):
    # Present for an existing member, so choices that point at it survive edits.
    id: str | None = None
    name: Name
    appearance: str = ""
    reference_image: str | None = None


class CastMemberRead(Contract):
    id: str
    name: str
    appearance: str
    reference_image: str | None


class CastReplace(Contract):
    members: list[CastMemberInput]


class AppearanceInput(Contract):
    appearance: str = ""
    reference_image: str | None = None


class FocusOption(Contract):
    id: str
    name: str
    has_reference: bool
    has_appearance: bool


class FocusOptions(Contract):
    """Everyone who can be a main character in this chat, and who is the current default (empty: decided from the story).

    `roles` are the card's main roles as per_role items draw them: by the cast member of the same name, if any."""
    options: list[FocusOption]
    default: list[str]
    roles: list[FocusOption] = Field(default_factory=list)


class IllustrationRequest(Contract):
    """One image: a slot of the round."""
    item_id: str
    # The main role, for a per_role item only.
    role: str = ""
    # Main characters for this attempt only, scene items only; absent means the chat's choice.
    focus: list[str] | None = None


class IllustrationSlot(Contract):
    """What a round can draw now: every scene item, and every per_role item once for each present role."""
    item_id: str
    item_name: str
    granularity: ItemGranularity
    role: str


class IllustrationRead(Contract):
    id: str
    chat_id: str
    round_id: str
    item_id: str | None
    item_name: str
    role: str
    status: IllustrationStatus
    seed: int
    focus: list[dict[str, JsonValue]]
    prompt: dict[str, JsonValue] | None
    error: str | None
    media_type: str | None
    width: int
    height: int
    hidden: bool
    created_at: datetime


class IllustrationProgress(Contract):
    """A running job's live state. Kept in memory only, never in the database."""
    status: IllustrationStatus
    queued: bool = False
    node: str | None = None
    value: int | None = None
    max: int | None = None


class IllustrationPatch(PatchContract):
    hidden: bool | None = None


class IllustrationPrompt(Contract):
    item_name: str
    role: str
    image_workflow_id: str
    focus: list[str]
    prompt: str
    # Media names, in the order the prompt numbers them.
    images: list[str]


class Subject(Contract):
    id: str
    name: str
    appearance: str = ""
    reference_image: str | None = None


class IllustrationContext(Contract):
    """Everything one generation reads, captured in a single database read; a per_role image's already narrowed."""
    item_name: str
    role: str
    user_input: str
    ai_output: str
    state: dict[str, JsonValue]
    focus: list[Subject]
    others: list[Subject]
    image_workflow_id: str
    base_url: str
    workflow: dict[str, JsonValue]
    width: int
    height: int
