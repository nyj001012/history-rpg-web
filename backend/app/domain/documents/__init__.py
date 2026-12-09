from .chapters import ChapterDocument, ChapterPartDocument
from .clear_endings import ClearEndingDocument
from .play_logs import PlayLogDocument
from .playthroughs import PlaythroughDocument
from .users import UserDocument

COLLECTION_USERS = "users"
COLLECTION_CHAPTERS = "chapters"
COLLECTION_PLAYTHROUGHS = "playthroughs"
COLLECTION_PLAY_LOGS = "play_logs"
COLLECTION_CLEAR_ENDINGS = "clear_endings"

__all__ = [
    "ChapterDocument",
    "ChapterPartDocument",
    "ClearEndingDocument",
    "PlayLogDocument",
    "PlaythroughDocument",
    "UserDocument",
    "COLLECTION_USERS",
    "COLLECTION_CHAPTERS",
    "COLLECTION_PLAYTHROUGHS",
    "COLLECTION_PLAY_LOGS",
    "COLLECTION_CLEAR_ENDINGS",
]
