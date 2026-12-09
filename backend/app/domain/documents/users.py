from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator


class UserDocument(BaseModel):
    user_id: str
    auth_type: Literal["guest", "google"]
    email: str | None = Field(default=None, min_length=1)
    guest_hash: str | None = Field(default=None, min_length=1)
    created_at: datetime

    @model_validator(mode="after")
    def validate_auth_fields(self) -> Self:
        if self.auth_type == "guest" and (self.guest_hash is None or self.email is not None):
            raise ValueError("Guest users require a guest_hash and no email")
        if self.auth_type == "google" and (self.email is None or self.guest_hash is not None):
            raise ValueError("Google users require an email and no guest_hash")
        return self
