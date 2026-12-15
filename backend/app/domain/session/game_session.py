from collections import deque
from dataclasses import InitVar, dataclass, field

from ...schemas.gm import GMDecision
from ...schemas.persona import InitialStats, Opening, Persona, PersonaAttribute, PlayerStats
from ...schemas.responses import StartResponse, TurnResponse
from ..chapter.config import ChapterConfig
from .constants import TRUST_DEPLETED, TURN_LIMIT_REACHED
from .exceptions import SessionEnded
from .scene_assets import build_asset_key as build_asset_key
from .scene_assets import resolve_asset_key


@dataclass(frozen=True)
class TurnRecord:
    turn: int
    player_input: str
    response: TurnResponse


def default_opening(chapter: ChapterConfig) -> Opening:
    roles = {"ch1_revolution": "파리의 인쇄공"}
    return Opening(
        persona=[PersonaAttribute(key="직업", value=roles.get(chapter.chapter_id, "행상인"))],
        stats=InitialStats(trust=chapter.initial_trust, wealth=35, influence=35),
        narrative=chapter.opening,
        scene_id=chapter.initial_scene,
        choices=list(chapter.choices),
    )


@dataclass
class GameSession:
    session_id: str
    chapter: ChapterConfig
    turn: int = field(init=False, default=1)
    opening: InitVar[Opening | None] = None
    first_scene: StartResponse = field(init=False)
    persona: Persona = field(init=False)
    stats: PlayerStats = field(init=False)
    scene_id: int = field(init=False)
    ending: str | None = field(init=False, default=None)
    recent_history: deque[TurnRecord] = field(
        init=False, default_factory=lambda: deque(maxlen=4)
    )

    def __post_init__(self, opening: Opening | None) -> None:
        opening = opening or default_opening(self.chapter)
        self.persona = list(opening.persona)
        self.stats = PlayerStats(
            trust=max(20, min(65, opening.stats.trust)),
            wealth=max(10, min(80, opening.stats.wealth)),
            influence=max(10, min(80, opening.stats.influence)),
        )
        self.scene_id = opening.scene_id
        self.first_scene = StartResponse(
            session_id=self.session_id,
            chapter_id=self.chapter.chapter_id,
            turn=1,
            narrative=opening.narrative,
            persona=self.persona,
            stats=self.stats,
            current_trust=self.current_trust,
            scene_id=self.scene_id,
            asset_key=resolve_asset_key(self.chapter.chapter_id, self.scene_id),
            choices=opening.choices,
        )

    @property
    def current_trust(self) -> int:
        return self.stats.trust

    def opening_response(self) -> StartResponse:
        return self.first_scene.model_copy(deep=True)

    def require_active(self) -> None:
        if self.ending is not None:
            raise SessionEnded

    def apply_decision(self, player_input: str, decision: GMDecision) -> TurnResponse:
        self.require_active()
        turn = self.turn + 1
        trust = max(0, min(self.chapter.max_trust, self.current_trust + decision.trust_delta))
        ending = decision.ending
        if trust == 0:
            ending = TRUST_DEPLETED
        elif turn >= self.chapter.max_turn:
            ending = TURN_LIMIT_REACHED

        response = TurnResponse(
            session_id=self.session_id,
            chapter_id=self.chapter.chapter_id,
            turn=turn,
            narrative=decision.narrative,
            tendency=decision.tendency,
            trust_delta=trust - self.current_trust,
            current_trust=trust,
            persona=self.persona,
            stats=PlayerStats(
                trust=trust,
                wealth=max(0, min(100, self.stats.wealth + decision.wealth_delta)),
                influence=max(0, min(100, self.stats.influence + decision.influence_delta)),
            ),
            scene_id=decision.scene_id,
            asset_key=resolve_asset_key(
                self.chapter.chapter_id,
                decision.scene_id,
                variant="madness" if decision.tendency == "madness" else None,
            ),
            ending=ending,
            choices=list(decision.choices) if ending is None else [],
        )
        self.turn = turn
        self.stats = response.stats
        self.scene_id = response.scene_id
        self.ending = ending
        self.recent_history.append(TurnRecord(turn, player_input, response))
        return response
