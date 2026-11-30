from fastapi import APIRouter, Query, Request

from backend.api.dependencies import DatabaseDependency
from backend.modules.state.service import StateService
from backend.repository.queries import Repository
from backend.schemas.chats import StateRead
from backend.schemas.state import StateDisplaySchema, StateHistoryEntry, StateReplace
from backend.workflows.edit_state import replace_latest_state

router = APIRouter(prefix="/api/chats", tags=["state"])


@router.get("/{chat_id}/state", response_model=StateRead)
def read(chat_id: str, database: DatabaseDependency):
    with database.read() as session:
        return StateService(Repository(session)).latest(chat_id)


@router.get("/{chat_id}/state/history", response_model=list[StateHistoryEntry])
def read_history(chat_id: str, database: DatabaseDependency, limit: int = Query(4, ge=1, le=20)):
    with database.read() as session:
        return StateService(Repository(session)).history(chat_id, limit)


@router.get("/{chat_id}/state/schema", response_model=StateDisplaySchema)
def read_schema(chat_id: str, database: DatabaseDependency):
    with database.read() as session:
        return StateService(Repository(session)).display_schema(chat_id)


@router.put("/{chat_id}/state", response_model=StateRead)
def replace(chat_id: str, payload: StateReplace, request: Request, database: DatabaseDependency):
    return replace_latest_state(database, chat_id, payload.content, validator=request.app.state.state_validator)

