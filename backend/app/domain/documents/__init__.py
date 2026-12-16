from .chapters import ChapterDocument, ChapterPartDocument
from .clear_endings import ClearEndingDocument
from .historical_sources import HistoricalSourceDocument, SourceCitation
from .play_logs import PlayLogDocument
from .playthroughs import PlaythroughDocument
from .scene_images import (
    MAX_SCENE_IMAGE_BYTES,
    PlaythroughSceneImagesDocument,
    SceneAppearanceDocument,
    SceneImageClaimDocument,
    SceneImageFailure,
    SceneImageInputDocument,
    SceneImageJobDocument,
    SceneImageKeyDocument,
    SceneImageMediaType,
    ScenePersonaAttributeDocument,
    StoredSceneImageDocument,
)
from .users import UserDocument

COLLECTION_USERS = "users"
COLLECTION_CHAPTERS = "chapters"
COLLECTION_PLAYTHROUGHS = "playthroughs"
COLLECTION_PLAY_LOGS = "play_logs"
COLLECTION_CLEAR_ENDINGS = "clear_endings"
COLLECTION_HISTORICAL_SOURCES = "historical_sources"
COLLECTION_SCENE_IMAGES = "scene_images"

__all__ = [
    "ChapterDocument",
    "ChapterPartDocument",
    "ClearEndingDocument",
    "HistoricalSourceDocument",
    "PlayLogDocument",
    "PlaythroughDocument",
    "PlaythroughSceneImagesDocument",
    "SceneAppearanceDocument",
    "SceneImageClaimDocument",
    "SceneImageFailure",
    "SceneImageInputDocument",
    "SceneImageJobDocument",
    "SceneImageKeyDocument",
    "SceneImageMediaType",
    "ScenePersonaAttributeDocument",
    "SourceCitation",
    "StoredSceneImageDocument",
    "UserDocument",
    "MAX_SCENE_IMAGE_BYTES",
    "COLLECTION_USERS",
    "COLLECTION_CHAPTERS",
    "COLLECTION_PLAYTHROUGHS",
    "COLLECTION_PLAY_LOGS",
    "COLLECTION_CLEAR_ENDINGS",
    "COLLECTION_HISTORICAL_SOURCES",
    "COLLECTION_SCENE_IMAGES",
]
