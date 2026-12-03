from typing import Annotated

from pydantic import Field, StringConstraints

from backend.schemas.common import Contract


class LoginRequest(Contract):
    username: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class AccountRead(Contract):
    username: str
    role: str


class AccountSettings(Contract):
    model_retries: Annotated[int, Field(ge=0, le=10)]
