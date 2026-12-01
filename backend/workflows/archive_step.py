"""The shape every model-backed archive step shares; each step supplies only what differs.

read context -> call the model outside any transaction -> commit the result, or record the failure.
Input that changed during the call is a conflict: nothing is saved from a stale context.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import contextvars

from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.shared.errors import ConflictError, ModelCallError, ModelConfigurationError


def run_archive_step(database: Database, *, round_id: str, step: str, load: Callable, generate: Callable,
                     save: Callable, failures: tuple[type[Exception], ...], changed_message: str):
    with database.read() as session:
        context = load(ArchiveRepository(session))

    def ensure_unchanged(repository: ArchiveRepository) -> None:
        current = load(repository)
        # Python equality treats True == 1; JSON state types must still detect a change.
        if current != context or current.model_dump_json() != context.model_dump_json():
            raise ConflictError(changed_message)

    try:
        generated = generate(context)
    except (*failures, ModelCallError, ModelConfigurationError) as error:
        with database.transaction() as session:
            repository = ArchiveRepository(session)
            ensure_unchanged(repository)
            repository.save_error(round_id, step, str(error)[:2000])
        raise
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        ensure_unchanged(repository)
        return save(repository, generated)


def run_each(database: Database, *, round_id: str, step: str, names: list[str], one: Callable[[str], None],
             failures: tuple[type[Exception], ...], error: type[Exception], max_workers: int = 8) -> None:
    """Run `one(name)` for every name at once, each keeping its own result. Failures are recorded together as
    the step's error and raised as `error` (a conflict as itself), so a retry asks only the names that failed."""
    errors: dict[str, Exception] = {}
    if names:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(names))) as executor:
            # Each call carries this request's user scope and call-recording context into its thread.
            futures = {name: executor.submit(contextvars.copy_context().run, one, name) for name in names}
            for name, future in futures.items():
                try:
                    future.result()
                except (*failures, ConflictError, ModelCallError, ModelConfigurationError) as failure:
                    errors[name] = failure
    if errors:
        message = "；".join(f"{name}：{error}" for name, error in errors.items())[:2000]
        with database.transaction() as session:
            ArchiveRepository(session).save_error(round_id, step, message)
        first = next(iter(errors.values()))
        if isinstance(first, ConflictError):
            raise first
        raise error(message) from first
