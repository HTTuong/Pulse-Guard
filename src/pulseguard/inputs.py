"""What every request body may and may not contain, before any rule of a route (lesson 33/01)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

MAX_BODY_BYTES = 1_000_000
MAX_SEQ = 2_147_483_647  # `seq` and `event_seq` are 32-bit integers in the database
MAX_LIST = 100  # most items in a list a person or a script sends (unit codes, events)


def has_nul(value: Any) -> bool:
    """A NUL character in any string, key or value, at any depth. PostgreSQL cannot store it, so
    it would reach the database as a failed insert and come back as a 500 (F-25)."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(has_nul(k) or has_nul(v) for k, v in value.items())
    if isinstance(value, list):
        return any(has_nul(item) for item in value)
    return False


class Input(BaseModel):
    """Base of every request body. Unknown fields are refused unless a body says otherwise."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def no_nul(cls, data: Any) -> Any:
        if has_nul(data):
            raise ValueError("a text contains the NUL character")
        return data
