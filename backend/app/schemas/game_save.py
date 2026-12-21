from typing import Literal

from pydantic import ConfigDict, Field

from .common import GameModel, NonEmptyText


class ManualSaveRequest(GameModel):
    model_config = ConfigDict(extra="forbid")

    session_id: NonEmptyText
    turn: int = Field(ge=1, strict=True)


class ManualSaved(GameModel):
    status: Literal["saved"] = "saved"
    operation: Literal["manual"] = "manual"


class ManualSaveResponse(GameModel):
    session_id: NonEmptyText
    turn: int
    save: ManualSaved


class SaveNotFound(GameModel):
    detail: Literal["session_not_found"]


class SaveConflict(GameModel):
    detail: Literal["turn_mismatch", "session_ended", "save_superseded"]


class SaveFailed(GameModel):
    detail: Literal["save_failed"]


class SaveNotAttempted(GameModel):
    status: Literal["not_attempted"] = "not_attempted"


class AutomaticSaved(GameModel):
    status: Literal["saved"] = "saved"
    operation: Literal["automatic"] = "automatic"


class EndingArchived(GameModel):
    status: Literal["archived"] = "archived"
    operation: Literal["ending"] = "ending"


class AutomaticSaveFailed(GameModel):
    status: Literal["failed"] = "failed"
    operation: Literal["automatic"] = "automatic"
    stage: Literal["part_detection", "snapshot", "write"]


class EndingArchiveFailed(GameModel):
    status: Literal["failed"] = "failed"
    operation: Literal["ending"] = "ending"
    stage: Literal["snapshot", "archive", "cleanup"]


TurnSaveOutcome = SaveNotAttempted | AutomaticSaved | EndingArchived | AutomaticSaveFailed | EndingArchiveFailed
