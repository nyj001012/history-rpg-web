import json
from pathlib import Path

from ..application.gm_turn import GMTurnContext
from ..application.historical_sources import source_stage
from ..application.opening import OpeningContext
from ..domain.chapter.story_arc import REVOLUTION_OPENING_SEQUENCES, stage_for_source
from ..domain.documents import HistoricalSourceDocument


DEFAULT_GM_SYSTEM_PROMPT_PATH = (
    Path(__file__).resolve().parents[3] / "prompts" / "gm" / "system.md"
)


def load_gm_system_instruction(path: Path = DEFAULT_GM_SYSTEM_PROMPT_PATH) -> str:
    instruction = path.read_text(encoding="utf-8").strip()
    if not instruction:
        raise ValueError(f"GM 시스템 프롬프트가 비어 있습니다: {path}")
    return instruction


GM_SYSTEM_INSTRUCTION = load_gm_system_instruction()
OPENING_SYSTEM_INSTRUCTION = load_gm_system_instruction(
    DEFAULT_GM_SYSTEM_PROMPT_PATH.with_name("opening.md")
)


def _serialize_source(source: HistoricalSourceDocument) -> dict[str, object]:
    return {
        "sequence": source.sequence,
        "stage": source_stage(source),
        "event_sort_key": source.event_sort_key,
        "event_date_label": source.event_date_label,
        "title": source.title,
        "summary": source.summary,
        "key_figures": source.key_figures,
        "citations": [citation.source_name for citation in source.citations],
    }


def serialize_opening_context(context: OpeningContext) -> str:
    chapter = context.chapter
    return json.dumps(
        {
            "chapter_id": chapter.chapter_id,
            "background": chapter.opening,
            "persona_input": context.persona_input,
            "scene_date": chapter.opening_date,
            "narrative_stage": stage_for_source(chapter.chapter_id, REVOLUTION_OPENING_SEQUENCES[0]),
            "historical_sources": [_serialize_source(source) for source in context.historical_sources],
        },
        ensure_ascii=False,
    )


def serialize_context(context: GMTurnContext) -> str:
    focus = context.focus_source
    return json.dumps(
        {
            "chapter_id": context.chapter_id,
            "turn": context.turn,
            "result_turn": context.result_turn if context.result_turn is not None else context.turn + 1,
            "max_turn": context.max_turn,
            "persona": [item.model_dump() for item in context.persona],
            "stats": context.stats.model_dump(),
            "current_trust": context.current_trust,
            "scene_id": context.scene_id,
            "narrative_stage": source_stage(focus) if focus is not None else None,
            "focus_source_sequence": focus.sequence if focus is not None else None,
            "historical_sources": [_serialize_source(source) for source in context.historical_sources],
            "opening_narrative": context.opening_narrative,
            "recent_history": [
                {
                    "turn": record.turn,
                    "player_input": record.player_input,
                    "response": record.response.model_dump(
                        mode="json",
                        exclude={"session_id", "report", "max_turn", "scene_entry_turn", "scene_image", "ending_scene_entry_turn"},
                    ),
                }
                for record in context.recent_history
            ],
            "player_input": context.player_input,
        },
        ensure_ascii=False,
    )
