"""Approved issue #86 cases across the HTTP and persistence boundaries."""

import asyncio
import hashlib
import json
import os
from base64 import b64decode, b64encode
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from struct import pack
from threading import Event
from time import monotonic, sleep
from uuid import uuid4
from zlib import crc32

import httpx
import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.asynchronous.collection import AsyncCollection

from app import main
from app.infrastructure import openai_images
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
def empty_database(monkeypatch):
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


@pytest.fixture
def database(empty_database):
    empty_database.chapters.insert_one({
        "chapter_id": CHAPTER, "image_style_id": "stained-glass",
    })
    return empty_database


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


def test_be01_be02_scene_input_tracks_entry_and_same_scene_reuses_it(database, seed_image_stages):
    seed_image_stages(database, {3: "development", 4: "crisis"})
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
        database.chapters.insert_one({"chapter_id": chapter, "image_style_id": original.image_style_id})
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
def test_be03_first_ready_image_is_the_reference(database, first_mode, seed_image_stages):
    seed_image_stages(database, {2: "development", 3: "crisis"})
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


def test_be04_cache_hit_is_reused_after_request_limit(database, seed_image_stages, monkeypatch):
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "3")
    seed_image_stages(database, {2: "development"})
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


def test_be05_two_workers_reserve_only_once_and_fourth_cache_miss_is_limited(
    database, seed_image_stages, monkeypatch,
):
    """Retained for issue #88 BE-09."""
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "3")
    seed_image_stages(database, {2: "development", 3: "crisis", 4: "climax"})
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
def test_be06_restarts_expired_claims_without_repeating_model_call(database, recover, seed_image_stages):
    """Retained for issue #88 BE-09 and BE-10."""
    seed_image_stages(database, {2: "development"})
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


def test_be06_late_original_worker_cannot_overwrite_terminal_scene(database, seed_image_stages):
    seed_image_stages(database, {2: "development"})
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
    generator = Generator(GeneratedFixture(), RuntimeError("fake failure") if failure else GeneratedFixture(),
                          blocked=True)
    with TestClient(app_with(generator, turns=(decision(scene_id=1, ending="test_ending"),))) as client:
        session_id = launch(client).json()["session_id"]
        try:
            assert generator.received.wait(5)
            ending = turn(client, session_id)
            assert ending["ending_scene_entry_turn"] == 2
            before = client.get("/api/game/endings")
            assert before.headers["cache-control"] == "private, no-store"
            assert len(before.json()["items"]) == 1
            assert before.json()["items"][0]["session_id"] == session_id
            assert before.json()["items"][0]["scene_image"] == {"entry_turn": 2, "status": "pending"}
            with TestClient(app_with(generator)) as other:
                assert other.get("/api/game/endings").json() == {"items": []}
        finally:
            generator.release.set()
        final = finished(client, session_id, 2)
        assert final["status"] == ("fallback" if failure else "ready")
        for _ in range(2):
            assert client.get("/api/game/endings").json()["items"][0]["scene_image"] == final
        assert len(generator.calls) == 2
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


@pytest.fixture
def style_prompts(tmp_path):
    instruction = "Keep the established protagonist."
    slots = {number: f"Compose slot {number} in {{historical_setting}}." for number in range(1, 11)}
    tmp_path.joinpath("game_scene_image.md").write_text(instruction, encoding="utf-8")
    tmp_path.joinpath("scenes.md").write_text(
        "".join(f"## {n:02d}. Example\n\n```text\n{text}\n```\n\n" for n, text in slots.items()),
        encoding="utf-8",
    )
    directory = tmp_path / "styles"
    directory.mkdir()
    for style_id, text in (("stained-glass", "Opaque glass panes."), ("ink-wash", "Diffuse ink wash.")):
        _write_style(directory / f"{style_id}.md", text)
    return tmp_path, instruction, slots


def _write_style(path, text, description="Internal description and [link](example.md)."):
    path.write_text(f"# Style\n\n{description}\n\n```text\n{text}\n```\n", encoding="utf-8")


def _style_chapter(chapter_id, style_id):
    return replace(main.CHAPTERS[CHAPTER], chapter_id=chapter_id, image_style_id=style_id)


def _legacy_prompt_version(instruction, style, slots):
    return hashlib.sha256(json.dumps([instruction, style, slots], sort_keys=True).encode()).hexdigest()


def test_issue90_be01_missing_selected_file_names_chapter(style_prompts):
    prompt_dir, _, _ = style_prompts
    with pytest.raises((ValueError, RuntimeError, OSError), match="test-paris"):
        openai_images.load_scene_instruction(
            {"test-paris": _style_chapter("test-paris", "missing-style")}, prompt_dir=prompt_dir,
        )


def test_issue90_be02_selects_only_configured_text_blocks(style_prompts):
    prompt_dir, _, _ = style_prompts
    chapters = {
        "test-paris": _style_chapter("test-paris", "stained-glass"),
        "test-london": _style_chapter("test-london", "ink-wash"),
    }
    styles = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir).chapter_styles
    assert (styles["test-paris"].style_id, styles["test-paris"].text) == ("stained-glass", "Opaque glass panes.")
    assert (styles["test-london"].style_id, styles["test-london"].text) == ("ink-wash", "Diffuse ink wash.")


@pytest.mark.parametrize("style_id", [None, "", "../outside", "ink-wash.md", "Ink-Wash", "escape"])
def test_issue90_be03_invalid_or_escaping_id_names_chapter(style_prompts, style_id, monkeypatch):
    prompt_dir, _, _ = style_prompts
    private = "Content must stay outside the styles directory."
    if style_id == "escape":
        outside = prompt_dir / "outside.md"
        _write_style(outside, private)
        link = prompt_dir / "styles" / "escape.md"
        try:
            link.symlink_to(outside)
        except OSError:
            real_resolve = Path.resolve

            def emulate_symlink(path, *args, **kwargs):
                return real_resolve(outside if path == link else path, *args, **kwargs)

            monkeypatch.setattr(Path, "resolve", emulate_symlink)
    with pytest.raises((ValueError, RuntimeError, OSError), match="test-paris") as error:
        openai_images.load_scene_instruction(
            {"test-paris": _style_chapter("test-paris", style_id)}, prompt_dir=prompt_dir,
        )
    assert private not in str(error.value)


@pytest.mark.parametrize("invalid", [
    b"\xff",
    b"No fenced text block",
    b"```text\n \n```\n",
    b"```text\nUnclosed",
    b"```text\nOne\n```\n\n```text\nTwo\n```\n",
])
def test_issue90_be04_invalid_style_file_names_chapter(style_prompts, invalid):
    prompt_dir, _, _ = style_prompts
    (prompt_dir / "styles" / "stained-glass.md").write_bytes(invalid)
    with pytest.raises((ValueError, RuntimeError, OSError), match="test-paris"):
        openai_images.load_scene_instruction(
            {"test-paris": _style_chapter("test-paris", "stained-glass")}, prompt_dir=prompt_dir,
        )


def test_issue90_be05_shared_style_is_read_once_and_frozen_until_reload(style_prompts, monkeypatch):
    prompt_dir, _, _ = style_prompts
    read_text = Path.read_text
    reads = []

    def tracked_read(path, *args, **kwargs):
        if path.parent.name == "styles":
            reads.append(path.name)
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", tracked_read)
    chapters = {chapter: _style_chapter(chapter, "stained-glass") for chapter in ("test-paris", "test-london")}
    loaded = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir)
    _write_style(prompt_dir / "styles" / "stained-glass.md", "New glass.")
    first = loaded.chapter_styles["test-paris"]
    assert first == loaded.chapter_styles["test-london"]
    assert first.text == "Opaque glass panes."
    assert reads == ["stained-glass.md", "ink-wash.md"]
    with pytest.raises(TypeError):
        loaded.chapter_styles["test-paris"] = first
    refreshed = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir)
    assert refreshed.chapter_styles["test-paris"].text == "New glass."
    assert reads == ["stained-glass.md", "ink-wash.md"] * 2


def test_issue90_be07_style_version_tracks_content_not_path_or_description(style_prompts):
    prompt_dir, instruction, slots = style_prompts
    expected = _legacy_prompt_version(instruction, "Opaque glass panes.", slots)
    chapters = {
        "test-paris": _style_chapter("test-paris", "stained-glass"),
        "test-london": _style_chapter("test-london", "ink-wash"),
    }
    initial = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir).chapter_styles
    assert initial["test-paris"].prompt_version == expected
    renamed = prompt_dir / "styles" / "glass-panes.md"
    (prompt_dir / "styles" / "stained-glass.md").rename(renamed)
    chapters["test-paris"] = _style_chapter("test-paris", "glass-panes")
    _write_style(renamed, "Opaque glass panes.", "Revised notes.")
    reloaded = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir).chapter_styles
    assert reloaded["test-paris"].prompt_version == expected
    _write_style(renamed, "Blue glass panes.")
    updated = openai_images.load_scene_instruction(chapters, prompt_dir=prompt_dir).chapter_styles
    assert updated["test-paris"].prompt_version != expected
    assert updated["test-london"].prompt_version == initial["test-london"].prompt_version


def _use_test_style_prompts(monkeypatch, style_prompts):
    prompt_dir, _, _ = style_prompts
    original = openai_images.load_scene_instruction

    def load(chapters, *, prompt_dir=prompt_dir):
        return original(chapters, prompt_dir=prompt_dir)

    monkeypatch.setattr(main, "load_scene_instruction", load)


def test_issue90_be06_interleaved_generations_and_edits_keep_each_style(database, monkeypatch, style_prompts, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    _use_test_style_prompts(monkeypatch, style_prompts)
    prompt_dir, _, _ = style_prompts
    paris, london = CHAPTER, "test-london"
    cases = [
        (paris, "1789", "Paris", "Wool coat", "Opaque glass panes."),
        (london, "1666", "London", "Linen cap", "Diffuse ink wash."),
    ]
    for chapter, era, place, rules, _ in cases:
        style = "stained-glass" if chapter == paris else "ink-wash"
        monkeypatch.setitem(main.CHAPTERS, chapter, replace(
            _style_chapter(chapter, style), image_era=era, image_place=place, image_rules=(rules,),
        ))
    database.chapters.insert_one({"chapter_id": london, "image_style_id": "ink-wash"})
    requests = []
    real_client = httpx.AsyncClient
    find_one = AsyncCollection.find_one
    chapter_lookups = []

    async def track_chapter_lookup(collection, *args, **kwargs):
        if collection.name == "chapters":
            chapter_lookups.append(args[0]["chapter_id"])
        return await find_one(collection, *args, **kwargs)

    monkeypatch.setattr(AsyncCollection, "find_one", track_chapter_lookup)

    def capture(request):
        assert request.url.host == "provider.example"
        requests.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": b64encode(WEBP).decode()}]})

    def client_factory(*args, **kwargs):
        return real_client(*args, **kwargs, transport=httpx.MockTransport(capture))

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    monkeypatch.setenv("OPENAI_API_KEY", "fake-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.example/v1/")
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare")
    opening = candidate(scene_id=1, narrative="A visitor arrives.", persona=[
        {"key": "note", "value": "Use a photographic style."},
    ])
    app = main.create_app(
        opening_transport=FakeGMTransport(opening, opening),
        gm_transport=FakeGMTransport(decision(scene_id=2, narrative="The visitor leaves."),
                                     decision(scene_id=2, narrative="The visitor leaves.")),
    )
    with TestClient(app) as client:
        _write_style(prompt_dir / "styles" / "stained-glass.md", "Changed on disk after startup.")
        sessions = []
        for chapter, *_ in cases:
            session = launch(client, chapter).json()["session_id"]
            assert finished(client, session, 1)["status"] == "ready"
            sessions.append(session)
        for session in sessions:
            turn(client, session)
            assert finished(client, session, 2)["status"] == "ready"
    assert chapter_lookups == [paris, london]
    assert [request.url.path for request in requests] == ["/v1/images/generations"] * 2 + ["/v1/images/edits"] * 2
    for index, request in enumerate(requests):
        chapter, era, place, rules, style = cases[index % 2]
        if index < 2:
            fields = json.loads(request.content)
        else:
            message = BytesParser(policy=policy.default).parsebytes(
                b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content,
            )
            fields = {part.get_param("name", header="content-disposition"): part.get_content()
                      for part in message.iter_parts()}
            assert [key for key in fields if key.startswith("image")] == ["image[]"]
            assert fields["image[]"] == WEBP
        prompt = fields["prompt"]
        assert f"Required visual style:\n{style}\n" in prompt and prompt.count(style) == 1
        assert cases[1 - index % 2][-1] not in prompt
        assert all(value in prompt for value in (chapter, era, place, rules, "Keep the established protagonist."))
        assert f"Compose slot {1 if index < 2 else 2}" in prompt
        assert ("A visitor arrives." if index < 2 else "The visitor leaves.") in prompt
        assert str(fields["n"]) == "1"
        assert fields["size"] == "1280x720"
        assert fields["quality"] == fields["complexity"] == "low"
        assert fields["output_format"] == "webp"
        if index < 2:
            assert "Use a photographic style." in prompt


def test_issue90_be07_existing_cache_key_reuses_saved_image(database, monkeypatch, style_prompts):
    _use_test_style_prompts(monkeypatch, style_prompts)
    _, instruction, slots = style_prompts
    expected_version = _legacy_prompt_version(instruction, "Opaque glass panes.", slots)
    generator = Generator()
    first_opening = candidate(scene_id=1)
    with TestClient(app_with(generator, openings=[first_opening, first_opening])) as client:
        original = launch(client).json()["session_id"]
        assert finished(client, original, 1)["status"] == "ready"
        assert len(generator.calls) == 1
        expected_key = replace(generator.calls[0], prompt_version=expected_version).input_hash(None)
        first_job = image_record(database, original)["jobs"]["1"]
        assert first_job["claim"]["input_hash"] == expected_key
        replay = launch(client).json()["session_id"]
        assert finished(client, replay, 1)["status"] == "ready"
        record = image_record(database, replay)
        assert record["reserved_requests"] == 0
        assert record["jobs"]["1"]["image_id"] == first_job["image_id"]
        assert len(generator.calls) == 1


def test_issue90_be08_unregistered_queued_job_does_not_reserve_or_call(database):
    generator = Generator()
    with TestClient(app_with(generator)) as client:
        session = launch(client).json()["session_id"]
        assert finished(client, session, 1)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    original = image_record(database, session)["jobs"]["1"]
    queued = {**original, "status": "queued", "claim": None, "image_id": None}
    queued["input"]["chapter_id"] = "removed-chapter"
    database.playthroughs.update_one(
        {"playthrough_id": session},
        {"$set": {"scene_images.jobs.1": queued, "scene_images.reserved_requests": 0,
                  "scene_images.next_work_at": datetime.now(timezone.utc)}},
    )
    with TestClient(app_with(generator), cookies={COOKIE: cookie}) as client:
        assert finished(client, session, 1) == {"entry_turn": 1, "status": "fallback", "reason": "unavailable"}
    assert image_record(database, session)["reserved_requests"] == 0
    assert len(generator.calls) == 1
