from typing import Annotated

from pydantic import StringConstraints

from .common import GameModel, NonEmptyText


PlayerInput = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StartRequest(GameModel):
    chapter_id: NonEmptyText
    persona_input: Annotated[str, StringConstraints(max_length=300)] | None = None


class TurnRequest(GameModel):
    session_id: NonEmptyText
    player_input: PlayerInput
