import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app import main


CHAPTER = 'ch1_revolution'
START = '/api/game/start'
TURN = '/api/game/turn'


def original_game_fields(response):
    additions = {
        'max_turn', 'scene_entry_turn', 'scene_image', 'ending_scene_entry_turn', 'save',
        'source_progress', 'ending_detail',
    }
    return {key: value for key, value in response.items() if key not in additions}


def decision(**overrides):
    return {
        'narrative': '군중이 잠시 물러납니다.',
        'tendency': 'moderate',
        'trust_delta': 0,
        'scene_id': 2,
        'ending': None,
        'choices': ['광장을 살핀다'],
        **overrides,
    }


class FakeGMTransport:
    def __init__(self, *results):
        self.results = iter(results)
        self.calls = []

    async def __call__(self, system_instruction, context_json):
        self.calls.append((system_instruction, json.loads(context_json)))
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return json.dumps(result, ensure_ascii=False)


def start(client):
    response = client.post(START, json={'chapter_id': CHAPTER})
    assert response.status_code == 200
    return response.json()


def turn(client, session_id, player_input='군중과 이야기를 나눈다'):
    response = client.post(TURN, json={'session_id': session_id, 'player_input': player_input})
    assert response.status_code == 200
    return response.json()


def test_be_01_start_and_first_turn(publish_assets):
    publish_assets(f'{CHAPTER}_scene_01', f'{CHAPTER}_scene_02')
    result = decision(tendency='radical', trust_delta=7)
    gm = FakeGMTransport(result)
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        assert gm.calls == []
        session_id = opening['session_id']
        assert type(session_id) is str and session_id
        assert type(opening['narrative']) is str and opening['narrative'].strip()
        assert isinstance(opening['choices'], list)
        assert len(opening['choices']) <= 4
        assert all(type(choice) is str for choice in opening['choices'])
        assert opening['persona']
        assert opening['max_turn'] == 42
        assert original_game_fields(opening) == {
            'report': expected_report(opening),
            'persona': opening['persona'],
            'stats': dict(trust=50, wealth=35, influence=35),
            'session_id': session_id,
            'chapter_id': CHAPTER,
            'turn': 1,
            'narrative': opening['narrative'],
            'current_trust': 50,
            'scene_id': 1,
            'asset_key': f'{CHAPTER}_scene_01',
            'choices': opening['choices'],
        }
        action = '광장을 둘러본다'
        response = turn(client, session_id, action)

    assert original_game_fields(response) == {
        **result,
        'report': expected_report(response, 'radical', 50, '급진형'),
        'persona': opening['persona'],
        'stats': dict(trust=57, wealth=35, influence=35),
        'session_id': session_id,
        'chapter_id': CHAPTER,
        'turn': 2,
        'current_trust': 57,
        'asset_key': f'{CHAPTER}_scene_02',
    }
    assert all(type(response[field]) is int for field in ('turn', 'current_trust', 'trust_delta', 'scene_id'))
    assert len(gm.calls) == 1
    system, context = gm.calls[0]
    assert isinstance(system, str) and system.strip()
    assert {name: context[name] for name in ('chapter_id', 'turn', 'current_trust', 'scene_id', 'recent_history', 'player_input')} == {
        'chapter_id': CHAPTER,
        'turn': 1,
        'current_trust': 50,
        'scene_id': 1,
        'recent_history': [],
        'player_input': action,
    }


@pytest.mark.parametrize('error', [TimeoutError, ConnectionError])
def test_be_02_transient_errors_fall_back_after_three_calls(error, publish_assets):
    publish_assets(f'{CHAPTER}_scene_08')
    gm = FakeGMTransport(error(), error(), error(), decision())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        session_id = opening['session_id']
        action = '광장으로 들어간다'
        response = turn(client, session_id, action)
        assert len(gm.calls) == 3
        assert gm.calls[0] == gm.calls[1] == gm.calls[2]
        assert gm.calls[0][1]['turn'] == 1
        assert gm.calls[0][1]['recent_history'] == []
        assert isinstance(response['narrative'], str) and response['narrative'].strip()
        assert original_game_fields(response) == {
            'report': expected_report(response),
            'persona': opening['persona'],
            'stats': dict(trust=50, wealth=35, influence=35),
            'session_id': session_id,
            'chapter_id': CHAPTER,
            'turn': 2,
            'narrative': response['narrative'],
            'tendency': 'moderate',
            'trust_delta': 0,
            'current_trust': 50,
            'scene_id': 8,
            'asset_key': f'{CHAPTER}_scene_08',
            'ending': None,
            'choices': [],
        }
        assert turn(client, session_id)['turn'] == 3

    context = gm.calls[-1][1]
    assert context['turn'] == 2
    assert len(context['recent_history']) == 1
    assert context['recent_history'][0]['player_input'] == action


def test_be_asset_01_start_and_turn_keep_scene_ids_with_missing_png(publish_assets):
    from app.domain.session.scene_assets import record_asset_generation_result

    fallback = f'{CHAPTER}_scene_08'
    publish_assets(fallback)
    record_asset_generation_result(f'{CHAPTER}_scene_01', None)
    record_asset_generation_result(f'{CHAPTER}_scene_02', None)

    gm = FakeGMTransport(decision(scene_id=2))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        assert (opening['scene_id'], opening['asset_key']) == (1, fallback)
        result = turn(client, opening['session_id'])
        assert (result['scene_id'], result['asset_key']) == (2, fallback)


@pytest.mark.parametrize('failures', [1, 2])
def test_be_03_successful_retry_applies_turn_once(failures):
    result = decision(trust_delta=8)
    gm = FakeGMTransport(*(ConnectionError() for _ in range(failures)), result, decision())
    with TestClient(main.create_app(gm_transport=gm)) as client:
        session_id = start(client)['session_id']
        action = '통행 허가를 요청한다'
        response = turn(client, session_id, action)
        assert len(gm.calls) == failures + 1
        assert all(call == gm.calls[0] for call in gm.calls)
        assert response['turn'] == 2
        assert response['narrative'] == result['narrative']
        assert response['choices'] == result['choices']
        assert response['current_trust'] == 58
        assert turn(client, session_id)['turn'] == 3

    context = gm.calls[-1][1]
    assert context['turn'] == 2 and context['current_trust'] == 58
    assert len(context['recent_history']) == 1
    assert context['recent_history'][0]['player_input'] == action


def test_be_06_rejects_unsupported_chapter_and_ended_session():
    gm = FakeGMTransport(decision(ending='협상이 끝났다'))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        assert client.post(START, json={'chapter_id': 'unknown'}).status_code == 404
        assert gm.calls == []
        session_id = start(client)['session_id']
        assert turn(client, session_id)['ending'] == '협상이 끝났다'
        for _ in range(2):
            response = client.post(TURN, json={'session_id': session_id, 'player_input': '다시 시작한다'})
            assert response.status_code == 409
        assert len(gm.calls) == 1


def test_be_07_clamps_upper_trust_and_allows_model_ending():
    gm = FakeGMTransport(decision(trust_delta=25), decision(trust_delta=20), decision(trust_delta=25, ending='협상이 끝났다'))
    with TestClient(main.create_app(gm_transport=gm)) as client:
        session_id = start(client)['session_id']
        turn(client, session_id)
        assert turn(client, session_id)['current_trust'] == 95
        terminal = turn(client, session_id)

    assert terminal['current_trust'] == 100
    assert terminal['trust_delta'] == 5
    assert terminal['ending'] == '협상이 끝났다'
    assert terminal['choices'] == []


@pytest.mark.parametrize('terminal_kind', ['depletion', 'limit', 'fallback'])
def test_b09_be_07_terminal_precedence_at_turn_limit(terminal_kind):
    steps = [decision() for _ in range(40)]
    if terminal_kind == 'depletion':
        steps[0] = decision(trust_delta=-30)
        steps.append(decision(trust_delta=-30, ending='협상이 끝났다'))
    elif terminal_kind == 'limit':
        steps.append(decision(ending='협상이 끝났다'))
    else:
        steps.extend(TimeoutError() for _ in range(3))

    gm = FakeGMTransport(*steps)
    with TestClient(main.create_app(gm_transport=gm)) as client:
        session_id = start(client)['session_id']
        for expected_turn in range(2, 42):
            response = turn(client, session_id, f'행동 {expected_turn}')
            assert (response['turn'], response['max_turn']) == (expected_turn, 42)
            assert response['ending'] is None
        terminal = turn(client, session_id, '마지막 행동')
        assert client.post(TURN, json={'session_id': session_id, 'player_input': '추가 행동'}).status_code == 409

    assert (terminal['turn'], terminal['max_turn']) == (42, 42)
    assert terminal['choices'] == []
    assert terminal['ending'] == ('trust_depleted' if terminal_kind == 'depletion' else 'ending_survivor')
    if terminal_kind == 'depletion':
        assert terminal['current_trust'] == 0
        assert terminal['trust_delta'] == -20
    else:
        assert terminal['current_trust'] == 50
        assert terminal['trust_delta'] == 0
    if terminal_kind == 'fallback':
        assert terminal['scene_id'] == 8
    context = gm.calls[-1][1]
    assert [entry['player_input'] for entry in context['recent_history']] == [f'행동 {number}' for number in range(38, 42)]


def test_b12_be_08_serializes_same_session_without_blocking_another():
    first_entered = Event()
    release_first = Event()
    duplicate_submitted = Event()
    contexts = []
    action = '같은 행동을 한다'

    async def gm(system_instruction, context_json):
        context = json.loads(context_json)
        contexts.append(context)
        if len(contexts) == 1:
            first_entered.set()
            assert await asyncio.to_thread(release_first.wait, 10)
        return json.dumps(decision(trust_delta=4, wealth_delta=3, influence_delta=-2))

    def duplicate_request(client, session_id):
        duplicate_submitted.set()
        return turn(client, session_id, action)

    with TestClient(main.create_app(gm_transport=gm)) as client, ThreadPoolExecutor(max_workers=3) as executor:
        first_id = start(client)['session_id']
        other_id = start(client)['session_id']
        assert first_id != other_id
        first = executor.submit(turn, client, first_id, action)
        try:
            assert first_entered.wait(5)
            duplicate = executor.submit(duplicate_request, client, first_id)
            assert duplicate_submitted.wait(5)
            other = executor.submit(turn, client, other_id, '다른 세션의 행동을 한다')
            other_response = other.result(timeout=5)
            assert not first.done()
            assert not duplicate.done()
            assert [item['player_input'] for item in contexts] == [action, '다른 세션의 행동을 한다']
        finally:
            release_first.set()
        first_response = first.result(timeout=5)
        duplicate_response = duplicate.result(timeout=5)

    assert (first_response['turn'], duplicate_response['turn'], other_response['turn']) == (2, 3, 2)
    assert (first_response['current_trust'], duplicate_response['current_trust'], other_response['current_trust']) == (54, 58, 54)
    assert contexts[1]['recent_history'] == []
    assert contexts[2]['turn'] == 2
    assert [record['player_input'] for record in contexts[2]['recent_history']] == [action]
    assert [item['stats'] for item in (first_response, duplicate_response, other_response)] == [
        dict(trust=54, wealth=38, influence=33),
        dict(trust=58, wealth=41, influence=31),
        dict(trust=54, wealth=38, influence=33),
    ]


def expected_report(body, latest=None, score=None, kind=None, reaction=None):
    return dict(persona=body['persona'], stats=body['stats'], latest_tendency=latest,
                madness_score=score, player_type=kind, npc_reaction=reaction)


@pytest.mark.parametrize('sequence,scores', [
    ('mrx', [0, 33, 67]), ('xrm', [100, 67, 33]),
    ('rmrrrrm', [50, 17, 33, 40, 43, 45, 34]),
    ('rxrrrrx', [50, 83, 67, 60, 57, 55, 66]),
    ('rmmmmmmr', [50, 17, 8, 5, 3, 2, 2, 13]),
    ('-m-x', [None, 0, 0, 67]),
])
def test_report_progression(sequence, scores):
    tendencies = dict(m='moderate', r='radical', x='madness')
    results = []
    for key in sequence:
        if key == '-':
            results.extend([TimeoutError()] * 3)
        else:
            results.append(decision(tendency=tendencies[key], npc_reaction=' 환호 ' if key == 'm' else ' '))
    gm = FakeGMTransport(*results)
    with TestClient(main.create_app(gm_transport=gm)) as client:
        opening = start(client)
        for key, score in zip(sequence, scores, strict=True):
            body = turn(client, opening['session_id'])
            kind = None if score is None else '온건형' if score <= 33 else '급진형' if score <= 66 else '광기형'
            assert body['report'] == expected_report(
                body, tendencies.get(key), score, kind, '환호' if key == 'm' else None
            )
            assert body['stats']['trust'] == body['current_trust']
            history = gm.calls[-1][1]['recent_history']
            assert len(history) == min(body['turn'] - 2, 4)
            assert all(k not in json.dumps(history) for k in ('"report"', 'is_fallback'))
    assert len(gm.calls) == len(results)


def test_report_contract():
    with TestClient(main.create_app()) as client:
        schemas = client.get('/openapi.json').json()['components']['schemas']
    for name in ('StartResponse', 'TurnResponse'):
        assert 'report' in schemas[name]['required']
    report = schemas['PlayerStatusReport']
    assert set(report['required']) == set(report['properties']) == {
        'persona', 'stats', 'latest_tendency', 'madness_score', 'player_type', 'npc_reaction'
    }
    score = report['properties']['madness_score']['anyOf']
    assert {'type': 'null'} in score
    assert any(t.get('minimum') == 0 and t.get('maximum') == 100 for t in score)


@pytest.mark.parametrize('reaction', [None, '', '  ', ' 환호 '])
def test_optional_reaction_schema(reaction):
    from app.schemas.gm import GMDecision

    schema = GMDecision.model_json_schema()
    assert 'npc_reaction' not in schema['required']
    assert {v['type'] for v in schema['properties']['npc_reaction']['anyOf']} == {'string', 'null'}
    data = decision(npc_reaction=reaction)
    assert GMDecision.model_validate_json(json.dumps(data)).npc_reaction == ((reaction or '').strip() or None)
    gm = FakeGMTransport(data)
    with TestClient(main.create_app(gm_transport=gm)) as client:
        body = turn(client, start(client)['session_id'])
    assert len(gm.calls) == 1 and 'npc_reaction' in gm.calls[0][0]
    assert body['report']['npc_reaction'] == ((reaction or '').strip() or None)


@pytest.mark.parametrize("failure", ["unconfigured", "exception", "timeout", "invalid"])
def test_ending_epilogue_falls_back_deterministically(failure, monkeypatch):
    from dataclasses import replace

    monkeypatch.setitem(main.CHAPTERS, CHAPTER, replace(main.CHAPTERS[CHAPTER], max_turn=3))
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "0.01")
    calls = []
    summary = "시민들과 함께 의회에 청원했다."

    async def summarize(*_):
        return json.dumps({"summary": summary})

    async def broken_epilogue(instruction, context):
        calls.append(json.loads(context))
        if failure == "timeout":
            await asyncio.sleep(1)
        if failure == "exception":
            raise ConnectionError("provider failure")
        return json.dumps({"ending_title": " ", "epilogue": "후일담", "real_history_diff": "실제 역사"})

    expected = None
    for _ in range(2):
        gm = FakeGMTransport(decision(), decision())
        with TestClient(main.create_app(
            gm_transport=gm, stage_summary_transport=summarize,
            ending_epilogue_transport=None if failure == "unconfigured" else broken_epilogue,
        )) as client:
            session_id = start(client)["session_id"]
            assert turn(client, session_id)["ending_detail"] is None
            terminal = turn(client, session_id)
        assert terminal["ending"] == "ending_survivor"
        detail = terminal["ending_detail"]
        assert detail["ending_title"] == "격변을 건넌 사람"
        assert summary in detail["epilogue"]
        assert "실제 역사" in detail["real_history_diff"]
        if expected is None:
            expected = detail
        assert detail == expected

    assert len(calls) == (0 if failure == "unconfigured" else 2)
