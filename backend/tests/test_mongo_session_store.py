import asyncio
import os
from datetime import datetime
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient
from pymongo.errors import OperationFailure

from app.domain.chapter.constants import CHAPTERS
from app.domain.session.exceptions import SessionNotFound
from app.infrastructure.mongodb_indexes import ensure_indexes
from app.schemas.gm import GMDecision


CHAPTER = CHAPTERS["ch1_revolution"]
USER_ID = "test-player"
ENDING = "test_ending"


def _apply_turn(session, *, ending=None):
    turn = session.turn + 1
    return session.apply_decision(
        f"action {turn}",
        GMDecision(
            narrative=f"scene {turn}",
            tendency="moderate",
            trust_delta=2,
            scene_id=turn,
            ending=ending,
            choices=[] if ending else [f"choice {turn}"],
        ),
    )


async def _creates_playthrough(database, store_type):
    store = store_type(database)
    session = await store.create(CHAPTER, user_id=USER_ID)
    row = await database.playthroughs.find_one({"playthrough_id": session.session_id})

    assert row is not None
    assert row["playthrough_id"] == session.session_id
    assert row["user_id"] == USER_ID
    assert row["chapter_id"] == CHAPTER.chapter_id
    assert row["status"] == "active"
    assert row["state"]["persona"]
    assert row["state"].items() >= {
        "stats": dict(trust=CHAPTER.initial_trust, wealth=35, influence=35),
        "turn": 1,
        "current_trust": CHAPTER.initial_trust,
        "scene_id": CHAPTER.initial_scene,
        "ending": None,
    }.items()


async def _restores_latest_four_turns(database, store_type):
    store = store_type(database)
    session = await store.create(CHAPTER, user_id=USER_ID)
    responses = []
    for _ in range(5):
        async with store.locked(session.session_id) as active:
            responses.append(_apply_turn(active))

    key = {"playthrough_id": session.session_id}
    row = await database.playthroughs.find_one(key)
    assert row is not None
    assert (row["user_id"], row["chapter_id"]) == (USER_ID, CHAPTER.chapter_id)
    last = responses[-1]
    async with store_type(database).locked(session.session_id) as restored:
        assert restored.session_id == session.session_id
        assert restored.chapter == CHAPTER
        assert (restored.turn, restored.current_trust, restored.scene_id) == (
            last.turn,
            last.current_trust,
            last.scene_id,
        )
        assert [entry.turn for entry in restored.recent_history] == [3, 4, 5, 6]
        assert [entry.player_input for entry in restored.recent_history] == [
            f"action {response.turn}" for response in responses[-4:]
        ]
        assert [entry.response for entry in restored.recent_history] == responses[-4:]


async def _persists_ending(database, store_type):
    store = store_type(database)
    session = await store.create(CHAPTER, user_id=USER_ID)
    async with store.locked(session.session_id) as active:
        response = _apply_turn(active, ending=ENDING)

    key = {"playthrough_id": session.session_id}
    row = await database.playthroughs.find_one(key)
    log = await database.play_logs.find_one({**key, "turn_number": response.turn})
    ending = await database.clear_endings.find_one(key)

    assert row is not None
    assert row["status"] == "completed"
    assert isinstance(row["finished_at"], datetime)
    assert row["state"]["ending"] == ENDING
    assert log is not None
    assert log["narrative"] == response.narrative
    assert ending is not None
    assert ending["ending_code"] == ENDING


async def _ignores_failed_block(database, store_type):
    store = store_type(database)
    session = await store.create(CHAPTER, user_id=USER_ID)
    key = {"playthrough_id": session.session_id}
    previous = await database.playthroughs.find_one(key)
    failure = RuntimeError("turn handler failed")

    with pytest.raises(RuntimeError) as caught:
        async with store.locked(session.session_id) as active:
            _apply_turn(active, ending=ENDING)
            raise failure

    assert caught.value is failure
    assert await database.playthroughs.find_one(key) == previous
    assert await database.play_logs.count_documents(key) == 0
    assert await database.clear_endings.count_documents(key) == 0


async def _rejects_missing_session(database, store_type):
    with pytest.raises(SessionNotFound):
        async with store_type(database).locked("missing-session"):
            pytest.fail("locked() yielded for an unknown session")


async def _rolls_back_failed_ending_write(database, store_type):
    store = store_type(database)
    session = await store.create(CHAPTER, user_id=USER_ID)
    key = {"playthrough_id": session.session_id}
    async with store.locked(session.session_id) as active:
        last = _apply_turn(active)

    previous = await database.playthroughs.find_one(key)
    previous_logs = await database.play_logs.find(key).to_list()
    assert previous is not None
    assert previous["status"] == "active"
    assert [log["turn_number"] for log in previous_logs] == [last.turn]

    # Invalidate just this ending write at the MongoDB boundary.
    await database.command(
        "collMod",
        "clear_endings",
        validator={"ending_code": {"$ne": ENDING}},
    )

    with pytest.raises(OperationFailure) as caught:
        async with store.locked(session.session_id) as active:
            _apply_turn(active, ending=ENDING)
    assert caught.value.code == 121  # DocumentValidationFailure

    async with store_type(database).locked(session.session_id) as restored:
        assert restored.ending is None
        assert (restored.turn, restored.current_trust, restored.scene_id) == (
            last.turn,
            last.current_trust,
            last.scene_id,
        )
        assert [entry.response for entry in restored.recent_history] == [last]

    assert await database.playthroughs.find_one(key) == previous
    assert await database.play_logs.find(key).to_list() == previous_logs
    assert await database.clear_endings.count_documents(key) == 0


@pytest.mark.parametrize(
    "check",
    [
        pytest.param(_creates_playthrough, id="BE-54-01-creates-playthrough"),
        pytest.param(_restores_latest_four_turns, id="BE-54-02-restores-history"),
        pytest.param(_persists_ending, id="BE-54-03-persists-ending"),
        pytest.param(_ignores_failed_block, id="BE-54-04-block-error"),
        pytest.param(_rejects_missing_session, id="BE-54-05-missing-session"),
        pytest.param(_rolls_back_failed_ending_write, id="BE-54-06-ending-write-error"),
    ],
)
def test_mongo_session_store(check):
    uri = os.environ.get("DB_TEST_URI")
    if not uri:
        pytest.skip("Set DB_TEST_URI to run the MongoDB integration tests.")

    from app.infrastructure.mongo_session_store import MongoSessionStore

    async def verify():
        async with AsyncMongoClient(uri, serverSelectionTimeoutMS=3000) as client:
            await client.admin.command("ping")
            database = client[f"history_rpg_test_{uuid4().hex}"]
            try:
                await ensure_indexes(database)
                await check(database, MongoSessionStore)
            finally:
                await client.drop_database(database.name)

    asyncio.run(verify())
