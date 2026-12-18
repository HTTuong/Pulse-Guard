"""Bodies of login and user management, matching docs/openapi.yaml."""

import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from pulseguard.access.actor import Role
from pulseguard.inputs import MAX_LIST, Input

MIN_PASSWORD_LENGTH = 12


def distinct(codes: list[str]) -> list[str]:
    """A unit twice in one list is two equal rows in user_unit: a failed insert, a 500 (F-28)."""
    if len(set(codes)) != len(codes):
        raise ValueError("a unit is listed twice")
    return codes


UnitCodes = Annotated[list[str], Field(max_length=MAX_LIST), AfterValidator(distinct)]


class LoginInput(Input):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class TokenOut(BaseModel):
    access_token: str
    expires_at: str
    role: Role


class MeOut(BaseModel):
    user_id: uuid.UUID
    role: Role
    unit_ids: list[uuid.UUID]


class UserInput(Input):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    display_name: str = Field(min_length=1, max_length=100)
    role: Role
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    unit_codes: UnitCodes = []


class UserChange(Input):
    model_config = ConfigDict(extra="forbid")
    active: bool | None = None
    role: Role | None = None
    unit_codes: UnitCodes | None = None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: Role
    active: bool
    unit_codes: list[str]


class BedOut(BaseModel):
    id: uuid.UUID
    label: str
    occupied: bool


class UnitOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    time_zone: str
    beds: list[BedOut]
