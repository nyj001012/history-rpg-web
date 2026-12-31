"""Approved issue #88 cases at the OpenAI HTTP and game API boundaries."""

import hashlib
import json
import logging
from base64 import b64encode
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main
from test_game_api import CHAPTER, START, TURN, FakeGMTransport, decision
from test_persona import candidate
from test_scene_images_api import (
    COOKIE, WEBP, Generator, app_with, database, empty_database, finished, image_record, path,
)


SECRET = "qa-fake-openai-credential"
PRIVATE = "qa-private-upstream-detail"


@pytest.fixture
def route_openai(monkeypatch):
    monkeypatch.setenv("DB_URI", "")
    real_client = httpx.AsyncClient

    def install(handler, *, model=None, base_url="https://provider.example/openai/v1/"):
        requests = []
        clients = []
        monkeypatch.setenv("OPENAI_API_KEY", SECRET)
        monkeypatch.setenv("OPENAI_BASE_URL", base_url)
        if model is not None:
            monkeypatch.setenv("OPENAI_MODEL", model)

        def record(request):
            requests.append(request)
            assert request.url.host == "provider.example", request.url.host
            return handler(request)

        def create_client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(record)
            client = real_client(*args, **kwargs)
            clients.append(client)
            return client

        monkeypatch.setattr(httpx, "AsyncClient", create_client)
        return requests, clients

    return install


def completion(value, *, finish_reason="stop", refusal=None):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": finish_reason, "message": {
            "content": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
            "refusal": refusal,
        }}],
    })


def launch(client):
    response = client.post(START, json={"chapter_id": CHAPTER, "persona_input": "상인"})
    assert response.status_code == 200
    return response.json()


def advance(client, opening):
    response = client.post(TURN, json={"session_id": opening["session_id"], "player_input": "광장으로 나간다"})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("model", [None, "gpt-4.1-mini"])
def test_be03_be06_text_requests_and_state_once(route_openai, monkeypatch, model):
    outputs = iter((candidate(scene_id=1), decision(scene_id=2, trust_delta=5)))
    requests, clients = route_openai(lambda _: completion(next(outputs)), model=model)
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "12")
    with TestClient(main.create_app()) as client:
        opening = launch(client)
        turn = advance(client, opening)
    assert opening["narrative"] == candidate()["narrative"]
    assert turn["turn"] == 2
    assert turn["current_trust"] == opening["current_trust"] + 5
    assert len(requests) == 2
    assert clients and all(client.is_closed for client in clients)
    for request in requests:
        assert request.url.path == "/openai/v1/chat/completions"
        assert request.method == "POST"
        assert request.extensions["timeout"]["read"] == 12
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        body = json.loads(request.content)
        assert body["model"] == (model or "gpt-5.4-mini")
        assert body["response_format"] == {"type": "json_object"}
        system, user = body["messages"]
        assert system["role"] == "system" and "JSON" in system["content"]
        assert user["role"] == "user"
        if model is None:
            assert body["reasoning_effort"] == "low"
            assert body["max_completion_tokens"] > 0
        else:
            assert "reasoning_effort" not in body
    opening_messages = json.loads(requests[0].content)["messages"]
    assert all(f'"{field}"' in opening_messages[0]["content"] for field in candidate())
    context = json.loads(opening_messages[1]["content"])
    assert context["persona_input"] == "상인"
    context = json.loads(json.loads(requests[1].content)["messages"][1]["content"])
    assert context["persona"] == opening["persona"]
    assert context["stats"] == opening["stats"]
    assert "historical_sources" in context and "recent_history" in context


def bad_completion(mode):
    if isinstance(mode, int):
        return httpx.Response(mode, json={"error": {"message": PRIVATE}})
    if mode == "timeout":
        raise httpx.ReadTimeout(PRIVATE)
    if mode == "connection":
        raise httpx.ConnectError(PRIVATE)
    if mode == "truncated":
        return completion(decision(), finish_reason="length")
    if mode == "refusal":
        return completion(decision(), refusal=PRIVATE)
    if mode == "non-json-body":
        return httpx.Response(200, text=PRIVATE)
    if mode == "null-choice":
        return httpx.Response(200, json={"choices": [None]})
    return completion({"wrong": True} if mode == "schema" else ("   " if mode == "empty" else "{bad"))


@pytest.mark.parametrize("mode", [
    408, 429, 500, 502, 503, 504, "json", "empty", "truncated", "schema",
    "timeout", "connection", "non-json-body", "null-choice",
])
def test_be04_opening_single_attempt_turn_retries_and_recovers(route_openai, mode):
    n = 0

    def handler(_):
        nonlocal n
        n += 1
        return completion(decision(trust_delta=4)) if n == 4 else bad_completion(mode)

    requests, _ = route_openai(handler)
    with TestClient(main.create_app()) as client:
        opening = launch(client)
        assert len(requests) == 1
        result = advance(client, opening)
    assert len(requests) == 4
    assert result["turn"] == 2
    assert result["current_trust"] == opening["current_trust"] + 4


@pytest.mark.parametrize("mode", [503, "non-json-body", "null-choice"])
def test_be04_turn_exhausts_retries_and_applies_fallback_once(route_openai, mode):
    requests, _ = route_openai(lambda _: bad_completion(mode))
    with TestClient(main.create_app()) as client:
        opening = launch(client)
        result = advance(client, opening)
    assert len(requests) == 4
    assert result["turn"] == 2 and result["current_trust"] == opening["current_trust"]
    assert result["report"]["latest_tendency"] is None


@pytest.mark.parametrize("mode", [400, 401, 403, "refusal"])
def test_be05_be11_terminal_failure_sanitized(route_openai, caplog, mode):
    requests, _ = route_openai(lambda _: bad_completion(mode))
    with caplog.at_level(logging.WARNING), TestClient(main.create_app()) as client:
        opening = launch(client)
        result = advance(client, opening)
    assert len(requests) == 2
    assert result["report"]["latest_tendency"] is None
    assert opening["scene_image"]["reason"] == "unavailable"
    assert SECRET not in caplog.text and PRIVATE not in caplog.text
    assert SECRET not in str(result) and PRIVATE not in str(result)


def test_be05_no_key_means_no_external_requests(monkeypatch, route_openai):
    requests, _ = route_openai(lambda _: pytest.fail("no upstream expected"))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with TestClient(main.create_app()) as client:
        opening = launch(client)
        result = advance(client, opening)
    assert not requests and result["scene_image"]["reason"] == "unavailable"


def encoded(data=WEBP):
    return httpx.Response(200, json={"data": [{"b64_json": b64encode(data).decode()}]})


def image_app(*, turns=()):
    return main.create_app(opening_transport=FakeGMTransport(candidate(scene_id=1)), gm_transport=FakeGMTransport(*turns))


def test_be01_be06_be07_generation_persists_and_reuses_reference(route_openai, database, monkeypatch, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    requests, clients = route_openai(lambda _: encoded())
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "12")
    monkeypatch.setenv("SCENE_IMAGE_TIMEOUT_SECONDS", "35")
    with TestClient(image_app(turns=(decision(scene_id=2),))) as client:
        opening = launch(client)
        session_id = opening["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
        response = client.get(path(session_id, 1) + "/content")
        assert response.content == WEBP
        assert response.headers["content-type"] == "image/webp"
        assert advance(client, opening)["scene_entry_turn"] == 2
        assert finished(client, session_id, 2)["status"] == "ready"
        job = image_record(database, session_id)["jobs"]["1"]
        image = database.scene_images.find_one({"id": job["image_id"]})
        assert image["data"] == WEBP and image["media_type"] == "image/webp"
    assert [r.url.path for r in requests] == ["/openai/v1/images/generations", "/openai/v1/images/edits"]
    for request in requests:
        assert request.method == "POST"
        assert request.extensions["timeout"]["read"] == 35
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
    initial = json.loads(requests[0].content)
    assert initial["model"] == "gpt-image-2.6-flare"
    assert initial["n"] == 1
    assert initial["size"] == "1280x720"
    assert initial["quality"] == "low"
    assert initial["complexity"] == "low"
    assert initial["output_format"] == "webp"
    assert CHAPTER in initial["prompt"]
    assert "stained-glass vector illustration" in initial["prompt"]
    assert "thick, rough, straight black lead lines" in initial["prompt"]
    assert "high dais" in initial["prompt"]
    assert "{historical_setting}" not in initial["prompt"]
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + requests[1].headers["content-type"].encode() + b"\r\n\r\n" + requests[1].content,
    )
    parts = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
    edit_prompt = parts["prompt"].get_content()
    assert "stained-glass vector illustration" in edit_prompt
    assert "thick, rough, straight black lead lines" in edit_prompt
    assert "narrow alley" in edit_prompt
    assert "high dais" not in edit_prompt
    assert "{historical_setting}" not in edit_prompt
    reference = parts["image[]"]
    assert reference.get_content_type() == "image/webp"
    assert Path(reference.get_filename()).suffix.lower() == ".webp"
    assert reference.get_payload(decode=True) == WEBP
    assert parts["model"].get_content() == initial["model"]
    assert parts["n"].get_content() == "1"
    assert parts["size"].get_content() == initial["size"]
    assert parts["quality"].get_content() == initial["quality"]
    assert parts["complexity"].get_content() == initial["complexity"]
    assert parts["output_format"].get_content() == "webp"
    assert all(client.is_closed for client in clients)


def oversized_image():
    with BytesIO() as fp:
        Image.new("RGB", (4097, 1)).save(fp, format="WEBP")
        return fp.getvalue()


@pytest.mark.parametrize("mode", ["empty", "url-only", "b64", "over-length", "max-length-over-bytes", "non-webp", "dimensions", 302, 429, "timeout"])
def test_be08_no_retry_or_cache_after_invalid_image(route_openai, database, mode):
    def handler(_):
        if mode == "timeout":
            raise httpx.ReadTimeout(PRIVATE)
        if isinstance(mode, int):
            return httpx.Response(mode, headers={"Location": "https://elsewhere.invalid/image"})
        if mode == "dimensions":
            return encoded(oversized_image())
        content = {
            "empty": [],
            "url-only": [{"url": "https://elsewhere.invalid/image"}],
            "b64": [{"b64_json": "invalid@"}],
            "over-length": [{"b64_json": "A" * 5_592_412}] if mode == "over-length" else [],
            "max-length-over-bytes": [{"b64_json": "A" * 5_592_408}] if mode == "max-length-over-bytes" else [],
            "non-webp": [{"b64_json": b64encode(b"other image or corrupt bytes").decode()}],
        }
        return httpx.Response(200, json={"data": content[mode]})

    requests, _ = route_openai(handler)
    with TestClient(image_app()) as client:
        opening = launch(client)
        session_id = opening["session_id"]
        assert finished(client, session_id, 1) == {"entry_turn": 1, "status": "fallback", "reason": "generation_failed"}
        assert client.get(path(session_id, 1) + "/content").status_code == 404
    assert len(requests) == 1 and requests[0].url.path.endswith("/images/generations")
    assert database.scene_images.count_documents({}) == 0
    assert image_record(database, session_id)["reserved_requests"] == 1


def test_be10_previously_saved_image_and_ending_survive_model_change(route_openai, database, monkeypatch):
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "previous-scene-model")
    old_generator = Generator()
    with TestClient(app_with(old_generator, turns=(decision(scene_id=1, ending="test_ending"),))) as client:
        opening = launch(client)
        old_session = opening["session_id"]
        assert finished(client, old_session, 1)["status"] == "ready"
        ending = advance(client, opening)
        assert ending["ending"] is not None
        assert finished(client, old_session, 2)["status"] == "ready"
        cookie = client.cookies.get(COOKIE)
    old_image_state = image_record(database, old_session)
    assert old_image_state["jobs"]["1"]["claim"]["model"] == "previous-scene-model"

    monkeypatch.setenv("OPENAI_IMAGE_MODEL", "new-scene-model")
    requests, _ = route_openai(lambda _: encoded())
    with TestClient(image_app(), cookies={COOKIE: cookie}) as owner:
        archive = owner.get("/api/game/endings").json()["items"]
        assert archive[0]["session_id"] == old_session
        assert archive[0]["scene_image"]["entry_turn"] == 2
        assert owner.get(path(old_session, 1) + "/content").headers["content-type"] == "image/png"
        replay = launch(owner)["session_id"]
        assert finished(owner, replay, 1)["status"] == "ready"
        assert image_record(database, replay)["jobs"]["1"]["claim"]["model"] == "new-scene-model"
    assert len(requests) == 1
    assert image_record(database, old_session) == old_image_state
    with TestClient(image_app()) as guest:
        assert guest.get("/api/game/endings").json()["items"] == []
        assert guest.get(path(old_session, 1) + "/content").status_code == 404


def test_be11_openapi_matches_merged_baseline():
    schema = main.create_app().openapi()
    public_contract = {"paths": schema["paths"], "schemas": schema["components"]["schemas"]}
    responses = public_contract["paths"][START]["post"]["responses"]
    for status in ("500", "503"):
        assert responses.pop(status)["content"]["application/json"]["schema"]["$ref"].endswith("/Error")
    save_path = public_contract["paths"].pop("/api/game/save")
    assert set(save_path["post"]["responses"]) == {"200", "404", "409", "422", "503"}
    resume_path = public_contract["paths"].pop("/api/game/chapters/{chapter_id}/savepoint")
    assert set(resume_path) == {"get"}
    resume_operation = resume_path["get"]
    assert resume_operation["operationId"] == "resumeChapter"
    assert "requestBody" not in resume_operation
    assert set(resume_operation["responses"]) == {"200", "404", "422", "503"}
    resume_success = resume_operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert resume_success["discriminator"]["propertyName"] == "status"
    assert set(resume_success["discriminator"]["mapping"]) == {"no_save", "loaded"}
    turn_conflict = public_contract["paths"]["/api/game/turn"]["post"]["responses"]["409"]
    assert turn_conflict["description"] == "종료됐거나 요청 도중 변경된 회차"
    turn_conflict["description"] = "이미 종료된 세션"
    schemas = public_contract["schemas"]
    assert schemas["TurnResponse"]["properties"].pop("save")["anyOf"]
    schemas["TurnResponse"]["required"].remove("save")
    for name in ("StartResponse", "TurnResponse"):
        schema = schemas[name]
        max_turn = schema["properties"].pop("max_turn")
        assert (max_turn["type"], max_turn["exclusiveMinimum"]) == ("integer", 0)
        schema["required"].remove("max_turn")
        assert schema["properties"].pop("source_progress")["anyOf"]
        if "source_progress" in schema.get("required", []):
            schema["required"].remove("source_progress")
    resumed_session = schemas["ResumedSession"]["properties"]
    scene_images = resumed_session["scene_images"]
    assert scene_images["type"] == "array"
    assert scene_images["items"]["discriminator"]["propertyName"] == "status"
    assert scene_images["items"]["discriminator"]["mapping"] == {
        "pending": "#/components/schemas/SceneImagePending",
        "ready": "#/components/schemas/SceneImageReady",
        "fallback": "#/components/schemas/SceneImageFallback",
    }
    assert resumed_session.pop("source_progress")["anyOf"]
    if "source_progress" in schemas["ResumedSession"].get("required", []):
        schemas["ResumedSession"]["required"].remove("source_progress")
    del schemas["SourceProgress"]
    turn = schemas["TurnResponse"]["properties"]["turn"]
    assert turn["minimum"] == 2 and "maximum" not in turn
    turn["maximum"] = 20.0
    turn_detail = schemas["TurnResponse"]["properties"].pop("ending_detail")
    assert {"$ref": "#/components/schemas/EndingDetail"} in turn_detail["anyOf"]
    assert {"type": "null"} in turn_detail["anyOf"]
    assert "ending_detail" not in schemas["TurnResponse"]["required"]
    ending_fields = {"ending_title", "epilogue", "real_history_diff"}
    detail = schemas.pop("EndingDetail")
    assert set(detail["properties"]) == set(detail["required"]) == ending_fields
    archive = schemas["EndingArchiveItem"]
    assert {"type": "null"} in archive["properties"].pop("epilogue")["anyOf"]
    assert "epilogue" not in archive["required"]
    schemas["EndingArchiveItem"]["required"].insert(4, "real_history_diff")
    for name in (
        "AutomaticSaveFailed", "AutomaticSaved", "EndingArchiveFailed", "EndingArchived",
        "ManualSaveRequest", "ManualSaveResponse", "ManualSaved", "SaveConflict",
        "SaveFailed", "SaveNotAttempted", "SaveNotFound",
        "NoSavedGame", "ResumeHistoryEntry", "ResumedSession", "SavedGameLoaded",
    ):
        del schemas[name]
    encoded_contract = json.dumps(public_contract, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(encoded_contract.encode("utf-8")).hexdigest() == "70d953a000e04ccb48cfae9a2a991b1a7b1edb36a411e939a9a5e40a14468006"


def test_be08_invalid_saved_reference_does_not_trigger_generation(route_openai, database, seed_image_stages):
    seed_image_stages(database, {2: "development"})
    requests, _ = route_openai(lambda _: encoded())
    with TestClient(image_app(turns=(decision(scene_id=2),))) as client:
        opening = launch(client)
        session_id = opening["session_id"]
        assert finished(client, session_id, 1)["status"] == "ready"
        stored = image_record(database, session_id)
        database.scene_images.update_one(
            {"id": stored["first_ready_image_id"]},
            {"$set": {"data": b"invalid reference"}},
        )
        assert advance(client, opening)["scene_entry_turn"] == 2
        assert finished(client, session_id, 2) == {
            "entry_turn": 2, "status": "fallback", "reason": "generation_failed",
        }
    assert len(requests) == 1
    assert image_record(database, session_id)["reserved_requests"] == 2


def test_be09_zero_limit_does_not_reserve_or_call(route_openai, database, monkeypatch):
    requests, _ = route_openai(lambda _: pytest.fail("upstream must not be called"))
    monkeypatch.setenv("SCENE_IMAGE_REQUEST_LIMIT", "0")
    with TestClient(image_app()) as client:
        opening = launch(client)
        session_id = opening["session_id"]
        assert finished(client, session_id, 1) == {
            "entry_turn": 1, "status": "fallback", "reason": "limit_reached",
        }
    assert not requests
    assert image_record(database, session_id)["reserved_requests"] == 0
