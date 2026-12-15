"""Illustration jobs: prompt text and reference images → ComfyUI → file. Runs after archiving and never touches archive progress."""

from concurrent.futures import Executor, ThreadPoolExecutor
import contextvars
import json
import logging
import secrets

from sqlalchemy import inspect, select, update

from backend.illustrations.comfyui import ComfyUIClient, RenderProgress
from backend.illustrations.errors import IllustrationError
from backend.illustrations.models import Illustration, ImageItem, ImageWorkflow
from backend.illustrations.placeholders import fill_workflow, uses_images, validate_workflow
from backend.illustrations.progress import ProgressBoard
from backend.illustrations.prompt import reference_images, render_prompt
from backend.illustrations.schemas import (
    ACTIVE_STATUSES, IllustrationContext, IllustrationProgress, IllustrationPrompt, IllustrationRead,
    IllustrationRequest, IllustrationSlot, ImageItemRead,
)
from backend.illustrations.service import CastService, IllustrationService
from backend.illustrations.storage import ImageStorage
from backend.modules.media import MediaStorage, media_type_of
from backend.modules.state.world import PRESENT, is_present
from backend.repository.database import Database
from backend.repository.models import Chat, Round, StateSnapshot
from backend.repository.queries import Repository
from backend.shared.errors import ConflictError, NotFoundError

logger = logging.getLogger(__name__)

FAILURES = (ConflictError, IllustrationError)


def _round_state(repository: Repository, chat_id: str, round_id: str) -> tuple[Round, dict]:
    record = repository.get_owned(Round, round_id, chat_id)
    if record.archive_step != "complete":
        raise ConflictError("只能为已归档的回合生成插图")
    state = repository.state_for_round(chat_id, round_id)
    if state is None:
        raise ConflictError("回合缺少归档状态")
    return record, state.content


def present_roles(repository: Repository, chat_id: str, state: dict) -> list[str]:
    """The card's main roles present in the round that ended in this state, in roster order."""
    world = state.get("世界")
    return [name for name in CastService(repository).roles(chat_id) if is_present(world, name)]


def round_slots(repository: Repository, chat_id: str, round_id: str) -> list[IllustrationSlot]:
    """What the round can draw now, in item order: scene items once, per_role items once per present role."""
    _, state = _round_state(repository, chat_id, round_id)
    roles = present_roles(repository, chat_id, state)
    return [IllustrationSlot(item_id=item.id, item_name=item.name, granularity=item.granularity, role=role)
            for item in IllustrationService(repository).items(chat_id)
            for role in ([""] if item.granularity == "scene" else roles)]


def _narrowed(state: dict, role: str) -> dict:
    """A per_role image sees the world, without who else was present, and its role's own object only."""
    world = state.get("世界")
    narrowed = {"世界": {k: v for k, v in world.items() if k != PRESENT}} if isinstance(world, dict) else {}
    return {**narrowed, **({role: state[role]} if role in state else {})}


def _context(repository: Repository, chat_id: str, round_id: str, item_id: str, role: str,
             focus_ids: list[str] | None) -> IllustrationContext:
    repository.get(Chat, chat_id)
    item = repository.get_owned(ImageItem, item_id, chat_id)
    record, state = _round_state(repository, chat_id, round_id)
    workflow = repository.get_owned(ImageWorkflow, item.image_workflow_id, chat_id)
    cast = CastService(repository)
    if item.granularity == "scene":
        if role:
            raise ConflictError("全场景图项不针对单个角色")
        focus, others = cast.resolve_focus(chat_id, IllustrationService(repository).settings(chat_id).focus
                                           if focus_ids is None else focus_ids)
    else:
        if role not in cast.roles(chat_id):
            raise ConflictError("逐人图项需要指定世界卡中的一个主要角色")
        focus, others, state = [cast.role_subject(chat_id, role)], [], _narrowed(state, role)
    return IllustrationContext(
        item_name=item.name, role=role, user_input=record.user_input, ai_output=record.ai_output, state=state,
        focus=focus, others=others, image_workflow_id=workflow.id, base_url=workflow.base_url,
        workflow=workflow.workflow, width=workflow.width, height=workflow.height,
    )


def _inputs(context: IllustrationContext) -> tuple[str, list[str]]:
    """(prompt text, media names). Data management can store anything, so the workflow is checked again here."""
    validate_workflow(context.workflow)
    images = reference_images([*context.focus, *context.others]) if uses_images(context.workflow) else []
    return render_prompt(context, images), images


def preview_prompt(database: Database, chat_id: str, round_id: str, request: IllustrationRequest) -> IllustrationPrompt:
    """Only render the inputs; nothing is stored or sent to ComfyUI."""
    with database.read() as session:
        context = _context(Repository(session), chat_id, round_id, request.item_id, request.role, request.focus)
    prompt, images = _inputs(context)
    return IllustrationPrompt(item_name=context.item_name, role=context.role,
                              image_workflow_id=context.image_workflow_id, focus=[p.name for p in context.focus],
                              prompt=prompt, images=images)


def _slot_drawn(session, round_id: str, item_id: str, role: str) -> bool:
    return session.scalar(select(Illustration.id).where(
        Illustration.round_id == round_id, Illustration.item_id == item_id, Illustration.role == role).limit(1)) is not None


def request_illustration(database: Database, chat_id: str, round_id: str,
                         request: IllustrationRequest) -> IllustrationRead:
    """One image for one slot. A new per_role slot needs its role present; a drawn one keeps its role."""
    with database.transaction() as session:
        repository = Repository(session)
        context = _context(repository, chat_id, round_id, request.item_id, request.role, request.focus)
        if (context.role and not _slot_drawn(session, round_id, request.item_id, context.role)
                and context.role not in present_roles(repository, chat_id,
                                                      repository.state_for_round(chat_id, round_id).content)):
            raise ConflictError(f"「{context.role}」不在本回合中")
        active = session.scalar(select(Illustration.id).where(
            Illustration.round_id == round_id, Illustration.item_id == request.item_id,
            Illustration.role == context.role, Illustration.status.in_(ACTIVE_STATUSES)))
        if active is not None:
            raise ConflictError("这张插图正在生成")
        record = repository.add(Illustration(
            chat_id=chat_id, round_id=round_id, item_id=request.item_id, item_name=context.item_name,
            role=context.role, seed=secrets.randbelow(2 ** 31), width=context.width, height=context.height,
            focus=[{"id": person.id, "name": person.name} for person in context.focus],
        ))
        return IllustrationRead.model_validate(record)


def _scene_changed(repository: Repository, chat_id: str, record: Round) -> bool:
    current = repository.state_for_round(chat_id, record.id)
    previous_round = repository.session.scalar(select(Round).where(
        Round.chat_id == chat_id, Round.round_no == record.round_no - 1))
    if previous_round is not None:
        previous = repository.state_for_round(chat_id, previous_round.id)
    else:
        previous = repository.session.scalar(select(StateSnapshot).where(
            StateSnapshot.chat_id == chat_id, StateSnapshot.round_id.is_(None)))
    if current is None or previous is None:
        return False
    world, before = current.content.get("世界", {}), previous.content.get("世界", {})
    return any(world.get(key) != before.get(key) for key in ("地点", "日期"))


def _fires(repository: Repository, chat_id: str, record: Round, item: ImageItemRead) -> bool:
    if item.trigger == "every_round":
        return True
    if item.trigger != "scene_change":
        return False
    has_any = repository.session.scalar(select(Illustration.id).where(Illustration.item_id == item.id).limit(1))
    return has_any is None or _scene_changed(repository, chat_id, record)


def auto_illustrations(database: Database, chat_id: str, round_id: str) -> list[IllustrationRead]:
    """After an archive completes: the queued jobs of every item whose trigger fires, in item and roster order."""
    with database.read() as session:
        repository = Repository(session)
        record = repository.get_owned(Round, round_id, chat_id)
        firing = {item.id for item in IllustrationService(repository).items(chat_id)
                  if _fires(repository, chat_id, record, item)}
        slots = [slot for slot in round_slots(repository, chat_id, round_id) if slot.item_id in firing] if firing else []
    jobs = []
    for slot in slots:
        try:
            jobs.append(request_illustration(database, chat_id, round_id,
                                             IllustrationRequest(item_id=slot.item_id, role=slot.role)))
        except ConflictError:
            continue
    return jobs


def _advance(database: Database, illustration_id: str, expected: str, **values) -> None:
    with database.transaction() as session:
        result = session.execute(update(Illustration).where(
            Illustration.id == illustration_id, Illustration.status == expected).values(**values))
        if result.rowcount != 1:
            raise NotFoundError("插图任务已不存在或已被中断")


def _fail(database: Database, illustration_id: str, message: str) -> None:
    with database.transaction() as session:
        session.execute(update(Illustration).where(
            Illustration.id == illustration_id, Illustration.status.in_(ACTIVE_STATUSES),
        ).values(status="failed", error=message[:2000]))


def run_illustration(database: Database, comfy: ComfyUIClient, storage: ImageStorage, media: MediaStorage,
                     board: ProgressBoard, illustration_id: str) -> None:
    try:
        with database.read() as session:
            record = session.get(Illustration, illustration_id)
            if record is None or record.status != "pending":
                return
            chat_id, round_id, seed = record.chat_id, record.round_id, record.seed
            if record.item_id is None:
                raise ConflictError("图项已删除")
            focus_ids = [item["id"] for item in record.focus]
            context = _context(Repository(session), chat_id, round_id, record.item_id, record.role, focus_ids)
        prompt, images = _inputs(context)
        _advance(database, illustration_id, "pending", status="rendering", prompt={"prompt": prompt})
        board.set(illustration_id, chat_id, IllustrationProgress(status="rendering"))
        uploaded = [comfy.upload_image(context.base_url, name, media.read(name), media_type_of(name)) for name in images]
        workflow = fill_workflow(context.workflow, {"prompt": prompt, "images": json.dumps(uploaded, ensure_ascii=False),
                                                    "seed": seed, "width": context.width, "height": context.height})

        def report(progress: RenderProgress) -> None:
            board.set(illustration_id, chat_id, IllustrationProgress(
                status="rendering", queued=progress.queued, node=progress.node, value=progress.value, max=progress.max))

        image = comfy.render(context.base_url, workflow, report)
        file_name = storage.save(chat_id, illustration_id, image)
        _advance(database, illustration_id, "rendering", status="ready", file_name=file_name,
                 media_type=image.media_type)
    except NotFoundError as error:
        # Usually the chat went away, and then this changes nothing; otherwise a resource is missing.
        _fail(database, illustration_id, str(error))
    except FAILURES as error:
        _fail(database, illustration_id, getattr(error, "message", None) or str(error))
    except Exception:
        logger.exception("Illustration %s failed", illustration_id)
        _fail(database, illustration_id, "插图生成发生内部错误")
    finally:
        # After the final status is committed, so a browser reacting to this reads the outcome.
        board.clear(illustration_id)


def interrupt_unfinished(database: Database) -> None:
    """Jobs live in this process only; after a restart they cannot resume."""
    if not inspect(database.engine).has_table(Illustration.__tablename__):
        return  # Not migrated yet.
    with database.transaction() as session:
        session.execute(update(Illustration).where(Illustration.status.in_(ACTIVE_STATUSES))
                        .values(status="failed", error="服务重启，任务已中断"))


class IllustrationRunner:
    """In-process queue: one job at a time, matching a single local ComfyUI."""

    def __init__(self, database: Database, comfy: ComfyUIClient, storage: ImageStorage, media: MediaStorage,
                 board: ProgressBoard, executor: Executor | None = None):
        self.database, self.comfy, self.storage, self.media = database, comfy, storage, media
        self.board = board
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="illustration")

    def submit(self, job: IllustrationRead):
        self.board.set(job.id, job.chat_id, IllustrationProgress(status=job.status))
        # The job runs in the requesting user's data scope.
        return self.executor.submit(contextvars.copy_context().run, run_illustration, self.database, self.comfy,
                                    self.storage, self.media, self.board, job.id)

    def round_archived(self, chat_id: str, round_id: str) -> None:
        for job in auto_illustrations(self.database, chat_id, round_id):
            self.submit(job)

    def close(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)
