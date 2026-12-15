from sqlalchemy import select

from backend.illustrations.errors import IllustrationError
from backend.illustrations.models import (
    CastMember, ChatIllustrationSettings, IdentityAppearance, Illustration, ImageItem, ImageWorkflow,
)
from backend.illustrations.schemas import (
    FOCUS_CHAR, FOCUS_USER, AppearanceInput, CastMemberInput, CastMemberRead, FocusOption, FocusOptions,
    IllustrationPatch, IllustrationRead, IllustrationSettings, IllustrationSetup, ImageItemInput, ImageItemRead,
    ImageWorkflowCreate, ImageWorkflowPatch, ImageWorkflowRead, Subject,
)
from backend.modules.media import MEDIA_NAME
from backend.repository.models import Character, Chat, UserIdentity
from backend.repository.queries import Repository
from backend.shared.errors import ConflictError


def _check_image(name: str | None) -> str | None:
    if name is not None and not MEDIA_NAME.fullmatch(name):
        raise IllustrationError("参考图必须是通过上传得到的图片")
    return name


class ImageWorkflowService:
    def __init__(self, repository: Repository, chat_id: str | None = None):
        self.repository = repository
        self.chat_id = chat_id
        if chat_id is not None:
            repository.get(Chat, chat_id)

    def list(self) -> list[ImageWorkflowRead]:
        return [ImageWorkflowRead.model_validate(record) for record in self.repository.list_owned(ImageWorkflow, self.chat_id)]

    def read(self, workflow_id: str) -> ImageWorkflowRead:
        return ImageWorkflowRead.model_validate(self.repository.get_owned(ImageWorkflow, workflow_id, self.chat_id))

    def create(self, payload: ImageWorkflowCreate) -> ImageWorkflowRead:
        return ImageWorkflowRead.model_validate(self.repository.add(ImageWorkflow(chat_id=self.chat_id, **payload.model_dump())))

    def update(self, workflow_id: str, payload: ImageWorkflowPatch) -> ImageWorkflowRead:
        record = self.repository.get_owned(ImageWorkflow, workflow_id, self.chat_id)
        for name, value in payload.model_dump(exclude_unset=True).items():
            setattr(record, name, value)
        self.repository.session.flush()
        return ImageWorkflowRead.model_validate(record)

    def delete(self, workflow_id: str) -> None:
        record = self.repository.get_owned(ImageWorkflow, workflow_id, self.chat_id)
        if self.chat_id is not None and any(item.image_workflow_id == workflow_id
                                            for item in IllustrationService(self.repository).items(self.chat_id)):
            raise ConflictError("请先在插图设置中删除使用该工作流的图项，或为它们换一个工作流")
        self.repository.delete(record)

    def import_source(self, source_id: str) -> ImageWorkflowRead:
        source = self.repository.get_owned(ImageWorkflow, source_id, None)
        return ImageWorkflowRead.model_validate(self.repository.add(ImageWorkflow(
            chat_id=self.chat_id, name=source.name, base_url=source.base_url, workflow=source.workflow,
            width=source.width, height=source.height,
        )))


class CastService:
    def __init__(self, repository: Repository):
        self.repository = repository

    def _members(self, character_id: str) -> list[CastMember]:
        return list(self.repository.session.scalars(select(CastMember).where(CastMember.character_id == character_id)
                                                    .order_by(CastMember.order, CastMember.id)))

    def members(self, character_id: str) -> list[CastMemberRead]:
        return [CastMemberRead.model_validate(record) for record in self._members(character_id)]

    def replace(self, character_id: str, members: list[CastMemberInput]) -> list[CastMemberRead]:
        existing = {record.id: record for record in self._members(character_id)}
        kept = {item.id for item in members if item.id is not None}
        if kept - set(existing):
            raise ConflictError("画像人物已变化，请刷新后再保存")
        for record_id, record in existing.items():
            if record_id not in kept:
                self.repository.delete(record)
        for order, item in enumerate(members):
            values = {"order": order, "name": item.name, "appearance": item.appearance,
                      "reference_image": _check_image(item.reference_image)}
            if item.id is None:
                self.repository.add(CastMember(character_id=character_id, **values))
            else:
                for name, value in values.items():
                    setattr(existing[item.id], name, value)
        self.repository.session.flush()
        return self.members(character_id)

    def appearance(self, identity_id: str) -> AppearanceInput:
        record = self.repository.session.get(IdentityAppearance, identity_id)
        return AppearanceInput.model_validate(record) if record is not None else AppearanceInput()

    def set_appearance(self, identity_id: str, payload: AppearanceInput) -> AppearanceInput:
        _check_image(payload.reference_image)
        record = self.repository.session.get(IdentityAppearance, identity_id)
        if record is None:
            record = self.repository.add(IdentityAppearance(user_identity_id=identity_id))
        record.appearance, record.reference_image = payload.appearance, payload.reference_image
        self.repository.session.flush()
        return self.appearance(identity_id)

    def copy_for_chat(self, session, chat_id: str, payload) -> None:
        """Chat-created hook: a chat gets its own copy, like the rest of the character card."""
        character_id = self.repository.owner_id(chat_id, Character)
        identity_id = self.repository.owner_id(chat_id, UserIdentity)
        for member in self._members(payload.character_id):
            self.repository.add(CastMember(character_id=character_id, order=member.order, name=member.name,
                                           appearance=member.appearance, reference_image=member.reference_image))
        source = session.get(IdentityAppearance, payload.user_identity_id)
        if source is not None:
            self.repository.add(IdentityAppearance(user_identity_id=identity_id, appearance=source.appearance,
                                                   reference_image=source.reference_image))

    def _subjects(self, chat_id: str) -> tuple[list[Subject], Subject, Subject]:
        """(cast, the character card itself, the user's persona)"""
        character = self.repository.get(Character, self.repository.owner_id(chat_id, Character))
        identity = self.repository.get(UserIdentity, self.repository.owner_id(chat_id, UserIdentity))
        cast = [Subject(id=m.id, name=m.name, appearance=m.appearance, reference_image=m.reference_image)
                for m in self._members(character.id)]
        look = self.appearance(identity.id)
        return (cast, Subject(id=FOCUS_CHAR, name=character.name),
                Subject(id=FOCUS_USER, name=identity.name, appearance=look.appearance, reference_image=look.reference_image))

    def focus_options(self, chat_id: str) -> FocusOptions:
        cast, char, user = self._subjects(chat_id)
        # A multi-protagonist card's name is not a person, so it is only offered without a cast.
        people = [*(cast or [char]), user]

        def option(p: Subject) -> FocusOption:
            return FocusOption(id=p.id, name=p.name, has_reference=p.reference_image is not None,
                               has_appearance=bool(p.appearance.strip()))
        roles = [self.role_subject(chat_id, name) for name in self.roles(chat_id)]
        return FocusOptions(options=[option(p) for p in people], default=[] if cast else [char.id],
                            roles=[option(p) for p in roles])

    def roles(self, chat_id: str) -> list[str]:
        """The card's main roles, in roster order."""
        return list(self.repository.get(Character, self.repository.owner_id(chat_id, Character)).roles)

    def role_subject(self, chat_id: str, role: str) -> Subject:
        """A main role as a per_role image draws it: the cast member of the same name, or only its name."""
        cast, _, _ = self._subjects(chat_id)
        return next((p for p in cast if p.name == role), Subject(id=f"role:{role}", name=role))

    def resolve_focus(self, chat_id: str, requested: list[str]) -> tuple[list[Subject], list[Subject]]:
        """(main characters, everyone else). Choices that no longer exist are dropped.

        Without a choice, a cast leaves the main characters to the workflow; a card without one is its own.
        """
        cast, char, user = self._subjects(chat_id)
        people = {p.id: p for p in [*(cast or [char]), user]}
        focus = [people[i] for i in dict.fromkeys(requested) if i in people] or ([] if cast else [char])
        chosen = {p.id for p in focus}
        return focus, [p for p in people.values() if p.id not in chosen]


class IllustrationService:
    def __init__(self, repository: Repository):
        self.repository = repository

    def settings(self, chat_id: str) -> IllustrationSettings:
        record = self.repository.session.get(ChatIllustrationSettings, chat_id)
        return IllustrationSettings.model_validate(record) if record is not None else IllustrationSettings()

    def read_settings(self, chat_id: str) -> IllustrationSettings:
        self.repository.get(Chat, chat_id)
        return self.settings(chat_id)

    def replace_settings(self, chat_id: str, payload: IllustrationSettings) -> IllustrationSettings:
        self.repository.get(Chat, chat_id)
        record = self.repository.session.get(ChatIllustrationSettings, chat_id)
        if record is None:
            record = self.repository.add(ChatIllustrationSettings(chat_id=chat_id))
        for name, value in payload.model_dump().items():
            setattr(record, name, value)
        self.repository.session.flush()
        return self.settings(chat_id)

    def _items(self, chat_id: str) -> list[ImageItem]:
        return list(self.repository.session.scalars(select(ImageItem).where(ImageItem.chat_id == chat_id)
                                                    .order_by(ImageItem.order, ImageItem.id)))

    def items(self, chat_id: str) -> list[ImageItemRead]:
        self.repository.get(Chat, chat_id)
        return [ImageItemRead.model_validate(record) for record in self._items(chat_id)]

    def replace_items(self, chat_id: str, items: list[ImageItemInput]) -> list[ImageItemRead]:
        """The whole list in order. An item left out is deleted; its images stay, under the name they had."""
        self.repository.get(Chat, chat_id)
        existing = {record.id: record for record in self._items(chat_id)}
        kept = {item.id for item in items if item.id is not None}
        if kept - set(existing):
            raise ConflictError("图项已变化，请刷新后再保存")
        for item in items:
            self.repository.get_owned(ImageWorkflow, item.image_workflow_id, chat_id)
        for record_id, record in existing.items():
            if record_id not in kept:
                self.repository.delete(record)
        for order, item in enumerate(items):
            values = {"order": order, **item.model_dump(exclude={"id"})}
            if item.id is None:
                self.repository.add(ImageItem(chat_id=chat_id, **values))
            else:
                for name, value in values.items():
                    setattr(existing[item.id], name, value)
        self.repository.session.flush()
        return self.items(chat_id)

    def setup(self, chat_id: str, payload: IllustrationSetup) -> list[ImageItemRead]:
        workflows = ImageWorkflowService(self.repository, chat_id)
        copies = {source: workflows.import_source(source).id
                  for source in dict.fromkeys(item.image_workflow_id for item in payload.items)}
        return self.replace_items(chat_id, [ImageItemInput(**item.model_dump(exclude={"image_workflow_id"}),
                                                           image_workflow_id=copies[item.image_workflow_id])
                                            for item in payload.items])

    def list(self, chat_id: str) -> list[IllustrationRead]:
        self.repository.get(Chat, chat_id)
        records = self.repository.session.scalars(select(Illustration).where(Illustration.chat_id == chat_id)
                                                  .order_by(Illustration.created_at, Illustration.id))
        return [IllustrationRead.model_validate(record) for record in records]

    def update(self, chat_id: str, illustration_id: str, payload: IllustrationPatch) -> IllustrationRead:
        record = self.repository.get_owned(Illustration, illustration_id, chat_id)
        for name, value in payload.model_dump(exclude_unset=True).items():
            setattr(record, name, value)
        self.repository.session.flush()
        return IllustrationRead.model_validate(record)
