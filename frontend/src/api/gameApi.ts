export type StartRequest = { chapter_id: string; persona_input?: string | null };
export type TurnRequest = { session_id: string; player_input: string };
export type ManualSaveRequest = { session_id: string; turn: number };
export type ManualSaveResponse = ManualSaveRequest & { save: { status: 'saved'; operation: 'manual' } };
export type TurnSave = { status: 'not_attempted' } | { status: 'saved'; operation: 'automatic' } | { status: 'archived'; operation: 'ending' } | { status: 'failed'; operation: 'automatic' | 'ending'; stage: string };

type SceneId = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10;

type Persona = { key: string; value: string }[];
type PlayerStats = { trust: number; wealth: number; influence: number };
type Tendency = 'moderate' | 'radical' | 'madness';
export type SceneImageStatus = { entry_turn: number; status: 'pending' } | { entry_turn: number; status: 'ready'; image_url: string } | { entry_turn: number; status: 'fallback'; reason: string };

export type PlayerStatusReport = {
  persona: Persona;
  stats: PlayerStats;
  latest_tendency: Tendency | null;
  madness_score: number | null;
  player_type: '온건형' | '급진형' | '광기형' | null;
  npc_reaction: string | null;
};

type GameResponse = {
  max_turn?: number;
  scene_entry_turn?: number | null;
  scene_image?: SceneImageStatus | null;
  session_id: string;
  chapter_id: string;
  narrative: string;
  scene_id: SceneId;
  asset_key: string;
  choices: string[];
  current_trust: number;
  persona: Persona;
  stats: PlayerStats;
  report: PlayerStatusReport;
};

export type StartResponse = GameResponse & { turn: 1 };

export type TurnResponse = GameResponse & {
  turn: number;
  tendency: Tendency;
  trust_delta: number;
  ending: string | null;
  save?: TurnSave;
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
  body: StartRequest | TurnRequest | ManualSaveRequest,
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

export function startGame(
  chapterId: string,
  personaInput: string | null,
  signal?: AbortSignal,
): Promise<StartResponse> {
  return postGame('/api/game/start', { chapter_id: chapterId, persona_input: personaInput }, signal);
}

export function submitTurn(sessionId: string, playerInput: string, signal?: AbortSignal): Promise<TurnResponse> {
  return postGame('/api/game/turn', { session_id: sessionId, player_input: playerInput }, signal);
}

export function saveGame(request: ManualSaveRequest, signal?: AbortSignal): Promise<ManualSaveResponse> {
  return postGame('/api/game/save', request, signal);
}
