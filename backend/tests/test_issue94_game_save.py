import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import AutoReconnect

from app import main
from app.infrastructure.mongodb import MAX_BSON_DOCUMENT_BYTES
from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision, start, turn
from test_historical_source_injection import sources
from test_scene_images_api import (
    COOKIE, Generator, app_with, empty_database, finished, launch, path, status,
)


SAVE = "/api/game/save"
ENDINGS = "/api/game/endings"
NOT_ATTEMPTED = {"status": "not_attempted"}
ARCHIVED = {"status": "archived", "operation": "ending"}


@pytest.fixture
def memory(monkeypatch):
    monkeypatch.setenv("DB_URI", "")


@pytest.fixture
def database(empty_database, monkeypatch):
    monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(main.CHAPTERS[CHAPTER], max_turn=8))
    return empty_database


def save(client, run, **overrides):
    return client.post(SAVE, json={
        "session_id": run["session_id"], "turn": run["turn"], **overrides,
    })


def saved(client, run):
    response = save(client, run)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "session_id": run["session_id"],
        "turn": run["turn"],
        "save": {"status": "saved", "operation": "manual"},
    }


def rejected(response, code, detail):
    assert response.status_code == code, response.text
    assert response.json() == {"detail": detail}


def run_key(run):
    return {"playthrough_id": run["session_id"]}


def progress(database, run):
    original = database.playthroughs.find_one(run_key(run))
    return database.progress_saves.find_one({
        "user_id": original["user_id"], "chapter_id": original["chapter_id"],
    })


def save_content(document):
    # Fencing an aborted publication can advance its internal version.
    return {key: value for key, value in document.items() if key != "version"}


def assert_confirmed(database, response):
    key = run_key(response)
    original = database.playthroughs.find_one(key)
    assert original["state"]["turn"] == response["turn"]
    assert original["state"]["scene_id"] == response["scene_id"]
    logs = original["turn_history"]
    assert [row["turn_number"] for row in logs] == list(range(2, response["turn"] + 1))
    assert logs[-1]["narrative"] == response["narrative"]


def assert_snapshot(snapshot, responses, actions, entry_turns, images=None):
    current = responses[-1]
    for field in ("chapter_id", "session_id", "turn", "scene_id", "persona",
                  "stats", "report", "current_trust"):
        assert snapshot[field] == current[field], field
    assert snapshot["ending"] == current.get("ending")
    assert snapshot["is_ended"] is (current.get("ending") is not None)
    images = images or {}
    assert snapshot["history"] == [
        {
            "turn": response["turn"],
            "scene_id": response["scene_id"],
            "narrative": response["narrative"],
            "choices": response["choices"],
            "player_input": action,
            "scene_entry_turn": entry,
            "image_id": images.get(entry),
        }
        for response, action, entry in zip(responses, [*actions, None], entry_turns, strict=True)
    ]


def seed_sources(database, sources, count):
    if count:
        database.historical_sources.insert_many([
            source.model_dump() for source in reversed(sources[:count])
        ])


@pytest.mark.parametrize("mode", ["memory", "database"])
def test_be_94_02_manual_save_first_and_later_turn(request, mode, monkeypatch):
    database = request.getfixturevalue(mode)
    gm = FakeGMTransport(decision(), decision())
    saved_at = datetime(2026, 12, 21, 5, 6, 7, 123456, tzinfo=UTC)

    class SaveClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return saved_at.astimezone(tz)

    monkeypatch.setattr("app.infrastructure.progress_save_store.datetime", SaveClock)
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        key = run_key(opening)
        saved(client, opening)
        first = progress(database, opening) if database is not None else None
        saved_at = saved_at.replace(second=8)
        saved(client, opening)
        if database is not None:
            assert first["saved_at"] == datetime(2026, 12, 21, 5, 6, 7)
            assert progress(database, opening) == first
            assert database.play_logs.count_documents(key) == 0
        assert gm.calls == []
        second = turn(client, opening["session_id"], "광장의 소문을 묻는다")
        saved(client, second)
        second_save = progress(database, second) if database is not None else None
        saved_at = saved_at.replace(second=9)
        saved(client, second)
        if database is not None:
            assert second_save["saved_at"] == datetime(2026, 12, 21, 5, 6, 8)
            assert progress(database, second) == second_save
            assert_confirmed(database, second)
        assert len(gm.calls) == 1
        third = turn(client, opening["session_id"])
        assert third["turn"] == 3
        assert gm.calls[-1][1]["turn"] == 2
        assert len(gm.calls[-1][1]["recent_history"]) == 1


@pytest.mark.parametrize("body", [
    {"turn": 1}, {"session_id": "run"}, {"session_id": "", "turn": 1},
    {"session_id": "run", "turn": True}, {"session_id": "run", "turn": "1"},
    {"session_id": "run", "turn": 0}, {"session_id": "run", "turn": 1, "user_id": "owner"},
])
def test_be_94_02_invalid_manual_save_body(memory, body):
    with TestClient(main.create_app()) as client:
        response = client.post(SAVE, json=body)
        assert response.status_code == 422, response.text
        assert response.json()["detail"][0]["loc"][0] == "body"


def json_schema(document, container):
    schema = container["content"]["application/json"]["schema"]
    return resolve_schema(document, schema)


def resolve_schema(document, schema):
    if "$ref" in schema:
        return document["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def schema_values(document, schema):
    schema = resolve_schema(document, schema)
    if "const" in schema:
        return {schema["const"]}
    if "enum" in schema:
        return set(schema["enum"])
    return set().union(*(schema_values(document, option) for option in
                         schema.get("oneOf", schema.get("anyOf", []))))


def test_be_94_02_be_94_12_save_openapi(memory):
    with TestClient(main.create_app()) as client:
        document = client.get("/openapi.json").json()
    operation = document["paths"][SAVE]["post"]
    request = json_schema(document, operation["requestBody"])
    assert set(request["required"]) == set(request["properties"]) == {"session_id", "turn"}
    assert request["additionalProperties"] is False
    assert request["properties"]["session_id"]["minLength"] == 1
    assert request["properties"]["turn"]["type"] == "integer"
    assert request["properties"]["turn"]["minimum"] == 1
    responses = operation["responses"]
    assert set(responses) == {"200", "404", "409", "422", "503"}
    for code, details in (
        ("404", {"session_not_found"}),
        ("409", {"turn_mismatch", "session_ended", "save_superseded"}),
        ("503", {"save_failed"}),
    ):
        schema = json_schema(document, responses[code])
        assert schema_values(document, schema["properties"]["detail"]) == details
    manual = json_schema(document, responses["200"])
    assert set(manual["required"]) == {"session_id", "turn", "save"}
    manual_save = resolve_schema(document, manual["properties"]["save"])
    assert schema_values(document, manual_save["properties"]["status"]) == {"saved"}
    assert schema_values(document, manual_save["properties"]["operation"]) == {"manual"}
    turn_schema = json_schema(document, document["paths"][TURN]["post"]["responses"]["200"])
    assert "save" in turn_schema["required"]
    result = resolve_schema(document, turn_schema["properties"]["save"])
    combinations = set()
    for option in result.get("oneOf", result.get("anyOf", [])):
        fields = resolve_schema(document, option)["properties"]
        for status_value in schema_values(document, fields["status"]):
            for operation_value in schema_values(document, fields.get("operation", {})) or {None}:
                stages = schema_values(document, fields.get("stage", {}))
                for stage in stages or {None}:
                    combinations.add((status_value, operation_value, stage))
    assert combinations == {
        ("not_attempted", None, None), ("saved", "automatic", None),
        ("archived", "ending", None),
        *(("failed", "automatic", stage) for stage in ("part_detection", "snapshot", "write")),
        *(("failed", "ending", stage) for stage in ("snapshot", "archive", "cleanup")),
    }
    start_schema = json_schema(document, document["paths"][START]["post"]["responses"]["200"])
    assert "save" not in start_schema["properties"]


def test_be_94_03_memory_save_checks_guest_even_without_images(memory):
    app = main.create_app(gm_transport=FakeGMTransport(decision(ending="test_ending")))
    with TestClient(app) as client:
        opening = start(client)
        cookie = client.cookies.get(COOKIE)
        assert cookie
        client.cookies.clear()
        rejected(save(client, opening), 404, "session_not_found")
        start(client)
        rejected(save(client, opening), 404, "session_not_found")
        client.cookies.clear()
        client.cookies.set(COOKIE, cookie)
        rejected(save(client, opening, session_id="missing"), 404, "session_not_found")
        rejected(save(client, opening, turn=2), 409, "turn_mismatch")
        turn(client, opening["session_id"])
        rejected(save(client, opening), 409, "session_ended")


@pytest.mark.parametrize("count,scene,checked_turn,automatic", [
    (8, 2, 2, True),
    (8, 1, 2, False),
    (2, 2, 2, False),
    (0, 2, 2, False),
    (5, 2, 5, False),  # Center remains index 2 at both turns 4 and 5.
])
def test_be_94_01_only_center_advance_with_scene_change_saves(
    database, sources, count, scene, checked_turn, automatic,
):
    seed_sources(database, sources, count)
    gm = FakeGMTransport(*(decision(scene_id=1) for _ in range(checked_turn - 2)),
                         decision(scene_id=scene))
    app = main.create_app(gm_transport=gm)
    with TestClient(app) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        responses = [opening]
        actions = []
        for number in range(2, checked_turn + 1):
            actions.append(f"행동 {number}")
            responses.append(turn(client, opening["session_id"], actions[-1]))
        current = responses[-1]
        assert current["turn"] == checked_turn
        assert current["scene_id"] == scene
        document = progress(database, opening)
        if automatic:
            assert current["save"] == {"status": "saved", "operation": "automatic"}
            assert_snapshot(document["snapshot"], responses, actions, [1, 2])
        else:
            assert current["save"] == NOT_ATTEMPTED
            assert document == previous
        if checked_turn == 5:
            assert gm.calls[-2][1]["historical_sources"] != gm.calls[-1][1]["historical_sources"]


def fail_writes(monkeypatch, collection_name, applies=lambda payload: True, *,
                after=False, after_write=None, methods=None):
    """Fail a matching write at the driver boundary before or after its acknowledgment."""
    seen = []

    def wrap(original):
        async def write(collection, *args, **kwargs):
            if collection.name != collection_name or not applies(repr((args, kwargs))):
                return await original(collection, *args, **kwargs)
            if after and seen:
                return await original(collection, *args, **kwargs)
            seen.append(original.__name__)
            if after:
                await original(collection, *args, **kwargs)
                if after_write:
                    after_write()
            raise AutoReconnect("issue 94 injected write failure")

        return write

    for method in methods or ("insert_one", "insert_many", "update_one", "replace_one",
                   "find_one_and_update", "find_one_and_replace", "delete_one",
                   "delete_many", "find_one_and_delete", "bulk_write"):
        monkeypatch.setattr(AsyncCollection, method, wrap(getattr(AsyncCollection, method)))
    return seen


def fail_snapshot(monkeypatch):
    from app.domain.session.game_session import GameSession

    def missing_history(*args, **kwargs):
        raise ValueError("issue 94 injected snapshot failure")

    monkeypatch.setattr(GameSession, "snapshot", missing_history, raising=False)


def turn_failure(response, operation, stage):
    assert response["save"] == {"status": "failed", "operation": operation, "stage": stage}
    assert response["report"]["stats"] == response["stats"]


@pytest.mark.parametrize("stage", ["part_detection", "snapshot", "write"])
def test_be_94_04_automatic_failure_preserves_committed_turn(
    database, sources, monkeypatch, stage,
):
    seed_sources(database, sources, 8)
    gm = FakeGMTransport(decision(scene_id=2))
    app = main.create_app(gm_transport=gm)
    with TestClient(app) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        with monkeypatch.context() as patch:
            if stage == "part_detection":
                async def unavailable(chapter_id):
                    raise AutoReconnect("issue 94 injected source lookup failure")

                patch.setattr(app.state.historical_sources, "read_part_order", unavailable,
                              raising=False)
            elif stage == "snapshot":
                fail_snapshot(patch)
            else:
                seen = fail_writes(patch, "progress_saves", lambda payload: "'snapshot'" in payload)
            current = turn(client, opening["session_id"])
        turn_failure(current, "automatic", stage)
        if stage == "write":
            assert seen
        assert current["narrative"] == decision()["narrative"]
        assert current["choices"] == decision()["choices"]
        assert current["turn"] == 2
        assert_confirmed(database, current)
        assert save_content(progress(database, opening)) == save_content(previous)
        assert len(gm.calls) == 1


@pytest.mark.parametrize("failure", ["history", "write"])
def test_be_94_05_manual_failure_retains_save_and_original(database, monkeypatch, failure):
    gm = FakeGMTransport(decision())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        current = turn(client, opening["session_id"])
        key = run_key(current)
        if failure == "history":
            database.playthroughs.update_one(key, {"$set": {"turn_history": []}})
        original = database.playthroughs.find_one(key)
        logs = original["turn_history"]
        with monkeypatch.context() as patch:
            if failure == "write":
                seen = fail_writes(patch, "progress_saves", lambda payload: "'snapshot'" in payload)
            rejected(save(client, current), 503, "save_failed")
        if failure == "write":
            assert seen
        assert database.playthroughs.find_one(key)["state"] == original["state"]
        assert database.playthroughs.find_one(key)["turn_history"] == logs
        assert save_content(progress(database, opening)) == save_content(previous)
        assert len(gm.calls) == 1


@pytest.mark.parametrize("stage", ["snapshot", "archive", "cleanup"])
def test_be_94_06_ending_failure_preserves_committed_ending(database, monkeypatch, stage):
    gm = FakeGMTransport(decision(ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        with monkeypatch.context() as patch:
            if stage == "snapshot":
                fail_snapshot(patch)
            elif stage == "archive":
                seen = fail_writes(patch, "clear_endings")
            else:
                seen = fail_writes(patch, "progress_saves", methods=(
                    "delete_one", "delete_many", "find_one_and_delete",
                ))
            ending = turn(client, opening["session_id"])
        turn_failure(ending, "ending", stage)
        assert ending["ending"] == "test_ending"
        assert_confirmed(database, ending)
        assert progress(database, opening) == previous
        key = run_key(ending)
        assert database.clear_endings.count_documents(key) == int(stage == "cleanup")
        if stage != "snapshot":
            assert seen
        assert len(gm.calls) == 1
        if stage == "cleanup":
            archive = database.clear_endings.find_one(key)
            replacement = start(client)
            saved(client, replacement)
            assert database.clear_endings.count_documents(key) == 1
            assert database.clear_endings.find_one(key) == archive
            assert progress(database, replacement)["playthrough_id"] == replacement["session_id"]
            assert len(gm.calls) == 1


def test_be_94_07_memory_snapshot_is_independent_of_later_turns(memory, mocker):
    from app.domain.session.game_session import GameSession

    gm = FakeGMTransport(*(decision(scene_id=1, narrative=f"지문 {index}") for index in range(6)))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        responses = [opening]
        actions = [f"과거 행동 {index}" for index in range(5)]
        for action in actions:
            responses.append(turn(client, opening["session_id"], action))
        assert responses[-1]["save"] == NOT_ATTEMPTED
        spy = mocker.spy(GameSession, "snapshot")
        saved(client, responses[-1])
        snapshot = spy.spy_return
        fields = ("chapter_id", "session_id", "turn", "scene_id", "persona", "stats", "report",
                  "current_trust", "ending", "is_ended", "history")
        # The contract defines the value, while adapters may use different serializers.
        if hasattr(snapshot, "model_dump"):
            view = snapshot.model_dump(mode="json")
        elif isinstance(snapshot, dict):
            view = snapshot
        else:
            view = asdict(snapshot)
        assert set(fields) <= view.keys()
        assert [item["narrative"] for item in view["history"]] == [
            result["narrative"] for result in responses
        ]
        assert [item["player_input"] for item in view["history"]] == [*actions, None]
        before = deepcopy(snapshot)
        turn(client, opening["session_id"], "저장 이후 행동")
        assert snapshot == before


def test_be_94_07_full_history_with_ready_and_pending_image_references(database):
    database.chapters.insert_one({"chapter_id": CHAPTER, "image_style_id": "stained-glass"})
    generator = Generator()
    scenes = [2, 2, 1, 1, 1]
    decisions = [
        decision(scene_id=scene, narrative=f"확정 지문 {index}",
                 choices=[f"두 번째 선택 {index}", f"첫 번째 선택 {index}"])
        for index, scene in enumerate(scenes, start=2)
    ]
    decisions.append(decision(scene_id=1, ending="test_ending"))
    app = app_with(generator, turns=decisions)
    with TestClient(app) as client:
        opening = launch(client).json()
        session = opening["session_id"]
        ready = finished(client, session, 1)
        assert ready["status"] == "ready"
        generator.release.clear()
        responses = [opening]
        actions = [f"자유 입력 {index} / 그대로 유지" for index in range(1, 6)]
        try:
            for action in actions[:-1]:
                responses.append(turn(client, session, action))
            assert status(client, session, 2)["status"] == "pending"
            assert status(client, session, 4)["status"] == "pending"
            saved(client, responses[-1])
            document = progress(database, opening)
            owner = database.playthroughs.find_one(run_key(opening))["user_id"]
            ready_doc = database.scene_images.find_one({"owner_id": owner})
            assert ready_doc is not None
            assert_snapshot(document["snapshot"], responses, actions[:-1], [1, 2, 2, 4, 4],
                            {1: ready_doc["id"]})
            current = turn(client, session, actions[-1])
            assert current["save"] == NOT_ATTEMPTED
            assert progress(database, opening) == document
            final = turn(client, session, "장면에서 마지막 결정을 내린다")
            assert final["save"] == ARCHIVED
            archive = database.clear_endings.find_one(run_key(opening))
            assert_snapshot(
                archive["snapshot"], [*responses, current, final],
                [*actions, "장면에서 마지막 결정을 내린다"], [1, 2, 2, 4, 4, 4, 4],
                {1: ready_doc["id"]},
            )
            assert database.scene_images.find_one({"_id": ready_doc["_id"]}) == ready_doc
            assert progress(database, opening) is None
            assert_confirmed(database, final)
        finally:
            generator.release.set()


@pytest.mark.parametrize("first_save", ["manual", "automatic"])
def test_be_94_08_first_success_replaces_only_same_guest_and_chapter(
    database, sources, monkeypatch, first_save,
):
    seed_sources(database, sources, 8)
    other_chapter = "qa_other_chapter"
    monkeypatch.setitem(main.CHAPTERS, other_chapter,
                        replace(main.CHAPTERS[CHAPTER], chapter_id=other_chapter))
    app = main.create_app(gm_transport=FakeGMTransport(decision(scene_id=2)))
    with TestClient(app) as client, TestClient(main.create_app()) as other:
        original = start(client)
        saved(client, original)
        isolated_guest = start(other)
        saved(other, isolated_guest)
        isolated_chapter = launch(client, other_chapter).json()
        saved(client, isolated_chapter)
        previous = progress(database, original)
        guest_record = progress(database, isolated_guest)
        chapter_record = progress(database, isolated_chapter)
        fresh = start(client)
        assert save_content(progress(database, fresh)) == save_content(previous)
        with monkeypatch.context() as patch:
            seen = fail_writes(patch, "progress_saves", lambda payload: "'snapshot'" in payload)
            rejected(save(client, fresh), 503, "save_failed")
        assert seen
        assert save_content(progress(database, fresh)) == save_content(previous)
        if first_save == "manual":
            saved(client, fresh)
            expected_turn = 1
        else:
            advanced = turn(client, fresh["session_id"])
            assert advanced["save"] == {"status": "saved", "operation": "automatic"}
            expected_turn = advanced["turn"]
        document = progress(database, fresh)
        assert document["playthrough_id"] == fresh["session_id"]
        assert document["turn"] == expected_turn
        assert progress(database, isolated_guest) == guest_record
        assert progress(database, isolated_chapter) == chapter_record
        assert database.progress_saves.count_documents({}) == 3
        rejected(save(client, original, turn=2), 409, "turn_mismatch")
        rejected(save(client, original), 409, "save_superseded")
        assert progress(database, fresh) == document


@pytest.mark.parametrize("previous", ["same", "none", "replacement"])
@pytest.mark.parametrize("scene", [1, 2])
def test_be_94_09_archive_final_snapshot_and_conditionally_delete(
    database, sources, previous, scene,
):
    seed_sources(database, sources, 8)
    gm = FakeGMTransport(decision(scene_id=scene, ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        if previous != "none":
            saved(client, opening)
        if previous == "replacement":
            fresh = start(client)
            saved(client, fresh)
        before = progress(database, opening)
        action = "결말을 마주한다"
        ending = turn(client, opening["session_id"], action)
        assert ending["save"] == ARCHIVED
        key = run_key(opening)
        assert database.clear_endings.count_documents(key) == 1
        archive = database.clear_endings.find_one(key)
        assert archive["ending_code"] == ending["ending"]
        assert_snapshot(archive["snapshot"], [opening, ending], [action], [1, 1 if scene == 1 else 2])
        assert progress(database, opening) == (before if previous == "replacement" else None)
        assert_confirmed(database, ending)
        rejected(save(client, opening), 409, "session_ended")


def test_be_94_10_two_workers_reject_delayed_turn_and_run_writes(database):
    gm = FakeGMTransport(decision(), decision(ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as first, TestClient(main.create_app()) as second:
        old = start(first)
        second.cookies.set(COOKIE, first.cookies[COOKIE])

        def race(left, right):
            barrier = Barrier(2, timeout=5)

            def submit(client, run):
                barrier.wait()
                return save(client, run)

            with ThreadPoolExecutor(2) as workers:
                requests = [workers.submit(submit, first, left), workers.submit(submit, second, right)]
                return [request.result(timeout=15) for request in requests]

        assert [response.status_code for response in race(old, old)] == [200, 200]
        assert database.progress_saves.count_documents({}) == 1
        advanced = turn(first, old["session_id"])
        saved(second, advanced)
        rejected(save(first, old), 409, "turn_mismatch")
        older_candidate = start(first)
        newest = start(second)
        older_result, newer_result = race(older_candidate, newest)
        assert newer_result.status_code == 200, newer_result.text
        assert older_result.status_code in {200, 409}, older_result.text
        if older_result.status_code == 409:
            rejected(older_result, 409, "save_superseded")
        current = progress(database, newest)
        assert current["playthrough_id"] == newest["session_id"]
        ending = turn(first, old["session_id"])
        assert ending["save"] == ARCHIVED
        assert progress(database, newest) == current
        rejected(save(second, advanced), 409, "session_ended")
        rejected(save(first, older_candidate), 409, "save_superseded")
        assert progress(database, newest) == current


def test_be_94_10_ending_in_flight_preserves_a_new_worker_save(database):
    received = Event()
    release = Event()
    gm = FakeGMTransport(decision(ending="test_ending"))

    async def delayed(system, context):
        received.set()
        assert await asyncio.to_thread(release.wait, 10)
        return await gm(system, context)

    with TestClient(main.create_app(gm_transport=delayed)) as first, TestClient(main.create_app()) as second:
        older = start(first)
        saved(first, older)
        second.cookies.set(COOKIE, first.cookies[COOKIE])
        with ThreadPoolExecutor(1) as worker:
            pending = worker.submit(turn, first, older["session_id"])
            try:
                assert received.wait(5)
                newer = start(second)
                saved(second, newer)
                document = progress(database, newer)
            finally:
                release.set()
            ending = pending.result(timeout=15)
        assert ending["save"] == ARCHIVED
        assert progress(database, newer) == document
        assert database.clear_endings.count_documents(run_key(older)) == 1


@pytest.mark.parametrize("operation", ["manual", "ending"])
def test_be_94_11_lost_write_acknowledgment_checks_the_saved_contents(
    database, monkeypatch, operation,
):
    gm = FakeGMTransport(decision(ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        with monkeypatch.context() as patch:
            if operation == "manual":
                seen = fail_writes(patch, "progress_saves",
                                   lambda payload: "'snapshot'" in payload, after=True)
                saved(client, opening)
            else:
                saved(client, opening)
                seen = fail_writes(patch, "clear_endings",
                                   lambda payload: "'snapshot'" in payload, after=True)
                ending = turn(client, opening["session_id"], "마지막 행동")
                assert ending["save"] == ARCHIVED
        assert len(seen) == 1
        if operation == "manual":
            document = progress(database, opening)
            assert_snapshot(document["snapshot"], [opening], [], [1])
            saved(client, opening)
            assert progress(database, opening) == document
            assert gm.calls == []
        else:
            key = run_key(opening)
            assert database.clear_endings.count_documents(key) == 1
            archive = database.clear_endings.find_one(key)
            assert_snapshot(archive["snapshot"], [opening, ending], ["마지막 행동"], [1, 2])
            assert progress(database, opening) is None
            assert_confirmed(database, ending)
            assert len(gm.calls) == 1


def test_be_94_11_recovers_published_save_before_allowing_its_cleanup(database, monkeypatch):
    gm = FakeGMTransport(decision(ending="test_ending"))
    with TestClient(main.create_app()) as original_worker:
        older = start(original_worker)
        saved(original_worker, older)
        current = start(original_worker)
        guest = original_worker.cookies[COOKIE]
        key = run_key(current)
        original = AsyncCollection.update_one
        interrupted = []

        async def update(collection, *args, **kwargs):
            if collection.name == "playthroughs" and database.progress_saves.find_one(key):
                interrupted.append(True)
                raise AutoReconnect("issue 94 success evidence write unavailable")
            return await original(collection, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(AsyncCollection, "update_one", update)
            rejected(save(original_worker, current), 503, "save_failed")
        assert interrupted
        published = progress(database, current)
        assert published["playthrough_id"] == current["session_id"]
        assert_snapshot(published["snapshot"], [current], [], [1])

    with TestClient(main.create_app(gm_transport=gm)) as restarted:
        restarted.cookies.set(COOKIE, guest)
        saved(restarted, current)
        ending = turn(restarted, current["session_id"])
        assert ending["save"] == ARCHIVED
        assert progress(database, current) is None
        rejected(save(restarted, older), 409, "save_superseded")
        assert database.clear_endings.count_documents(key) == 1
        assert len(gm.calls) == 1


def test_be_94_11_lost_archive_ack_with_different_snapshot_cannot_remove_progress(
    database, monkeypatch,
):
    gm = FakeGMTransport(decision(ending="test_ending"))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        saved(client, opening)
        previous = progress(database, opening)
        key = run_key(opening)

        def change_published_content():
            result = database.clear_endings.update_one(
                key, {"$set": {"snapshot.history.0.narrative": "확인할 수 없는 지문"}},
            )
            assert result.modified_count == 1

        with monkeypatch.context() as patch:
            seen = fail_writes(
                patch, "clear_endings", lambda payload: "'snapshot'" in payload,
                after=True, after_write=change_published_content,
            )
            ending = turn(client, opening["session_id"])
        assert len(seen) == 1
        turn_failure(ending, "ending", "archive")
        assert_confirmed(database, ending)
        assert progress(database, opening) == previous
        assert database.clear_endings.count_documents(key) == 1
        assert len(gm.calls) == 1


def test_be_94_03_be_94_12_previous_save_records_and_read_contract(database):
    database.chapters.insert_one({"chapter_id": CHAPTER, "image_style_id": "stained-glass"})
    app = app_with(Generator(), turns=[decision(scene_id=1), decision(scene_id=1, ending="test_ending")])
    with TestClient(app) as client:
        opening = launch(client).json()
        session = opening["session_id"]
        ready = finished(client, session, 1)
        assert ready["status"] == "ready"
        image = client.get(f"{path(session, 1)}/content")
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/png"
        second = turn(client, session)
        assert second["save"] == NOT_ATTEMPTED
        key = run_key(opening)
        previous_turn_history = database.playthroughs.find_one(key)["turn_history"]
        database.play_logs.insert_many(previous_turn_history)
        database.playthroughs.update_one(key, {"$unset": {"run_order": "", "turn_history": ""}})
        database.play_logs.update_one(key, {"$unset": {"payload.report": ""}})
        previous_turn_log = database.play_logs.find_one(key)
        final = turn(client, session)
        assert final["report"]["stats"] == final["stats"]
        assert database.play_logs.find_one(key) == previous_turn_log
        listed = client.get(ENDINGS)
        assert listed.status_code == 200
        assert [item["session_id"] for item in listed.json()["items"]] == [session]
        database.clear_endings.update_one(key, {"$unset": {"snapshot": ""}})
        assert client.get(ENDINGS).json() == listed.json()
        assert status(client, session, 1) == ready
        assert client.get(f"{path(session, 1)}/content").content == image.content

        previous_run = launch(client).json()
        database.playthroughs.update_one(run_key(previous_run), {
            "$set": {"user_id": "anonymous"}, "$unset": {"run_order": ""},
        })
        rejected(save(client, previous_run), 404, "session_not_found")
        assert database.progress_saves.count_documents({"user_id": "anonymous"}) == 0


def test_be_94_11_restarts_archive_after_ending_turn_response_is_lost(database, monkeypatch):
    from datetime import UTC, datetime

    gm = FakeGMTransport(decision(ending="test_ending"))
    app = main.create_app(gm_transport=gm)

    async def lose_response(*args, **kwargs):
        raise RuntimeError("issue 94 crash after turn commit")

    with TestClient(app, raise_server_exceptions=False) as client:
        opening = start(client)
        saved(client, opening)
        with monkeypatch.context() as patch:
            patch.setattr(main, "after_turn_confirmed", lose_response)
            response = client.post(TURN, json={
                "session_id": opening["session_id"], "player_input": "마지막 행동",
            })
            assert response.status_code == 500
        cookie = client.cookies[COOKIE]
        assert database.playthroughs.find_one(run_key(opening))["pending_ending_archive"] == 2
        assert progress(database, opening) is not None
        assert database.clear_endings.count_documents(run_key(opening)) == 0

    restarted = main.create_app()
    with TestClient(restarted, cookies={COOKIE: cookie}) as client:
        client.portal.call(restarted.state.game_sessions.recover_pending_endings, datetime.now(UTC))
        archive = database.clear_endings.find_one(run_key(opening))
        assert archive["snapshot"]["history"][0]["player_input"] == "마지막 행동"
        assert progress(database, opening) is None
        assert "pending_ending_archive" not in database.playthroughs.find_one(run_key(opening))
        assert client.get(ENDINGS).json()["items"][0]["session_id"] == opening["session_id"]
    assert len(gm.calls) == 1


def test_be_94_10_helped_turn_preserves_log_after_following_turn(database, monkeypatch):
    registered = Event()
    release = Event()
    original = AsyncCollection.update_one
    intercepted = False

    async def delay_commit(collection, query, update, *args, **kwargs):
        nonlocal intercepted
        if collection.name == "playthroughs" and query.get("state.turn") == 1 and not intercepted:
            intercepted = True
            registered.set()
            assert await asyncio.to_thread(release.wait, 10)
        return await original(collection, query, update, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "update_one", delay_commit)
    app_a = main.create_app(gm_transport=FakeGMTransport(decision(scene_id=1)))
    app_b = main.create_app(gm_transport=FakeGMTransport(decision(scene_id=1)))
    with TestClient(app_a) as first, TestClient(app_b) as second:
        opening = start(first)
        session_id = opening["session_id"]
        second.cookies.set(COOKIE, first.cookies[COOKIE])
        with ThreadPoolExecutor(1) as worker:
            first_turn = worker.submit(turn, first, session_id, "첫 행동")
            try:
                assert registered.wait(5)
                following = turn(second, session_id, "둘째 행동")
                assert following["turn"] == 3
            finally:
                release.set()
            assert first_turn.result(timeout=15)["turn"] == 2
        assert_confirmed(database, following)
        saved(second, following)
        history = progress(database, following)["snapshot"]["history"]
        assert [entry["player_input"] for entry in history] == ["첫 행동", "둘째 행동", None]


def test_be_96_turn_in_separate_collection_recovers_with_unconfirmed_log(database):
    gm = FakeGMTransport(decision(scene_id=1), decision(scene_id=2))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        turn(client, opening["session_id"], "확정한 행동")
        key = run_key(opening)
        previous = database.playthroughs.find_one(key)["turn_history"]
        database.play_logs.insert_many(previous)
        database.play_logs.insert_one({**key, "turn_number": 3})
        database.playthroughs.update_one(key, {"$unset": {"turn_history": ""}})

        recovered = turn(client, opening["session_id"], "다시 선택한 행동")
        assert recovered["turn"] == 3
        assert_confirmed(database, recovered)
        history = database.playthroughs.find_one(key)["turn_history"]
        assert [log["player_input"] for log in history] == ["확정한 행동", "다시 선택한 행동"]
        assert database.play_logs.count_documents(key) == 2
        saved(client, recovered)
        assert [entry["player_input"] for entry in progress(database, recovered)["snapshot"]["history"]] == [
            "확정한 행동", "다시 선택한 행동", None,
        ]


def test_be_96_maximum_turn_history_fits_mongo_document(database, monkeypatch):
    from bson import BSON

    monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(main.CHAPTERS[CHAPTER], max_turn=20))
    gm = FakeGMTransport(*(decision(narrative="광장의 사람들은 소식을 기다린다. " * 80) for _ in range(19)))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        for _ in range(19):
            result = turn(client, opening["session_id"], "가" * 500)
        key = run_key(opening)
        row = database.playthroughs.find_one(key)
        assert result["turn"] == 20 and result["save"] == ARCHIVED
        assert len(row["turn_history"]) == 19
        assert len(BSON.encode(row)) < MAX_BSON_DOCUMENT_BYTES
        assert database.play_logs.count_documents(key) == 0
