"""Approved BE-92 cases at the HTTP, MongoDB and image transport boundaries."""

import json
from base64 import b64encode
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import pytest
from bson.code import Code
from fastapi.testclient import TestClient
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import AutoReconnect, OperationFailure

from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision, turn
from test_persona import candidate
from test_scene_images_api import (
    COOKIE,
    PNG,
    WEBP,
    Generator,
    _use_test_style_prompts,
    _write_style,
    app_with,
    empty_database as database,
    finished,
    image_record,
    launch,
    main,
    style_prompts,
)

GLASS = "stained-glass"
INK = "ink-wash"
GLASS_TEXT = "Opaque glass panes."
INK_TEXT = "Diffuse ink wash."
MISSING = object()
NOT_FOUND = {"detail": "지원하지 않는 챕터입니다."}
INVALID = {"detail": "챕터 이미지 설정을 사용할 수 없습니다."}
UNAVAILABLE = {"detail": "챕터 설정을 일시적으로 조회할 수 없습니다."}


@pytest.fixture
def prompts(monkeypatch, style_prompts):
    _use_test_style_prompts(monkeypatch, style_prompts)
    return style_prompts


def register(database, style=INK, chapter=CHAPTER):
    document = {
        "chapter_id": chapter,
        "title": "MongoDB title override",
        "image_era": "MongoDB era override",
        "image_place": "MongoDB place override",
        "image_rules": ["MongoDB rules override"],
    }
    if style is not MISSING:
        document["image_style_id"] = style
    database.chapters.replace_one({"chapter_id": chapter}, document, upsert=True)


def start_app(generator, *openings, turns=()):
    opening = FakeGMTransport(*openings)
    return main.create_app(
        opening_transport=opening,
        gm_transport=FakeGMTransport(*turns),
        scene_image_generator=generator,
    ), opening


def reject_start(client, chapter, status, detail, opening, database=None):
    response = client.post(START, json={"chapter_id": chapter})
    assert (response.status_code, response.json()) == (status, detail)
    assert "set-cookie" not in response.headers
    assert not opening.calls
    if database is not None:
        assert database.playthroughs.count_documents({}) == 0
        assert database.users.count_documents({}) == 0
        assert database.scene_images.count_documents({}) == 0


def assert_snapshot(record, style):
    assert record["image_style_id"] == style
    assert record["jobs"]["1"]["input"]["image_style_id"] == style


def assert_unavailable(scene, entry):
    assert scene == {"entry_turn": entry, "status": "fallback", "reason": "unavailable"}


def set_scene_fields(database, session_id, **values):
    database.playthroughs.update_one(
        {"playthrough_id": session_id},
        {"$set": {f"scene_images.{key}": value for key, value in values.items()}},
    )


def requeue_first(database, session_id, **changes):
    record = image_record(database, session_id)
    job = record["jobs"]["1"]
    job.update(status="queued", claim=None, image_id=None)
    for field, value in changes.items():
        if value is MISSING:
            job["input"].pop(field, None)
        else:
            job["input"][field] = value
    # Requeue with a new narrative so the original completed image cannot
    # satisfy the request before the generator observes the selected style.
    job["input"]["narrative"] = "A new pending request."
    set_scene_fields(database, session_id, **{
        "jobs.1": job, "next_work_at": datetime.now(timezone.utc),
    })


def test_be_92_01_start_inserts_chapter_style_snapshot(database, prompts, monkeypatch):
    other = "test-london"
    local = main.CHAPTERS[CHAPTER]
    monkeypatch.setitem(main.CHAPTERS, other, replace(
        local, chapter_id=other, image_era="1666", image_place="London",
        image_rules=("Wool coat",),
    ))
    cases = ((CHAPTER, INK), (other, GLASS))
    for chapter, style in cases:
        register(database, style, chapter)
    inserts = []
    original = AsyncCollection.insert_one

    async def capture(collection, document, *args, **kwargs):
        if collection.name == "playthroughs":
            inserts.append(deepcopy(document))
        return await original(collection, document, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "insert_one", capture)
    generator = Generator()
    app, opening = start_app(generator, candidate(scene_id=1), candidate(scene_id=1))
    with TestClient(app) as client:
        for index, (chapter, style) in enumerate(cases):
            response = launch(client, chapter)
            body = response.json()
            assert body["chapter_id"] == chapter
            assert {"session_id", "turn", "narrative", "report", "scene_image"} <= body.keys()
            assert "image_style_id" not in json.dumps(body)
            assert "MongoDB title override" not in response.text
            assert inserts[index]["playthrough_id"] == body["session_id"]
            assert_snapshot(inserts[index]["scene_images"], style)
            assert_snapshot(image_record(database, body["session_id"]), style)
            assert finished(client, body["session_id"], 1)["status"] == "ready"
            request = generator.calls[index]
            config = main.CHAPTERS[chapter]
            assert (request.input.era, request.input.place) == (config.image_era, config.image_place)
            assert tuple(request.image_rules) == tuple(config.image_rules)
    assert len(inserts) == len(generator.calls) == 2
    for system, context in opening.calls:
        assert "MongoDB title override" not in system
        assert "MongoDB title override" not in json.dumps(context)


def test_be_92_02_unsupported_chapter_without_database(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    app, opening = start_app(None, candidate(scene_id=1))
    with TestClient(app) as client:
        reject_start(client, "unsupported-chapter", 404, NOT_FOUND, opening)


@pytest.mark.parametrize("chapter,enabled", [
    ("unsupported-chapter", True), ("unsupported-chapter", False), (CHAPTER, True),
])
def test_be_92_02_reject_unsupported_or_unregistered(database, chapter, enabled):
    generator = Generator() if enabled else None
    app, opening = start_app(generator, candidate(scene_id=1))
    with TestClient(app) as client:
        reject_start(client, chapter, 404, NOT_FOUND, opening, database)
    assert generator is None or not generator.calls


@pytest.mark.parametrize("style", [
    MISSING, None, 23, Code(INK), " ink-wash", "../private", "absent-style", "escaping", "broken",
], ids=["missing", "null", "number", "bson-code", "space", "syntax", "absent-file", "escaping", "bad-text"])
def test_be_92_03_reject_unavailable_style(database, prompts, style, monkeypatch):
    directory = prompts[0] / "styles"
    if style == "escaping":
        outside = prompts[0] / "private.md"
        _write_style(outside, "Private style text.")
        link = directory / "escaping.md"
        try:
            link.symlink_to(outside)
        except OSError:
            # Windows may deny symlink creation. Exercise the resolved path instead.
            _write_style(link, "Private style text.")
            resolve = Path.resolve

            def resolve_outside(path, *args, **kwargs):
                return resolve(outside if path == link else path, *args, **kwargs)

            monkeypatch.setattr(Path, "resolve", resolve_outside)
    if style == "broken":
        (directory / "broken.md").write_text("```text\nUnclosed private style", encoding="utf-8")
    register(database, style)
    generator = Generator()
    app, opening = start_app(generator, candidate(scene_id=1))
    with TestClient(app) as client:
        reject_start(client, CHAPTER, 500, INVALID, opening, database)
    assert not generator.calls


def test_be_92_04_start_openapi_uses_existing_error_model(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    with TestClient(main.create_app()) as client:
        responses = client.get("/openapi.json").json()["paths"][START]["post"]["responses"]
    for status in ("500", "503"):
        assert responses[status]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/Error",
        }


def test_be_92_04_start_retries_chapter_read_after_failure(database, prompts, monkeypatch):
    register(database)
    reads = []
    original = AsyncCollection.find_one

    async def fail_once(collection, query, *args, **kwargs):
        if collection.name == "chapters":
            reads.append(query)
            if len(reads) == 1:
                raise AutoReconnect("Private storage exception")
        return await original(collection, query, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "find_one", fail_once)
    generator = Generator()
    app, opening = start_app(generator, candidate(scene_id=1))
    with TestClient(app) as client:
        reject_start(client, CHAPTER, 503, UNAVAILABLE, opening, database)
        assert not generator.calls
        session = launch(client).json()["session_id"]
        assert_snapshot(image_record(database, session), INK)
    assert [query["chapter_id"] for query in reads] == [CHAPTER, CHAPTER]
    assert len(opening.calls) == 1


def play_without_images(client, monkeypatch):
    original = AsyncCollection.find_one

    async def forbid_lookup(collection, *args, **kwargs):
        assert collection.name != "chapters"
        return await original(collection, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "find_one", forbid_lookup)
    opening = launch(client).json()
    assert_unavailable(opening["scene_image"], 1)
    advanced = turn(client, opening["session_id"])
    assert (advanced["turn"], advanced["scene_id"]) == (2, 2)
    assert_unavailable(advanced["scene_image"], 1)
    return opening["session_id"]


def test_be_92_05_memory_play_does_not_need_style_lookup(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    with TestClient(app_with(None, turns=[decision(scene_id=2)])) as client:
        play_without_images(client, monkeypatch)


def test_be_92_05_disabled_generator_does_not_need_style_lookup(database, monkeypatch):
    with TestClient(app_with(None, turns=[decision(scene_id=2)])) as client:
        session = play_without_images(client, monkeypatch)
        images = image_record(database, session)
        assert all(job["status"] == "fallback" for job in images["jobs"].values())
        assert images["reserved_requests"] == 0
        assert images.get("next_work_at") is None


def test_be_92_06_chapter_updates_do_not_change_existing_work(database, prompts, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    register(database)
    generator = Generator()
    new_opening = candidate(scene_id=1, narrative="A newly started session.")

    async def change_after_resolution(*args):
        register(database, GLASS)
        return json.dumps(candidate(scene_id=1))

    app = main.create_app(
        opening_transport=change_after_resolution,
        gm_transport=FakeGMTransport(decision(scene_id=2)),
        scene_image_generator=generator,
    )
    with TestClient(app) as client:
        session = launch(client).json()["session_id"]
        assert_snapshot(image_record(database, session), INK)
        assert database.chapters.find_one({"chapter_id": CHAPTER})["image_style_id"] == GLASS
        assert finished(client, session, 1)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)

    requeue_first(database, session)
    restarted = app_with(generator, openings=[new_opening], turns=[decision(scene_id=2)])
    with TestClient(restarted, cookies={COOKIE: cookie}) as client:
        assert finished(client, session, 1)["status"] == "ready"
        assert generator.calls[-1].image_style_id == INK
        latest = launch(client).json()["session_id"]
        assert_snapshot(image_record(database, latest), GLASS)
        assert finished(client, latest, 1)["status"] == "ready"
        database.chapters.delete_one({"chapter_id": CHAPTER})
        assert turn(client, session)["scene_entry_turn"] == 2
        assert finished(client, session, 2)["status"] == "ready"
        previous = image_record(database, session)
        assert_snapshot(previous, INK)
        assert previous["jobs"]["2"]["input"]["image_style_id"] == INK
        assert generator.calls[-1].image_style_id == INK
        rejected = client.post(START, json={"chapter_id": CHAPTER})
        assert (rejected.status_code, rejected.json()) == (404, NOT_FOUND)
        assert database.playthroughs.count_documents({}) == 2


def test_be_92_07_only_committed_scene_transitions_enqueue_work(database, prompts, monkeypatch, seed_image_stages):
    seed_image_stages(database, {3: "development"})
    register(database)
    generator = Generator()
    transition = decision(scene_id=2)
    app = app_with(generator, turns=[
        decision(scene_id=1), transition, transition,
        decision(scene_id=2, ending="test_ending", narrative="마지막 선택의 결과가 펼쳐진다."),
    ])
    with TestClient(app, raise_server_exceptions=False) as client:
        session = launch(client).json()["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        assert turn(client, session)["scene_entry_turn"] == 1
        previous = image_record(database, session)
        assert set(previous["jobs"]) == {"1"}
        original = AsyncCollection.update_one
        failures = []

        async def fail_confirmation(collection, query, update, *args, **kwargs):
            updates = update if isinstance(update, list) else [update]
            confirms_turn = any("state" in stage.get("$set", {}) for stage in updates)
            if collection.name == "playthroughs" and query.get("playthrough_id") == session and confirms_turn:
                failures.append(query)
                raise OperationFailure("Simulated failure before confirmation")
            return await original(collection, query, update, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(AsyncCollection, "update_one", fail_confirmation)
            rejected = client.post(TURN, json={"session_id": session, "player_input": "이동한다"})
            assert rejected.status_code == 500
        assert len(failures) == 1
        assert image_record(database, session) == previous
        assert [log["turn_number"] for log in database.playthroughs.find_one(
            {"playthrough_id": session},
        )["turn_history"]] == [2]
        assert turn(client, session, "이동한다")["scene_entry_turn"] == 3
        assert finished(client, session, 3)["status"] == "ready"
        terminal = turn(client, session)
        assert terminal["ending_scene_entry_turn"] == 4
        assert finished(client, session, 4)["status"] == "ready"
        record = image_record(database, session)
        assert record["current_entry_turn"] == 4
        assert set(record["jobs"]) == {"1", "3", "4"}
        assert record["jobs"]["3"]["input"]["image_style_id"] == INK
    assert len(generator.calls) == 3


@pytest.mark.parametrize("style", [MISSING, None, "missing-style"], ids=["legacy", "null", "unknown"])
def test_be_92_08_existing_round_style_absence_and_corruption(database, prompts, style):
    register(database)
    generator = Generator()
    with TestClient(app_with(generator, turns=[decision(scene_id=2, ending="test_ending")])) as client:
        session = launch(client).json()["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        if style is MISSING:
            database.playthroughs.update_one(
                {"playthrough_id": session},
                {"$unset": {"scene_images.image_style_id": "", "scene_images.jobs.1.input.image_style_id": ""}},
            )
        else:
            set_scene_fields(database, session, image_style_id=style)
        terminal = turn(client, session)
        assert terminal["ending"] == "test_ending"
        assert terminal["ending_scene_entry_turn"] == 2
        assert database.clear_endings.count_documents({"playthrough_id": session}) == 1
        record = image_record(database, session)
        if style is MISSING:
            assert finished(client, session, 2)["status"] == "ready"
            assert "image_style_id" not in record
            assert "image_style_id" not in record["jobs"]["1"]["input"]
            assert record["jobs"]["2"]["input"]["image_style_id"] == GLASS
        else:
            assert_unavailable(terminal["scene_image"], 2)
            assert record["jobs"]["2"]["status"] == "fallback"
            assert record["reserved_requests"] == 1
    assert len(generator.calls) == (2 if style is MISSING else 1)


def test_be_92_08_existing_queued_job_without_style_uses_code_default(database, prompts):
    register(database)
    with TestClient(app_with(Generator())) as client:
        session = launch(client).json()["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    requeue_first(database, session, image_style_id=MISSING)
    restarted = Generator()
    with TestClient(app_with(restarted), cookies={COOKIE: cookie}) as client:
        assert finished(client, session, 1)["status"] == "ready"
    assert len(restarted.calls) == 1
    assert restarted.calls[0].image_style_id == GLASS
    record = image_record(database, session)
    assert record["image_style_id"] == INK
    assert "image_style_id" not in record["jobs"]["1"]["input"]


@pytest.mark.parametrize("changes", [
    {"image_style_id": None},
    {"image_style_id": "../invalid"},
    {"image_style_id": "absent-style"},
    {"chapter_id": "removed-chapter"},
], ids=["null", "invalid", "unavailable", "removed"])
def test_be_92_09_bad_queued_job_does_not_touch_other_results(database, prompts, monkeypatch, changes, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    register(database)
    with TestClient(app_with(Generator(), turns=[decision(scene_id=2)])) as client:
        session = launch(client).json()["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        turn(client, session)
        ready = finished(client, session, 2)
        assert ready["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    requeue_first(database, session, **changes)
    original = AsyncCollection.find_one
    cache_reads = []

    async def track_cache(collection, query, *args, **kwargs):
        if collection.name == "scene_images" and "input_hash" in query:
            cache_reads.append(query)
        return await original(collection, query, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "find_one", track_cache)
    previous = image_record(database, session)
    restarted = Generator()
    with TestClient(app_with(restarted), cookies={COOKIE: cookie}) as client:
        assert_unavailable(finished(client, session, 1), 1)
        content = client.get(ready["image_url"])
        assert (content.status_code, content.content) == (200, PNG)
    record = image_record(database, session)
    assert record["jobs"]["2"] == previous["jobs"]["2"]
    assert record["jobs"]["1"]["claim"] is None
    assert record["reserved_requests"] == previous["reserved_requests"]
    assert not cache_reads and not restarted.calls


def test_be_92_10_provider_uses_saved_style_and_cache_uses_body(database, prompts, monkeypatch, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    _write_style(prompts[0] / "styles" / "ink-alias.md", INK_TEXT)
    register(database)
    requests = []
    http_client = httpx.AsyncClient

    def capture(request):
        assert request.url.host == "provider.example"
        requests.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": b64encode(WEBP).decode()}]})

    def client_factory(*args, **kwargs):
        return http_client(*args, **kwargs, transport=httpx.MockTransport(capture))

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.example/v1/")
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare")
    app = main.create_app(
        opening_transport=FakeGMTransport(*[candidate(scene_id=1)] * 3),
        gm_transport=FakeGMTransport(decision(scene_id=2)),
    )
    with TestClient(app) as client:
        first = launch(client).json()["session_id"]
        assert finished(client, first, 1)["status"] == "ready"
        register(database, "ink-alias")
        alias = launch(client).json()["session_id"]
        assert finished(client, alias, 1)["status"] == "ready"
        original_job = image_record(database, first)["jobs"]["1"]
        reused = image_record(database, alias)
        assert reused["reserved_requests"] == 0
        assert reused["jobs"]["1"]["image_id"] == original_job["image_id"]
        assert len(requests) == 1

        register(database, GLASS)
        turn(client, first)
        assert finished(client, first, 2)["status"] == "ready"
        different = launch(client).json()["session_id"]
        assert finished(client, different, 1)["status"] == "ready"
        separate = image_record(database, different)
        assert separate["reserved_requests"] == 1
        assert separate["jobs"]["1"]["claim"]["input_hash"] != original_job["claim"]["input_hash"]
        assert separate["jobs"]["1"]["image_id"] != original_job["image_id"]

    assert [request.url.path for request in requests] == [
        "/v1/images/generations", "/v1/images/edits", "/v1/images/generations",
    ]
    edit = requests[1]
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + edit.headers["content-type"].encode() + b"\r\n\r\n" + edit.content,
    )
    fields = {}
    images = []
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name.startswith("image"):
            images.append((name, part.get_content_type(), part.get_payload(decode=True)))
        else:
            fields[name] = part.get_content()
    assert images == [("image[]", "image/webp", WEBP)]
    for payload, expected, other in (
        (json.loads(requests[0].content), INK_TEXT, GLASS_TEXT),
        (fields, INK_TEXT, GLASS_TEXT),
        (json.loads(requests[2].content), GLASS_TEXT, INK_TEXT),
    ):
        prompt = payload["prompt"]
        assert f"Required visual style:\n{expected}\n" in prompt
        assert prompt.count(expected) == 1
        assert other not in prompt


@pytest.mark.parametrize("recover", [True, False], ids=["saved-image", "expired"])
def test_be_92_11_claim_recovery_and_completed_reads_ignore_bad_style(database, prompts, recover):
    register(database)
    with TestClient(app_with(Generator(), turns=[decision(scene_id=1, ending="test_ending")])) as client:
        archived = launch(client).json()["session_id"]
        assert finished(client, archived, 1)["status"] == "ready"
        turn(client, archived)
        assert finished(client, archived, 2)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    blocked = Generator(blocked=True)
    with TestClient(
        app_with(blocked, openings=[candidate(scene_id=1, narrative="A unique pending image.")]),
        cookies={COOKIE: cookie},
    ) as client:
        session = launch(client).json()["session_id"]
        assert blocked.received.wait(5)
        claim = image_record(database, session)["jobs"]["1"]["claim"]

    expired = datetime.now(timezone.utc) - timedelta(seconds=1)
    set_scene_fields(database, session, **{
        "image_style_id": "absent-style",
        "jobs.1.input.image_style_id": "absent-style",
        "jobs.1.claim.expires_at": expired,
        "next_work_at": expired,
    })
    set_scene_fields(database, archived, **{
        "image_style_id": "absent-style", "jobs.1.input.image_style_id": "absent-style",
    })
    if recover:
        owner = database.playthroughs.find_one({"playthrough_id": session})["user_id"]
        existing = database.scene_images.find_one({"owner_id": owner})
        # Seed the artifact left by a worker that saved bytes before recording completion.
        database.scene_images.insert_one({
            **{key: existing[key] for key in ("owner_id", "content_hash", "data", "media_type")},
            "id": f"recovery-{session}",
            "input_hash": claim["input_hash"],
        })
    restarted = Generator()
    with TestClient(app_with(restarted), cookies={COOKIE: cookie}) as client:
        result = finished(client, session, 1)
        if recover:
            assert result["status"] == "ready"
            assert image_record(database, session)["jobs"]["1"]["image_id"] == f"recovery-{session}"
        else:
            assert result == {"entry_turn": 1, "status": "fallback", "reason": "generation_failed"}
        assert finished(client, archived, 1)["status"] == "ready"
        ready = finished(client, archived, 2)
        assert ready["status"] == "ready"
        content = client.get(ready["image_url"])
        assert (content.status_code, content.content) == (200, PNG)
        endings = client.get("/api/game/endings").json()["items"]
        assert [item["scene_image"] for item in endings if item["session_id"] == archived] == [ready]
    assert not restarted.calls
    assert image_record(database, session)["reserved_requests"] == 1
