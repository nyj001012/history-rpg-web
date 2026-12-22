from typing import Literal

from pydantic import ConfigDict

from .common import GameModel, Tendency
from .persona import Persona, PlayerStats, Score


class PlayerStatusReport(GameModel):
    model_config = ConfigDict(frozen=True)

    persona: Persona
    stats: PlayerStats
    latest_tendency: Tendency | None
    madness_score: Score | None
    player_type: Literal["온건형", "급진형", "광기형"] | None
    npc_reaction: str | None
