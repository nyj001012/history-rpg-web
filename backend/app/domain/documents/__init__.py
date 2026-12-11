from .chapters import ChapterDocument, ChapterPartDocument
from .clear_endings import ClearEndingDocument
from .historical_sources import HistoricalSourceDocument, SourceCitation
from .play_logs import PlayLogDocument
from .playthroughs import PlaythroughDocument
from .users import UserDocument

COLLECTION_USERS = "users"
COLLECTION_CHAPTERS = "chapters"
COLLECTION_PLAYTHROUGHS = "playthroughs"
COLLECTION_PLAY_LOGS = "play_logs"
COLLECTION_CLEAR_ENDINGS = "clear_endings"
COLLECTION_HISTORICAL_SOURCES = "historical_sources"

__all__ = [
    "ChapterDocument",
    "ChapterPartDocument",
    "ClearEndingDocument",
    "HistoricalSourceDocument",
    "PlayLogDocument",
    "PlaythroughDocument",
    "SourceCitation",
    "UserDocument",
    "COLLECTION_USERS",
    "COLLECTION_CHAPTERS",
    "COLLECTION_PLAYTHROUGHS",
    "COLLECTION_PLAY_LOGS",
    "COLLECTION_CLEAR_ENDINGS",
    "COLLECTION_HISTORICAL_SOURCES",
]
