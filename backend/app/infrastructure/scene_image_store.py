from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_urlsafe
from typing import Any, Literal
from uuid import uuid4

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from ..domain.documents import (
    COLLECTION_CLEAR_ENDINGS,
    COLLECTION_PLAYTHROUGHS,
    COLLECTION_SCENE_IMAGES,
    COLLECTION_USERS,
    ClearEndingDocument,
    UserDocument,
)
from ..domain.documents.scene_images import (
    PlaythroughSceneImagesDocument,
    SceneImageClaimDocument,
    SceneImageFailure,
    SceneImageJobDocument,
    SceneImageKeyDocument,
    StoredSceneImageDocument,
)
from ..domain.session.scene_images import Playthrough


_SCHEDULE_FIELD = "scene_images.next_work_at"
_IMAGE_METADATA = {"data": 0}


def update_scene_schedule(now: datetime) -> dict[str, Any]:
    """Recompute the oldest unfinished entry inside the same write that changes jobs."""
    return {"$set": {_SCHEDULE_FIELD: {
        "$let": {
            "vars": {"next": {"$first": {"$sortArray": {
                "input": {"$filter": {
                    "input": {"$objectToArray": "$scene_images.jobs"},
                    "as": "job",
                    "cond": {"$in": ["$$job.v.status", ["queued", "claimed"]]},
                }},
                "sortBy": {"v.key.entry_turn": 1},
            }}}},
            "in": {"$switch": {
                "branches": [
                    {"case": {"$eq": ["$$next.v.status", "claimed"]}, "then": "$$next.v.claim.expires_at"},
                    {"case": {"$eq": ["$$next.v.status", "queued"]}, "then": now},
                ],
                "default": None,
            }},
        }
    }}}


def make_scene_update(changes: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    # Player-derived strings embedded in new Mongo documents are data, never expressions.
    return [
        {"$set": {field: {"$literal": value} for field, value in changes.items()}},
        update_scene_schedule(now),
    ]


def rewind_scene_images(turn: int, entry_turn: int, now: datetime) -> list[dict[str, Any]]:
    retained = {"$filter": {
        "input": {"$objectToArray": {"$ifNull": ["$scene_images.jobs", {}]}},
        "as": "job",
        "cond": {"$lte": ["$$job.v.key.entry_turn", turn]},
    }}
    ready = {"$filter": {
        "input": {"$objectToArray": "$scene_images.jobs"},
        "as": "job",
        "cond": {"$eq": ["$$job.v.status", "ready"]},
    }}
    ready_ids = {"$map": {
        "input": {"$sortArray": {"input": ready, "sortBy": {"v.key.entry_turn": 1}}},
        "as": "job",
        "in": "$$job.v.image_id",
    }}
    return [
        {"$set": {
            "scene_images.current_entry_turn": entry_turn,
            "scene_images.jobs": {"$arrayToObject": retained},
        }},
        {"$set": {"scene_images.first_ready_image_id": {"$let": {
            "vars": {"ready": ready_ids},
            "in": {"$cond": [
                {"$in": [{"$ifNull": ["$scene_images.first_ready_image_id", None]}, "$$ready"]},
                "$scene_images.first_ready_image_id",
                {"$ifNull": [{"$first": "$$ready"}, None]},
            ]},
        }}}},
        update_scene_schedule(now),
    ]


@dataclass(frozen=True)
class SceneWork:
    owner_id: str
    job: SceneImageJobDocument
    reference_id: str | None
    reserved_requests: int
    rewind_operation: str | None = None

    @property
    def job_path(self) -> str:
        return f"scene_images.jobs.{self.job.key.entry_turn}"

    def match(self) -> dict[str, Any]:
        return {
            "playthrough_id": self.job.key.session_id,
            "user_id": self.owner_id,
            "scene_images.first_ready_image_id": self.reference_id,
            f"{self.job_path}.status": self.job.status,
            **(
                {f"{self.job_path}.claim.token": self.job.claim.token} if self.job.claim else
                {"rewind_operation": self.rewind_operation or {"$exists": False}}
            ),
        }


@dataclass(frozen=True)
class StoredImageRef:
    id: str
    content_hash: str
    media_type: str


class SceneImageStore:
    def __init__(self, database: AsyncDatabase) -> None:
        self._playthroughs = database[COLLECTION_PLAYTHROUGHS]
        self._images = database[COLLECTION_SCENE_IMAGES]
        self._endings = database[COLLECTION_CLEAR_ENDINGS]
        self._users = database[COLLECTION_USERS]

    async def find_guest(self, token: str | None) -> str | None:
        if token is None or len(token) != 43 or not token.isascii() or not all(
            char.isalnum() or char in "_-" for char in token
        ):
            return None
        guest_hash = sha256(token.encode("ascii")).hexdigest()
        row = await self._users.find_one(
            {"guest_hash": guest_hash, "auth_type": "guest"}, {"user_id": 1}
        )
        return row["user_id"] if row else None

    async def create_guest(self) -> tuple[str, str]:
        token = token_urlsafe(32)
        owner = UserDocument(
            user_id=uuid4().hex, auth_type="guest",
            guest_hash=sha256(token.encode("ascii")).hexdigest(),
            created_at=datetime.now(UTC),
        )
        await self._users.insert_one(owner.model_dump())
        return owner.user_id, token

    async def next_scene_work(self, now: datetime) -> SceneWork | None:
        row = await self._playthroughs.find_one(
            {_SCHEDULE_FIELD: {"$type": "date", "$lte": now}},
            {"user_id": 1, "scene_images": 1, "rewind_operation": 1},
            sort=[(_SCHEDULE_FIELD, 1)],
        )
        if row is None:
            return None
        status = PlaythroughSceneImagesDocument.model_validate(row["scene_images"])
        job = min(
            (item for item in status.jobs.values() if item.status in {"queued", "claimed"}),
            key=lambda item: item.key.entry_turn,
            default=None,
        )
        if job is None:
            return None
        return SceneWork(
            row["user_id"], job, status.first_ready_image_id, status.reserved_requests, row.get("rewind_operation"),
        )

    async def claim_scene(
        self, work: SceneWork, claim: SceneImageClaimDocument, limit: int, now: datetime
    ) -> Literal["claimed", "limit_reached", "conflict"]:
        job = Playthrough.claim_scene(work.job, claim, work.reserved_requests, limit)
        if job is None:
            marked = await self.complete_scene(work, now, failure="limit_reached")
            return "limit_reached" if marked else "conflict"
        result = await self._playthroughs.update_one(
            {**work.match(), "scene_images.reserved_requests": {"$lt": limit}},
            {
                "$set": {work.job_path: job.model_dump(), _SCHEDULE_FIELD: claim.expires_at},
                "$inc": {"scene_images.reserved_requests": 1},
            },
        )
        return "claimed" if result.modified_count else "conflict"

    async def complete_scene(
        self,
        work: SceneWork,
        now: datetime,
        *,
        image_id: str | None = None,
        failure: SceneImageFailure | None = None,
        recover_expired: bool = False,
    ) -> bool:
        match = work.match()
        if work.job.claim:
            operator = "$lte" if recover_expired else "$gt"
            match[f"{work.job_path}.claim.expires_at"] = {operator: now}
        job = Playthrough.complete_scene(work.job, image_id, failure)
        changes = {work.job_path: job.model_dump()}
        if image_id and work.reference_id is None:
            changes["scene_images.first_ready_image_id"] = image_id
        result = await self._playthroughs.update_one(match, make_scene_update(changes, now))
        return result.modified_count == 1

    async def get_scene_image(
        self, owner_id: str, key: SceneImageKeyDocument
    ) -> SceneImageJobDocument | None:
        entry = str(key.entry_turn)
        row = await self._playthroughs.find_one(
            {"user_id": owner_id, "playthrough_id": key.session_id},
            {f"scene_images.jobs.{entry}": 1},
        )
        job = ((row or {}).get("scene_images") or {}).get("jobs", {}).get(entry)
        return SceneImageJobDocument.model_validate(job) if job is not None else None

    async def list_scene_images(
        self, owner_id: str, session_id: str
    ) -> list[SceneImageJobDocument]:
        row = await self._playthroughs.find_one(
            {"user_id": owner_id, "playthrough_id": session_id},
            {"scene_images.jobs": 1},
        )
        jobs = ((row or {}).get("scene_images") or {}).get("jobs") or {}
        result = [SceneImageJobDocument.model_validate(job) for job in jobs.values()]
        return sorted(result, key=lambda job: job.key.entry_turn)

    async def find_ready(self, owner_id: str, input_hash: str) -> StoredImageRef | None:
        row = await self._images.find_one(
            {"owner_id": owner_id, "input_hash": input_hash}, _IMAGE_METADATA
        )
        return StoredImageRef(row["id"], row["content_hash"], row["media_type"]) if row else None

    async def load_image(self, owner_id: str, image_id: str) -> StoredSceneImageDocument | None:
        row = await self._images.find_one({"owner_id": owner_id, "id": image_id})
        return StoredSceneImageDocument.model_validate(row) if row else None

    async def save_image(self, image: StoredSceneImageDocument) -> StoredImageRef:
        try:
            await self._images.insert_one(image.model_dump())
        except DuplicateKeyError:
            result = await self.find_ready(image.owner_id, image.input_hash)
            if result is None:
                raise
            return result
        return StoredImageRef(image.id, image.content_hash, image.media_type)

    async def list_committed(self, owner_id: str) -> list[tuple[ClearEndingDocument, SceneImageJobDocument | None]]:
        rows = await self._endings.aggregate([
            {"$match": {"user_id": {"$eq": owner_id, "$type": "string"}}},
            {"$sort": {"cleared_at": -1, "playthrough_id": 1}},
            {"$lookup": {
                "from": COLLECTION_PLAYTHROUGHS,
                "localField": "playthrough_id",
                "foreignField": "playthrough_id",
                "as": "playthrough",
                "pipeline": [
                    {"$match": {"user_id": owner_id, "status": "completed"}},
                    {"$project": {"state.ending": 1, "state.turn": 1, "scene_images.jobs": 1}},
                ],
            }},
            {"$unwind": "$playthrough"},
            {"$match": {"$expr": {"$and": [
                {"$eq": ["$ending_code", "$playthrough.state.ending"]},
                {"$eq": ["$final_stats.turn", "$playthrough.state.turn"]},
            ]}}},
        ])
        results = []
        async for row in rows:
            playthrough = row.pop("playthrough")
            entry = row.get("ending_scene_entry_turn")
            jobs = (playthrough.get("scene_images") or {}).get("jobs") or {}
            job = jobs.get(str(entry)) if entry is not None else None
            results.append((ClearEndingDocument.model_validate(row), SceneImageJobDocument.model_validate(job) if job else None))
        return results
