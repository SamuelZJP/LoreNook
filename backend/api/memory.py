from fastapi import APIRouter

from backend.api.dependencies import DatabaseDependency
from backend.modules.memory.service import MemoryService
from backend.repository.models import Character
from backend.repository.queries import Repository
from backend.schemas.memory import ChatMemory, MemoryMaterials
from backend.shared.errors import NotFoundError

router = APIRouter(prefix="/api/chats", tags=["memory"])


@router.get("/{chat_id}/memory", response_model=ChatMemory)
def read_memory(chat_id: str, database: DatabaseDependency, role: str | None = None):
    """The world's memory, or with `role` that main role's own."""
    with database.read() as session:
        repository = Repository(session)
        if role is None:
            return MemoryService(repository).timeline(chat_id)
        if role not in repository.get(Character, repository.owner_id(chat_id, Character)).roles:
            raise NotFoundError("该角色不是这个聊天的主要角色")
        return MemoryService(repository).role_timeline(chat_id, role)


@router.get("/{chat_id}/memory/materials", response_model=MemoryMaterials)
def read_materials(chat_id: str, database: DatabaseDependency):
    with database.read() as session:
        return MemoryService(Repository(session)).materials(chat_id)
