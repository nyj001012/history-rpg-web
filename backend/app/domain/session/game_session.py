from bisect import bisect_right
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from dataclasses import InitVar, dataclass, field

from ...schemas.common import Tendency
from ...schemas.gm import GMDecision
from ...schemas.persona import InitialStats, Opening, Persona, PersonaAttribute, PlayerStats
from ...schemas.responses import EndingDetail, GameTurn, StartResponse
from .scene_record import RecordedStart, RecordedTurn
from ..chapter.config import ChapterConfig
from ..chapter.story_arc import (
    NarrativeStage, REVOLUTION_CHAPTER_ID, REVOLUTION_MAX_TURN, source_position, stage_for_source,
)
from .constants import TRUST_DEPLETED
from .exceptions import SessionEnded
from .snapshot import HistoryEntry, SessionSnapshot, StageSummary
from .status_report import PlayerStatusReport
from .scene_assets import build_asset_key as build_asset_key
from .scene_assets import resolve_asset_key


_MADNESS_WEIGHTS = {"moderate": 0, "radical": 50, "madness": 100}


def _completion_ending(
    stats: PlayerStats, madness_score: int | None, tendencies: Counter[Tendency],
) -> str:
    madness = tendencies["madness"]
    radical = tendencies["radical"]
    moderate = tendencies["moderate"]
    if (madness_score or 0) >= 65 or (
        madness > 0 and (madness > max(radical, moderate) or 2 * madness >= tendencies.total())
    ):
        return "ending_madness"
    if radical > max(madness, moderate) and stats.influence >= 60 and stats.trust >= 50:
        return "ending_triumph_radical"
    if moderate > max(madness, radical) and stats.trust >= 60:
        return "ending_reform_moderate"
    if stats.wealth >= 65 and stats.trust < 50:
        return "ending_opportunist"
    if stats.trust < 35 or stats.influence < 35:
        return "ending_exile"
    return "ending_survivor"


@dataclass(frozen=True)
class TurnRecord:
    turn: int
    player_input: str
    response: RecordedTurn
    scene_entry_turn: int | None = None


@dataclass(frozen=True)
class StageTurn:
    turn: int
    player_input: str
    result: str
    ending: str | None


@dataclass(frozen=True)
class ClosedStage:
    stage: NarrativeStage
    history: tuple[StageTurn, ...]


@dataclass(frozen=True)
class ReportRecord:
    turn: int
    tendency: Tendency
    report: PlayerStatusReport | None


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
    max_turn: int = field(init=False)
    opening: InitVar[Opening | None] = None
    first_scene: RecordedStart | None = field(init=False)
    persona: Persona = field(init=False)
    stats: PlayerStats = field(init=False)
    scene_id: int = field(init=False)
    scene_entry_turn: int = field(init=False, default=1)
    image_stage: NarrativeStage | None = field(init=False, default=None)
    ending: str | None = field(init=False, default=None)
    ending_detail: EndingDetail | None = field(init=False, default=None)
    rewind_operation: str | None = field(init=False, default=None)
    reports: dict[int, PlayerStatusReport] = field(init=False, default_factory=dict)
    _count: int = field(init=False, default=0)
    _weighted_sum: int = field(init=False, default=0)
    confirmed_history: list[TurnRecord] = field(init=False, default_factory=list)
    stage_summaries: list[StageSummary] = field(init=False, default_factory=list)
    recent_history: deque[TurnRecord] = field(
        init=False, default_factory=lambda: deque(maxlen=4)
    )

    def __post_init__(self, opening: Opening | None) -> None:
        self.max_turn = self.chapter.max_turn
        opening = opening or default_opening(self.chapter)
        self.persona = list(opening.persona)
        self.stats = PlayerStats(
            trust=max(20, min(65, opening.stats.trust)),
            wealth=max(10, min(80, opening.stats.wealth)),
            influence=max(10, min(80, opening.stats.influence)),
        )
        self.scene_id = opening.scene_id
        self.image_stage = stage_for_source(self.chapter.chapter_id, 1)
        self.reports[1] = self._report(self.stats, None, None)
        self.first_scene = StartResponse(
            report=self.reports[1].model_copy(deep=True),
            session_id=self.session_id,
            chapter_id=self.chapter.chapter_id,
            turn=1,
            max_turn=self.max_turn,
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

    @property
    def uses_revolution_pacing(self) -> bool:
        return self.chapter.chapter_id == REVOLUTION_CHAPTER_ID and self.max_turn == REVOLUTION_MAX_TURN

    def opening_response(self) -> StartResponse:
        if not isinstance(self.first_scene, StartResponse):
            raise ValueError("저장된 시작 보고서가 없습니다.")
        return self.first_scene.model_copy(deep=True)

    def require_active(self) -> None:
        if self.ending is not None:
            raise SessionEnded

    def _accumulate(self, tendency: Tendency | None) -> None:
        if tendency is not None:
            self._count += 1
            self._weighted_sum += self._count * _MADNESS_WEIGHTS[tendency]

    def restore_reports(
        self, opening: PlayerStatusReport | None, turns: Sequence[ReportRecord]
    ) -> None:
        self._count = self._weighted_sum = 0
        self.reports = {1: opening.model_copy(deep=True)} if opening is not None else {}
        for record in turns:
            if record.report is None:
                self._accumulate(record.tendency)
            else:
                self.reports[record.turn] = record.report.model_copy(deep=True)
                self._accumulate(record.report.latest_tendency)

    def _madness_score(self, next_tendency: Tendency | None = None) -> int | None:
        count, weighted_sum = self._count, self._weighted_sum
        if next_tendency is not None:
            count += 1
            weighted_sum += count * _MADNESS_WEIGHTS[next_tendency]
        weight = count * (count + 1) // 2
        return (2 * weighted_sum + weight) // (2 * weight) if weight else None

    def _report(
        self, stats: PlayerStats, latest: Tendency | None, reaction: str | None
    ) -> PlayerStatusReport:
        score = self._madness_score()
        kind = None if score is None else "온건형" if score <= 33 else "급진형" if score <= 66 else "광기형"
        return PlayerStatusReport(
            persona=self.persona, stats=stats, latest_tendency=latest,
            madness_score=score, player_type=kind, npc_reaction=reaction,
        )

    def snapshot(
        self, confirmed_turn: int, history: Sequence[TurnRecord],
        image_ids: Mapping[int, str] | None = None,
        *, existing_image_entries: Sequence[int] = (),
    ) -> SessionSnapshot:
        if self.first_scene is None or confirmed_turn != self.turn:
            raise ValueError("저장할 확정 상태가 없습니다.")
        if [item.turn for item in history] != list(range(2, confirmed_turn + 1)):
            raise ValueError("저장할 진행 이력이 연속되지 않습니다.")
        responses = [self.first_scene, *(item.response for item in history)]
        if any(
            response.session_id != self.session_id or response.chapter_id != self.chapter.chapter_id
            for response in responses
        ):
            raise ValueError("저장할 진행 이력의 회차 또는 챕터가 다릅니다.")
        actions = [*(item.player_input for item in history), None]
        entries = []
        entry_turn = 1
        previous_scene = self.first_scene.scene_id
        recorded_entries = [1, *(record.scene_entry_turn for record in history)]
        for response, action, recorded_entry in zip(responses, actions, recorded_entries, strict=True):
            if recorded_entry is not None:
                entry_turn = recorded_entry
            else:
                entry_turn = self._previous_image_entry(
                    response, previous_scene, entry_turn, existing_image_entries,
                )
            entries.append(HistoryEntry(
                turn=response.turn, scene_id=response.scene_id, narrative=response.narrative,
                choices=response.choices, player_input=action, scene_entry_turn=entry_turn,
                image_id=(image_ids or {}).get(entry_turn),
            ))
            previous_scene = response.scene_id
        return SessionSnapshot(
            chapter_id=self.chapter.chapter_id, session_id=self.session_id, turn=self.turn,
            scene_id=self.scene_id, persona=self.persona, stats=self.stats,
            report=self.reports.get(self.turn), current_trust=self.current_trust,
            is_ended=self.ending is not None, ending=self.ending, history=entries,
            stage_summaries=self.stage_summaries,
        ).model_copy(deep=True)

    def restore_checkpoint(self, snapshot: SessionSnapshot, records: list[TurnRecord]) -> None:
        if (
            snapshot.session_id != self.session_id or snapshot.chapter_id != self.chapter.chapter_id
            or snapshot.is_ended or snapshot.ending is not None
            or not 1 <= snapshot.turn <= self.turn or snapshot.turn >= self.max_turn
            or snapshot.stats.trust != snapshot.current_trust
        ):
            raise ValueError("진행 저장의 회차 상태가 올바르지 않습니다.")
        if [entry.turn for entry in snapshot.history] != list(range(1, snapshot.turn + 1)):
            raise ValueError("저장한 진행 이력이 연속되지 않습니다.")
        if [record.turn for record in records] != list(range(2, snapshot.turn + 1)):
            raise ValueError("저장한 턴의 확정 이력이 연속되지 않습니다.")
        responses = [self.first_scene, *(record.response for record in records)]
        for entry, response in zip(snapshot.history, responses, strict=True):
            if (
                response is None or response.session_id != self.session_id
                or response.chapter_id != self.chapter.chapter_id or response.scene_id != entry.scene_id
                or response.narrative != entry.narrative or response.choices != entry.choices
                or entry.scene_entry_turn > entry.turn
            ):
                raise ValueError("저장한 장면과 확정 이력이 일치하지 않습니다.")
        for entry, record in zip(snapshot.history[:-1], records, strict=True):
            if entry.player_input != record.player_input:
                raise ValueError("저장한 행동과 확정 이력이 일치하지 않습니다.")
        last = snapshot.history[-1]
        if last.scene_id != snapshot.scene_id or last.player_input is not None:
            raise ValueError("저장한 마지막 장면이 올바르지 않습니다.")

        self.turn = snapshot.turn
        self.persona = snapshot.persona
        self.stats = snapshot.stats
        self.scene_id = snapshot.scene_id
        self.scene_entry_turn = last.scene_entry_turn
        self.ending = None
        self.ending_detail = None
        self.confirmed_history = records.copy()
        self.stage_summaries = snapshot.stage_summaries.copy()
        self.recent_history.clear()
        self.recent_history.extend(records)
        self._restore_checkpoint_reports(snapshot, records)

    def _restore_checkpoint_reports(self, snapshot: SessionSnapshot, records: list[TurnRecord]) -> None:
        opening = getattr(self.first_scene, "report", None)
        self.restore_reports(opening, [
            ReportRecord(record.turn, record.response.tendency, getattr(record.response, "report", None))
            for record in records
        ])
        latest = records[-1].response.tendency if records else None
        self.reports[self.turn] = snapshot.report or self._report(self.stats, latest, None)

    @staticmethod
    def _previous_image_entry(
        response: RecordedStart | RecordedTurn, previous_scene: int, entry_turn: int,
        existing_image_entries: Sequence[int],
    ) -> int:
        index = bisect_right(existing_image_entries, response.turn)
        if index:
            return existing_image_entries[index - 1]
        return response.turn if response.scene_id != previous_scene else entry_turn

    def ends_part(self, previous_turn: int, previous_scene: int, sources: Sequence[str]) -> bool:
        if not sources or previous_scene == self.scene_id:
            return False
        previous = source_position(previous_turn, self.max_turn, len(sources), self.chapter.chapter_id)
        current = source_position(self.turn, self.max_turn, len(sources), self.chapter.chapter_id)
        return current > previous and sources[current] != sources[previous]

    def stages_closed_by(
        self, player_input: str, decision: GMDecision, narrative_stage: NarrativeStage | None,
        *, is_fallback: bool = False,
    ) -> list[ClosedStage]:
        turn = self.turn + 1
        ending, _ = self.preview_ending(decision, is_fallback=is_fallback)
        pending = StageTurn(turn, player_input, decision.narrative, ending)
        current_stage = narrative_stage or self.image_stage
        stage_changed = self.image_stage != current_stage
        summarized = {summary.stage for summary in self.stage_summaries}
        ranges = []
        if stage_changed:
            ranges.append((self.image_stage, self.scene_entry_turn, self.turn))
        if ending is not None:
            first_turn = turn if stage_changed else self.scene_entry_turn
            ranges.append((current_stage, first_turn, turn))

        closed = []
        for stage, first, last in ranges:
            if stage is None or stage in summarized:
                continue
            history = tuple(
                StageTurn(record.turn, record.player_input, record.response.narrative, record.response.ending)
                for record in self.confirmed_history if first <= record.turn <= last
            )
            if last == turn:
                history += (pending,)
            if history:
                closed.append(ClosedStage(stage, history))
        return closed

    def _stats_after(self, decision: GMDecision) -> PlayerStats:
        return PlayerStats(
            trust=max(0, min(self.chapter.max_trust, self.current_trust + decision.trust_delta)),
            wealth=max(0, min(100, self.stats.wealth + decision.wealth_delta)),
            influence=max(0, min(100, self.stats.influence + decision.influence_delta)),
        )

    def preview_ending(
        self, decision: GMDecision, *, is_fallback: bool,
    ) -> tuple[str | None, PlayerStats]:
        stats = self._stats_after(decision)
        return self._ending_for_turn(stats, decision, is_fallback=is_fallback), stats

    def _ending_for_turn(
        self, stats: PlayerStats, decision: GMDecision, *, is_fallback: bool,
    ) -> str | None:
        if stats.trust == 0:
            return TRUST_DEPLETED
        if self.turn + 1 < self.max_turn:
            return decision.ending
        tendencies = Counter(record.response.tendency for record in self.confirmed_history)
        tendencies[decision.tendency] += 1
        score = self._madness_score(None if is_fallback else decision.tendency)
        return _completion_ending(stats, score, tendencies)

    def apply_decision(
        self, player_input: str, decision: GMDecision, *, is_fallback: bool = False,
        narrative_stage: NarrativeStage | None = None,
    ) -> GameTurn:
        self.require_active()
        turn = self.turn + 1
        ending, stats = self.preview_ending(decision, is_fallback=is_fallback)
        trust = stats.trust
        latest = None if is_fallback else decision.tendency
        self._accumulate(latest)
        response = GameTurn(
            report=self._report(stats, latest, None if is_fallback else decision.npc_reaction),
            session_id=self.session_id,
            chapter_id=self.chapter.chapter_id,
            turn=turn,
            max_turn=self.max_turn,
            narrative=decision.narrative,
            tendency=decision.tendency,
            trust_delta=trust - self.current_trust,
            current_trust=trust,
            persona=self.persona,
            stats=stats,
            scene_id=decision.scene_id,
            asset_key=resolve_asset_key(
                self.chapter.chapter_id,
                decision.scene_id,
                variant="madness" if decision.tendency == "madness" else None,
            ),
            ending=ending,
            choices=list(decision.choices) if ending is None else [],
        )
        self.reports[turn] = response.report.model_copy(deep=True)
        self.turn = turn
        self.stats = response.stats
        self._advance_image_entry(response, narrative_stage)
        self.scene_id = response.scene_id
        self.ending = ending
        record = TurnRecord(turn, player_input, response, self.scene_entry_turn)
        self.recent_history.append(record)
        self.confirmed_history.append(record)
        return response

    def _advance_image_entry(self, response: GameTurn, stage: NarrativeStage | None) -> None:
        if response.ending is not None:
            self.scene_entry_turn = response.turn
        elif stage is not None:
            if self.image_stage is not None and self.image_stage != stage:
                self.scene_entry_turn = response.turn
        elif self.image_stage is None and self.scene_id != response.scene_id:
            self.scene_entry_turn = response.turn

        if stage is not None:
            self.image_stage = stage
