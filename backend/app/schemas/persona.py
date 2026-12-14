from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field, StringConstraints

from .common import Choices, GameModel, SceneId


TrimmedText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Score = Annotated[int, Field(ge=0, le=100)]


class PersonaAttribute(GameModel):
    model_config = ConfigDict(frozen=True)

    key: TrimmedText
    value: TrimmedText


def _unique_keys(items: list[PersonaAttribute]) -> list[PersonaAttribute]:
    if len({item.key for item in items}) != len(items):
        raise ValueError("인물 속성 이름이 중복됩니다.")
    return items


Persona = Annotated[list[PersonaAttribute], AfterValidator(_unique_keys)]


class InitialStats(GameModel):
    model_config = ConfigDict(frozen=True)

    trust: int
    wealth: int
    influence: int


class PlayerStats(GameModel):
    model_config = ConfigDict(frozen=True)

    trust: Score
    wealth: Score
    influence: Score


class Opening(GameModel):
    model_config = ConfigDict(frozen=True)

    persona: Persona = Field(min_length=1)
    stats: InitialStats
    narrative: TrimmedText
    scene_id: SceneId
    choices: Choices
