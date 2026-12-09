export type StartRequest = { chapter_id: string };
export type TurnRequest = { session_id: string; player_input: string };

type SceneId = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10;

type GameResponse = {
  session_id: string;
  chapter_id: string;
  narrative: string;
  scene_id: SceneId;
  asset_key: string;
  choices: string[];
};

export type StartResponse = GameResponse & { turn: 1; current_trust: 50 };

export type TurnResponse = GameResponse & {
  turn: number;
  current_trust: number;
  tendency: 'moderate' | 'radical' | 'madness';
  trust_delta: number;
  ending: string | null;
};

export class GameApiError extends Error {
  readonly status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = 'GameApiError';
    this.status = status;
  }
}

async function postGame<ResponseBody>(
  path: string,
  body: StartRequest | TurnRequest,
  signal?: AbortSignal,
): Promise<ResponseBody> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new GameApiError('게임 서버에 연결할 수 없습니다.');
  }

  if (!response.ok) {
    const body: { detail?: unknown } | null = await response.json().catch(() => null);
    const detail = typeof body?.detail === 'string' ? body.detail.trim() : '';
    throw new GameApiError(detail || `게임 서버가 오류를 반환했습니다 (${response.status}).`, response.status);
  }

  return response.json();
}

export function startGame(chapterId: string, signal?: AbortSignal): Promise<StartResponse> {
  return postGame('/api/game/start', { chapter_id: chapterId }, signal);
}

export function submitTurn(sessionId: string, playerInput: string, signal?: AbortSignal): Promise<TurnResponse> {
  return postGame('/api/game/turn', { session_id: sessionId, player_input: playerInput }, signal);
}
