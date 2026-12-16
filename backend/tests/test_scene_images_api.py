"""Approved issue #86 cases across the HTTP and persistence boundaries."""

import asyncio
import hashlib
import os
from base64 import b64decode
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from struct import pack
from threading import Event
from time import monotonic, sleep
from uuid import uuid4
from zlib import crc32

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from app import main
from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision, turn
from test_persona import candidate

COOKIE = "history_rpg_guest"
PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
JPEG = b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAQTGF2YzYyLjExLjEwMAD/2wBDAAgEBAQEBAUFBQUFBQYGBgYGBgYGBgYGBgYH"
    "BwcICAgHBwcGBgcHCAgICAkJCQgICAgJCQoKCgwMCwsODg4RERT/xABMAAEBAAAAAAAAAAAAAAAAAAAABgEBAQAAAAAA"
    "AAAAAAAAAAAABgcQAQAAAAAAAAAAAAAAAAAAAAARAQAAAAAAAAAAAAAAAAAAAAD/wAARCAAQABADASIAAhEAAxEA/9oA"
    "DAMBAAIRAxEAPwCLAE1/f//Z"
)
WEBP = b64decode("UklGRjwAAABXRUJQVlA4IDAAAADQAQCdASoQABAAAgA0JaACdLoB+AADsAD+8Oj3/yC5YXXI1/8gP+QH/ID/+PIAAAA=")


def png_with_invalid_compressed_data():
    offset = PNG.index(b"IDAT")
    length = int.from_bytes(PNG[offset - 4:offset], "big")
    chunk = b"IDAT" + bytes(length)
    return PNG[:offset] + chunk + pack(">I", crc32(chunk)) + PNG[offset + len(chunk) + 4:]


@dataclass(frozen=True)
class GeneratedFixture:
    data: bytes = PNG
    media_type: str = "image/png"


class Generator:
    def __init__(self, *results, blocked=False):
        self.results = iter(results)
        self.calls = []
        self.received = Event()
        self.release = Event()
        self.returned = Event()
        if not blocked:
            self.release.set()

    async def generate(self, request):
        self.calls.append(request)
        self.received.set()
        while not self.release.is_set():
            await asyncio.sleep(0.01)
        result = next(self.results, GeneratedFixture())
        if isinstance(result, Exception):
            raise result
        self.returned.set()
        return result


@pytest.fixture
def database(monkeypatch):
    uri = os.environ.get("DB_TEST_URI")
    if not uri:
        pytest.skip("Set DB_TEST_URI to run the MongoDB integration tests.")
    name = f"history_rpg_test_scene_images_{uuid4().hex}"
    monkeypatch.setenv("DB_URI", uri)
    monkeypatch.setenv("DB_NAME", name)
    with MongoClient(uri, serverSelectionTimeoutMS=2500) as mongo:
        mongo.admin.command("ping")
        try:
            yield mongo[name]
        finally:
            mongo.drop_database(name)


def app_with(generator, *, openings=None, turns=()):
    return main.create_app(
        opening_transport=FakeGMTransport(*(openings or [candidate(scene_id=1)])),
        gm_transport=FakeGMTransport(*turns),
        scene_image_generator=generator,
    )


def launch(client, chapter=CHAPTER):
    response = client.post(START, json={"chapter_id": chapter})
    assert response.status_code == 200
    return response


def path(session_id, entry_turn):
    return f"/api/game/sessions/{session_id}/scene-images/{entry_turn}"


def status(client, session_id, entry_turn):
    response = client.get(path(session_id, entry_turn))
    assert response.status_code == 200
    assert response.json()["session_id"] == session_id
    assert response.json()["scene_image"]["entry_turn"] == entry_turn
    return response.json()["scene_image"]


def finished(client, session_id, entry_turn):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        image = status(client, session_id, entry_turn)
        if image["status"] != "pending":
            return image
        sleep(0.04)
    pytest.fail(f"Image did not finish for entry turn {entry_turn}")


def image_record(database, session_id):
    return database.playthroughs.find_one({"playthrough_id": session_id})["scene_images"]


def test_be08_openapi_exposes_read_contract_and_discriminated_status(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    schema = main.create_app().openapi()
    status_path = path("{session_id}", "{entry_turn}")
    assert {START, TURN, status_path, f"{status_path}/content", "/api/game/endings"} <= schema["paths"].keys()
    assert {"200", "404", "422"} <= schema["paths"][status_path]["get"]["responses"].keys()
    content_response = schema["paths"][f"{status_path}/content"]["get"]["responses"]["200"]
    assert {"image/png", "image/jpeg", "image/webp"} <= content_response["content"].keys()
    components = schema["components"]["schemas"]
    scene_image = components["SceneImageState"]["properties"]["scene_image"]
    assert scene_image["discriminator"]["propertyName"] == "status"
    assert set(scene_image["discriminator"]["mapping"]) == {"pending", "ready", "fallback"}
    for endpoint in (START, TURN):
        success = schema["paths"][endpoint]["post"]["responses"]["200"]
        model = success["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
        assert {
            "session_id", "turn", "narrative", "persona", "stats", "report",
            "scene_entry_turn", "scene_image",
        } <= components[model]["properties"].keys()


def test_be09_memory_mode_keeps_playing_without_images(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    with TestClient(main.create_app()) as client:
        opening = launch(client).json()
        assert opening["scene_image"] == {
            "entry_turn": 1, "status": "fallback", "reason": "unavailable",
        }
        assert turn(client, opening["session_id"])["turn"] == 2
        assert client.get("/api/game/endings").json() == {"items": []}


def test_be01_be02_scene_input_tracks_entry_and_same_scene_reuses_it(database):
    generator = Generator()
    turns = (
        decision(scene_id=1, narrative="같은 장면의 후속 서사"),
        decision(scene_id=2, narrative="새 장면에 들어섰다"),
        decision(scene_id=1, narrative="처음 장면으로 돌아왔다"),
    )
    with TestClient(app_with(generator, turns=turns)) as client:
        opening = launch(client).json()
        session_id = opening["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
        same = turn(client, session_id)
        assert same["scene_entry_turn"] == 1
        assert set(image_record(database, session_id)["jobs"]) == {"1"}

        for entry in (3, 4):
            changed = turn(client, session_id)
            assert changed["scene_entry_turn"] == entry
            assert finished(client, session_id, entry)["status"] == "ready"

    assert len(generator.calls) == 3
    for request, expected in zip(generator.calls, [opening, turns[1], turns[2]], strict=True):
        assert request.input.chapter_id == CHAPTER
        assert request.input.scene_id == expected["scene_id"]
        assert request.input.narrative == expected["narrative"]
        assert request.input.era and request.input.place
        assert {attribute.key: attribute.value for attribute in request.input.persona} == {
            "비밀": "빚"
        }


def test_be01_each_chapter_supplies_its_own_image_rules(database, monkeypatch):
    original = main.CHAPTERS[CHAPTER]
    variants = (
        ("test_london", "1666", "런던", ("모직 망토", "목조 가옥", "양철 등잔")),
        ("test_kyoto", "1867", "교토", ("무명 기모노", "마치야", "종이 우산")),
    )
    for chapter, era, place, rules in variants:
        monkeypatch.setitem(main.CHAPTERS, chapter, replace(
            original, chapter_id=chapter, image_era=era, image_place=place, image_rules=rules,
        ))
    generator = Generator()
    openings = [candidate(scene_id=1, narrative=f"{place}의 입구") for _, _, place, _ in variants]
    turns = [decision(scene_id=2, narrative=f"{place}의 골목") for _, _, place, _ in variants]
    with TestClient(app_with(generator, openings=openings, turns=turns)) as client:
        for chapter, _, _, _ in variants:
            session_id = launch(client, chapter).json()["session_id"]
            assert finished(client, session_id, 1)["status"] == "ready"
            turn(client, session_id)
            assert finished(client, session_id, 2)["status"] == "ready"
    for index, (chapter, era, place, rules) in enumerate(variants):
        for request, result in zip(generator.calls[index * 2:index * 2 + 2], (openings[index], turns[index]), strict=True):
            assert (request.input.chapter_id, request.input.era, request.input.place) == (chapter, era, place)
            assert request.input.narrative == result["narrative"]
            assert tuple(request.image_rules) == rules
            assert {item.key: item.value for item in request.input.persona} == {"비밀": "빚"}


@pytest.mark.parametrize("first_mode", ["failure", "reuse"])
def test_be03_first_ready_image_is_the_reference(database, first_mode):
    generator = Generator(RuntimeError("fake failure")) if first_mode == "failure" else Generator()
    turns = (decision(scene_id=2), decision(scene_id=3))
    with TestClient(app_with(generator, openings=[candidate(scene_id=1)] * 2, turns=turns)) as client:
        first = launch(client).json()["session_id"]
        if first_mode == "reuse":
            assert finished(client, first, 1)["status"] == "ready"
            first = launch(client).json()["session_id"]
        assert finished(client, first, 1)["status"] == ("fallback" if first_mode == "failure" else "ready")
        turn(client, first)
        assert finished(client, first, 2)["status"] == "ready"
        turn(client, first)
        assert finished(client, first, 3)["status"] == "ready"

    assert len(generator.calls) == 3
    assert generator.calls[1].reference_data == (None if first_mode == "failure" else PNG)
    assert generator.calls[2].reference_data == PNG
    assert all(request.input.appearance == generator.calls[0].input.appearance for request in generator.calls)
    assert generator.calls[2].input.narrative == turns[1]["narrative"]


def test_be04_replay_cache_matches_owner_and_rendered_input(database):
    generator = Generator()
    base = candidate(scene_id=1)
    stats_only = candidate(scene_id=1, stats={"trust": 46, "wealth": 36, "influence": 41})
    changed = candidate(scene_id=1, narrative="다른 오프닝")
    app = app_with(generator, openings=[base, stats_only, changed, base])
    with TestClient(app) as client, TestClient(app_with(generator)) as other:
        first_session_id = launch(client).json()["session_id"]
        assert finished(client, first_session_id, 1)["status"] == "ready"
        session_id = launch(client).json()["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
        assert len(generator.calls) == 1
        assert image_record(database, session_id)["reserved_requests"] == 0

        new_scene = launch(client).json()["session_id"]
        assert finished(client, new_scene, 1)["status"] == "ready"
        other_owner = launch(other).json()["session_id"]
        assert finished(other, other_owner, 1)["status"] == "ready"
        assert len(generator.calls) == 3


def test_be04_persona_and_model_changes_do_not_share_cached_images(database, monkeypatch):
    generator = Generator()
    baseline = candidate(scene_id=1)
    changed = candidate(scene_id=1, persona=[{"key": "직업", "value": "인쇄공"}])
    with TestClient(app_with(generator, openings=[baseline, changed])) as client:
        for _ in range(2):
            session_id = launch(client).json()["session_id"]
            assert finished(client, session_id, 1)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    assert len(generator.calls) == 2

    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "test-image-model-v2")
    with TestClient(app_with(generator), cookies={COOKIE: cookie}) as client:
        session_id = launch(client).json()["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
    assert len(generator.calls) == 3
    assert image_record(database, session_id)["reserved_requests"] == 1


def test_be04_cache_hit_is_reused_after_request_limit(database):
    generator = Generator()
    opening = candidate(scene_id=1)
    next_scene = decision(scene_id=2)
    with TestClient(app_with(generator, openings=[opening] * 2, turns=[next_scene] * 2)) as client:
        seed_id = launch(client).json()["session_id"]
        assert finished(client, seed_id, 1)["status"] == "ready"
        turn(client, seed_id)
        assert finished(client, seed_id, 2)["status"] == "ready"
        session_id = launch(client).json()["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
        database.playthroughs.update_one(
            {"playthrough_id": session_id},
            {"$set": {"scene_images.reserved_requests": 3}},
        )
        turn(client, session_id)
        assert finished(client, session_id, 2)["status"] == "ready"
    assert len(generator.calls) == 2
    assert image_record(database, session_id)["reserved_requests"] == 3


def test_be05_two_workers_reserve_only_once_and_fourth_cache_miss_is_limited(database):
    """Retained for issue #88 BE-09."""
    generator = Generator(blocked=True)
    turns = tuple(decision(scene_id=i) for i in (2, 3, 4))
    with TestClient(app_with(generator, turns=turns)) as client, TestClient(app_with(generator)):
        session_id = launch(client).json()["session_id"]
        assert generator.received.wait(5)
        try:
            assert status(client, session_id, 1)["status"] == "pending"
            assert image_record(database, session_id)["reserved_requests"] == 1
        finally:
            generator.release.set()
        for entry in (2, 3, 4):
            turn(client, session_id)
            outcome = finished(client, session_id, entry)
            if entry < 4:
                assert outcome["status"] == "ready"
            else:
                assert outcome == {
                    "entry_turn": 4, "status": "fallback", "reason": "limit_reached",
                }
    assert len(generator.calls) == 3
    assert image_record(database, session_id)["reserved_requests"] == 3


@pytest.mark.parametrize("recover", [False, True])
def test_be06_restarts_expired_claims_without_repeating_model_call(database, recover):
    """Retained for issue #88 BE-09 and BE-10."""
    generator = Generator(blocked=True)
    with TestClient(app_with(generator, turns=[decision(scene_id=2)])) as client:
        response = launch(client)
        session_id = response.json()["session_id"]
        assert response.json()["scene_image"]["status"] == "pending"
        assert generator.received.wait(5)
        assert turn(client, session_id)["scene_entry_turn"] == 2
        cookie = client.cookies.get(COOKIE)
        original = database.playthroughs.find_one({"playthrough_id": session_id})
    first = original["scene_images"]["jobs"]["1"]
    expired = datetime.now(timezone.utc) - timedelta(seconds=1)
    first["claim"]["expires_at"] = expired
    # Inject the state of a crashed worker rather than waiting for the real lease duration.
    database.playthroughs.update_one(
        {"playthrough_id": session_id},
        {"$set": {
            "scene_images.jobs.1": first,
            "scene_images.next_work_at": expired,
        }},
    )
    if recover:
        database.scene_images.insert_one({
            "id": uuid4().hex,
            "owner_id": original["user_id"],
            "input_hash": first["claim"]["input_hash"],
            "content_hash": hashlib.sha256(PNG).hexdigest(),
            "media_type": "image/png",
            "data": PNG,
        })
    restarted = Generator()
    with TestClient(app_with(restarted), cookies={COOKIE: cookie}) as client:
        outcome = finished(client, session_id, 1)
        assert outcome["status"] == ("ready" if recover else "fallback")
        if not recover:
            assert outcome["reason"] == "generation_failed"
        assert finished(client, session_id, 2)["status"] == "ready"
        assert len(restarted.calls) == 1
        assert restarted.calls[0].input.scene_id == 2
        assert image_record(database, session_id)["current_entry_turn"] == 2


def test_be06_provider_timeout_is_terminal_without_another_call(database, monkeypatch):
    monkeypatch.setenv("SCENE_IMAGE_TIMEOUT_SECONDS", "0.2")
    generator = Generator(blocked=True)
    with TestClient(app_with(generator)) as client:
        session_id = launch(client).json()["session_id"]
        assert finished(client, session_id, 1) == {
            "entry_turn": 1, "status": "fallback", "reason": "generation_failed",
        }
    assert len(generator.calls) == 1
    assert image_record(database, session_id)["reserved_requests"] == 1


def test_be06_late_original_worker_cannot_overwrite_terminal_scene(database):
    original = Generator(blocked=True)
    replacement = Generator()
    with TestClient(app_with(original, turns=[decision(scene_id=2)])) as client:
        session_id = launch(client).json()["session_id"]
        assert original.received.wait(5)
        assert turn(client, session_id)["scene_entry_turn"] == 2
        expired = datetime.now(timezone.utc) - timedelta(seconds=1)
        database.playthroughs.update_one(
            {"playthrough_id": session_id},
            {"$set": {
                "scene_images.jobs.1.claim.expires_at": expired,
                "scene_images.next_work_at": expired,
            }},
        )
        with TestClient(app_with(replacement)):
            failed = finished(client, session_id, 1)
            assert failed["reason"] == "generation_failed"
            current = finished(client, session_id, 2)
            assert current["status"] == "ready"
            original.release.set()
            assert original.returned.wait(5)
    assert len(original.calls) == len(replacement.calls) == 1
    scenes = image_record(database, session_id)
    assert scenes["jobs"]["1"]["status"] == "fallback"
    assert scenes["jobs"]["2"]["status"] == "ready"
    assert scenes["current_entry_turn"] == 2


@pytest.mark.parametrize("result,valid", [
    (GeneratedFixture(), True),
    (GeneratedFixture(JPEG, "image/jpeg"), True),
    (GeneratedFixture(WEBP, "image/webp"), True),
    (GeneratedFixture(PNG[:12]), False),
    (GeneratedFixture(png_with_invalid_compressed_data()), False),
    (GeneratedFixture(PNG, "image/jpeg"), False),
    (GeneratedFixture(PNG.ljust(4 * 1024 * 1024 + 1, b"\0")), False),
], ids=["png", "jpeg", "webp", "corrupt", "invalid-png-compression", "mime-mismatch", "oversize"])
def test_be07_validates_image_before_serving(database, result, valid):
    generator = Generator(result)
    with TestClient(app_with(generator)) as client:
        session_id = launch(client).json()["session_id"]
        image = finished(client, session_id, 1)
        response = client.get(f"{path(session_id, 1)}/content")
        if valid:
            assert image["status"] == "ready"
            assert image["image_url"] == f"{path(session_id, 1)}/content"
            assert response.content == result.data
            assert response.headers["content-type"] == result.media_type
            assert response.headers["cache-control"] == "private, no-store"
        else:
            assert image["status"] == "fallback"
            assert image["reason"] == "generation_failed"
            assert response.status_code == 404
            assert database.scene_images.count_documents({}) == 0
        assert len(generator.calls) == 1


def test_be08_image_read_requires_owner_and_never_reruns_generation(database):
    generator = Generator()
    with TestClient(app_with(generator), base_url="https://testserver") as client:
        response = launch(client)
        cookie = response.headers["set-cookie"].lower()
        for attribute in ("path=/", "httponly", "samesite=lax", "max-age=31536000", "secure"):
            assert attribute in cookie
        session_id = response.json()["session_id"]
        ready = finished(client, session_id, 1)
        assert set(ready) == {"entry_turn", "status", "image_url"}
        for _ in range(3):
            result = client.get(path(session_id, 1))
            assert result.headers["cache-control"] == "private, no-store"
            assert result.json() == {"session_id": session_id, "scene_image": ready}
        with TestClient(app_with(Generator())) as other:
            for authenticated in (False, True):
                if authenticated:
                    launch(other)
                for suffix in ("", "/content"):
                    denied = other.get(path(session_id, 1) + suffix)
                    assert (denied.status_code, denied.json()) == (404, {"detail": "Not Found"})
        for key, entry, code in (("missing-session", 1, 404), (session_id, 100, 404), (session_id, 0, 422)):
            for suffix in ("", "/content"):
                assert client.get(path(key, entry) + suffix).status_code == code
    assert image_record(database, session_id)["reserved_requests"] == 1


@pytest.mark.parametrize("failure", [False, True])
def test_be09_committed_ending_shows_its_pending_image_then_final_state(database, failure):
    generator = Generator(RuntimeError("fake failure") if failure else GeneratedFixture(), blocked=True)
    with TestClient(app_with(generator, turns=(decision(scene_id=1, ending="test_ending"),))) as client:
        session_id = launch(client).json()["session_id"]
        try:
            assert generator.received.wait(5)
            ending = turn(client, session_id)
            assert ending["ending_scene_entry_turn"] == 1
            before = client.get("/api/game/endings")
            assert before.headers["cache-control"] == "private, no-store"
            assert len(before.json()["items"]) == 1
            assert before.json()["items"][0]["session_id"] == session_id
            assert before.json()["items"][0]["scene_image"] == {"entry_turn": 1, "status": "pending"}
            with TestClient(app_with(generator)) as other:
                assert other.get("/api/game/endings").json() == {"items": []}
        finally:
            generator.release.set()
        final = finished(client, session_id, 1)
        assert final["status"] == ("fallback" if failure else "ready")
        for _ in range(2):
            assert client.get("/api/game/endings").json()["items"][0]["scene_image"] == final
        assert len(generator.calls) == 1
        database.playthroughs.update_one(
            {"playthrough_id": session_id},
            {"$set": {"status": "active"}},
        )
        assert client.get("/api/game/endings").json() == {"items": []}


def test_be09_legacy_anonymous_playthrough_can_continue(database):
    with TestClient(app_with(Generator(), turns=[decision(scene_id=2)])) as client:
        session_id = launch(client).json()["session_id"]
        finished(client, session_id, 1)
        database.playthroughs.update_one(
            {"playthrough_id": session_id},
            {"$set": {"user_id": "anonymous"}, "$unset": {"scene_images": ""}},
        )
        client.cookies.clear()
        advanced = turn(client, session_id)
        assert advanced["turn"] == 2
        assert advanced.get("scene_image") is None
        assert client.get("/api/game/endings").json() == {"items": []}
