from backend.modules.state.schema import StateValidator, checked_state, validate_state
from backend.modules.state.service import StateService
from backend.modules.world.contract import with_roles
from backend.repository.database import Database
from backend.repository.queries import Repository
from backend.schemas.chats import StateRead
from backend.shared.errors import ConflictError, StateSchemaError


def replace_latest_state(database: Database, chat_id: str, content: dict, *,
                         validator: StateValidator = validate_state) -> StateRead:
    with database.read() as session:
        state, character = StateService(Repository(session)).editable(chat_id)
        source, roles = character.state_schema, list(character.roles)
    try:
        checked = with_roles(checked_state(validator, source, content), roles)
    except ValueError as error:
        if isinstance(error, StateSchemaError):
            raise
        raise StateSchemaError(str(error)) from None
    with database.transaction() as session:
        service = StateService(Repository(session))
        current, character = service.editable(chat_id)
        if (character.state_schema != source or character.roles != roles
                or current.model_dump_json() != state.model_dump_json()):
            raise ConflictError("校验期间状态或 Schema 已变化，请重新提交")
        return service.replace(state, checked)
