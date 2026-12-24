"""Regression coverage for the approved #101 save and archive cases."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import AutoReconnect

from app import main
from test_game_api import CHAPTER, FakeGMTransport, decision, start, turn
from test_issue94_game_save import (
    ENDINGS,
    assert_snapshot,
    database,
    fail_writes,
    progress,
    rejected,
    run_key,
    save,
    saved,
    turn_failure,
)
from test_scene_images_api import (
    COOKIE,
    Generator,
    app_with,
    empty_database,
    finished,
    image_record,
    launch,
)


def test_be_101_01_rejected_manual_requests_leave_the_latest_save_intact(database):
    gm = FakeGMTransport(decision())
    with TestClient(main.create_app(gm_transport=gm)) as owner, TestClient(main.create_app()) as other:
        opening = start(owner)
        latest = turn(owner, opening["session_id"], "골목의 소문을 확인한다")
        saved(owner, latest)
        previous = progress(database, latest)
        assert previous["turn"] == latest["turn"]
        key = run_key(latest)
        original = database.playthroughs.find_one(key)
        stranger = start(other)

        rejected(save(other, latest), 404, "session_not_found")
        rejected(save(owner, opening), 409, "turn_mismatch")
        assert progress(database, latest) == previous
        assert progress(database, stranger) is None
        current = database.playthroughs.find_one(key)
        assert current["state"] == original["state"]
        assert current["turn_history"] == original["turn_history"]
        assert len(gm.calls) == 1


def lose_archive_ack_and_confirmation(patch):
    original_find = AsyncCollection.find_one
    interrupted = False

    def lose_confirmation():
        nonlocal interrupted
        interrupted = True

    async def find(collection, *args, **kwargs):
        if interrupted and collection.name == "clear_endings":
            raise AutoReconnect("archive confirmation unavailable")
        return await original_find(collection, *args, **kwargs)

    patch.setattr(AsyncCollection, "find_one", find)
    return fail_writes(
        patch, "clear_endings", lambda payload: "'snapshot'" in payload,
        after=True, after_write=lose_confirmation,
    )


@pytest.mark.parametrize("failure,stage,replace_progress", [
    pytest.param("write", "archive", False, id="archive-write"),
    pytest.param("intent", "archive", False, id="rebuild-from-previous-logs"),
    pytest.param("confirmation", "archive", False, id="archive-confirmation"),
    pytest.param("delete", "cleanup", False, id="cleanup"),
    pytest.param("delete", "cleanup", True, id="BE-101-03-late-cleanup"),
])
def test_be_101_05_retries_only_the_pending_ending_work(
    database, monkeypatch, failure, stage, replace_progress,
):
    gm = FakeGMTransport(decision(ending="test_ending"))
    action = "광장에서 마지막 결정을 내린다"
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        key = run_key(opening)
        saved(client, opening)
        previous = progress(database, opening)
        with monkeypatch.context() as patch:
            if failure == "write":
                interrupted = fail_writes(patch, "clear_endings")
            elif failure == "intent":
                interrupted = fail_writes(
                    patch, "playthroughs", lambda payload: "'ending_archive_intent'" in payload,
                    methods=("update_one",),
                )
            elif failure == "confirmation":
                interrupted = lose_archive_ack_and_confirmation(patch)
            else:
                interrupted = fail_writes(patch, "progress_saves", methods=(
                    "delete_one", "delete_many", "find_one_and_delete",
                ))
            ending = turn(client, opening["session_id"], action)
            assert interrupted
            turn_failure(ending, "ending", stage)
            assert ending["ending"] == "test_ending"
            assert progress(database, opening) == previous
            published = database.clear_endings.find_one(key)
            assert (published is None) == (failure in {"write", "intent"})
        guest = client.cookies[COOKIE]
        committed = database.playthroughs.find_one(key)

    if failure == "intent":
        assert "ending_archive_intent" not in committed
        move_history_to_previous_format(database, key)

    restarted = main.create_app(gm_transport=gm)
    with TestClient(restarted, cookies={COOKIE: guest}) as client:
        expected_progress = None
        if replace_progress:
            fresh = start(client)
            saved(client, fresh)
            expected_progress = progress(database, fresh)
            assert expected_progress["playthrough_id"] == fresh["session_id"]
        for _ in range(2):
            client.portal.call(restarted.state.game_sessions.recover_pending_endings, datetime.now(UTC))
            assert progress(database, opening) == expected_progress
            assert database.clear_endings.count_documents(key) == 1
            archive = database.clear_endings.find_one(key)
            assert archive["ending_code"] == ending["ending"]
            assert_snapshot(
                archive["snapshot"], [opening, ending], [action],
                [1, 2],
            )
            if published is not None:
                assert archive == published
            published = archive
        listing = client.get(ENDINGS)
        assert listing.status_code == 200
        assert [item["session_id"] for item in listing.json()["items"]] == [opening["session_id"]]
    recovered = database.playthroughs.find_one(key)
    assert recovered["state"] == committed["state"]
    if failure == "intent":
        assert "turn_history" not in recovered
    else:
        assert recovered["turn_history"] == committed["turn_history"]
    assert "pending_ending_archive" not in recovered
    assert len(gm.calls) == 1


def move_history_to_previous_format(database, key):
    original = database.playthroughs.find_one(key)
    database.play_logs.insert_many(list(reversed(original["turn_history"])))
    database.playthroughs.update_one(key, {"$unset": {"turn_history": ""}})


@pytest.mark.parametrize("missing_turn", [None, 3], ids=["complete", "missing-middle-turn"])
def test_be_101_06_previous_format_history_for_save_and_archive(database, missing_turn, seed_image_stages):
    seed_image_stages(database, {2: "development", 4: "crisis"})
    database.chapters.insert_one({"chapter_id": CHAPTER, "image_style_id": "stained-glass"})
    decisions = [
        decision(scene_id=scene, narrative=f"확정 지문 {number}",
                 choices=[f"첫 선택 {number}", f"둘째 선택 {number}"])
        for number, scene in enumerate((2, 2, 1, 1), start=2)
    ]
    decisions.append(decision(scene_id=1, ending="test_ending"))
    with TestClient(app_with(Generator(), turns=decisions)) as client:
        opening = launch(client).json()
        session = opening["session_id"]
        key = run_key(opening)
        saved(client, opening)
        previous = progress(database, opening)
        assert finished(client, session, 1)["status"] == "ready"
        responses = [opening]
        actions = [f"자유 입력 {number} / 원문 유지" for number in range(1, 5)]
        for action in actions:
            responses.append(turn(client, session, action))
        for entry in (2, 4):
            assert finished(client, session, entry)["status"] == "ready"
        jobs = image_record(database, session)["jobs"]
        images = {entry: jobs[str(entry)]["image_id"] for entry in (1, 2, 4)}

        move_history_to_previous_format(database, key)
        if missing_turn is not None:
            assert database.play_logs.delete_one({**key, "turn_number": missing_turn}).deleted_count == 1
            rejected(save(client, responses[-1]), 503, "save_failed")
            assert progress(database, opening) == previous
            return

        logs = list(database.play_logs.find(key).sort("turn_number", 1))
        saved(client, responses[-1])
        assert_snapshot(
            progress(database, opening)["snapshot"], responses, actions, [1, 2, 2, 4, 4], images,
        )
        final_action = "마지막 선택을 한다"
        ending = turn(client, session, final_action)
        assert ending["save"] == {"status": "archived", "operation": "ending"}
        archive = database.clear_endings.find_one(key)
        assert_snapshot(
            archive["snapshot"], [*responses, ending], [*actions, final_action],
            [1, 2, 2, 4, 4, 6], images,
        )
        assert progress(database, opening) is None
        assert list(database.play_logs.find(key).sort("turn_number", 1)) == logs


def test_be_101_06_foreign_turn_does_not_replace_saved_progress(database):
    gm = FakeGMTransport(decision())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        latest = turn(client, opening["session_id"], "골목의 소문을 확인한다")

        database.playthroughs.update_one(
            run_key(latest), {"$set": {"turn_history.0.playthrough_id": "another-run"}},
        )

        rejected(save(client, latest), 503, "save_failed")
        assert progress(database, opening) == previous


@pytest.mark.parametrize("corruption", ["wrong-run", "missing-turn", "wrong-ending", "active-snapshot"])
def test_be_101_05_invalid_archive_record_does_not_clear_progress(database, monkeypatch, corruption):
    gm = FakeGMTransport(decision(ending="test_ending"))
    app = main.create_app(gm_transport=gm)
    with TestClient(app) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        other = start(client)
        original = AsyncCollection.update_one

        async def record_invalid_archive(collection, match, update, *args, **kwargs):
            intent = update.get("$set", {}).get("ending_archive_intent") if isinstance(update, dict) else None
            if collection.name == "playthroughs" and intent is not None:
                if corruption == "wrong-run":
                    intent["session_id"] = other["session_id"]
                elif corruption == "missing-turn":
                    intent["history"].pop(0)
                elif corruption == "wrong-ending":
                    intent["ending"] = "another-ending"
                else:
                    intent["is_ended"] = False
            return await original(collection, match, update, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(AsyncCollection, "update_one", record_invalid_archive)
            ending = turn(client, opening["session_id"], "마지막 결정을 내린다")

        turn_failure(ending, "ending", "archive")
        client.portal.call(app.state.game_sessions.recover_pending_endings, datetime.now(UTC))
        assert progress(database, opening) == previous
        assert database.clear_endings.count_documents(run_key(opening)) == 0
        assert database.clear_endings.count_documents(run_key(other)) == 0
        assert database.playthroughs.find_one(run_key(opening))["pending_ending_archive"] == ending["turn"]
