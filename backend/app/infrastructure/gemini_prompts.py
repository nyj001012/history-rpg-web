import json
from pathlib import Path

from ..application.gm_turn import GMTurnContext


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


def serialize_context(context: GMTurnContext) -> str:
    return json.dumps(
        {
            "chapter_id": context.chapter_id,
            "turn": context.turn,
            "persona": [item.model_dump() for item in context.persona],
            "stats": context.stats.model_dump(),
            "current_trust": context.current_trust,
            "scene_id": context.scene_id,
            "historical_sources": [
                {
                    "sequence": source.sequence,
                    "event_date_label": source.event_date_label,
                    "title": source.title,
                    "summary": source.summary,
                    "key_figures": source.key_figures,
                    "citations": [citation.source_name for citation in source.citations],
                }
                for source in context.historical_sources
            ],
            "recent_history": [
                {
                    "turn": record.turn,
                    "player_input": record.player_input,
                    "response": record.response.model_dump(
                        mode="json",
                        exclude={"session_id", "report", "scene_entry_turn", "scene_image", "ending_scene_entry_turn"},
                    ),
                }
                for record in context.recent_history
            ],
            "player_input": context.player_input,
        },
        ensure_ascii=False,
    )
