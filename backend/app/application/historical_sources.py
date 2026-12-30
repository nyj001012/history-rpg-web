from dataclasses import dataclass

from ..domain.chapter.story_arc import NarrativeStage, stage_for_source
from ..domain.documents import HistoricalSourceDocument


@dataclass(frozen=True)
class HistoricalSourceWindow:
    sources: tuple[HistoricalSourceDocument, ...] = ()
    focus: HistoricalSourceDocument | None = None
    total: int = 0


def source_stage(source: HistoricalSourceDocument) -> NarrativeStage | None:
    return source.stage or stage_for_source(source.chapter_id, source.sequence)
