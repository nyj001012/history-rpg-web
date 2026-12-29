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

export type ResumeHistoryEntry = {
  turn: number;
  narrative: string;
  choices: string[];
  player_input: string | null;
  trust_delta: number | null;
};

export type ResumedSession = GameResponse & {
  turn: number;
  max_turn: number;
  scene_entry_turn: number | null;
  scene_image: SceneImageStatus | null;
};

type ResumeResponse =
  | { status: 'no_save' }
  | { status: 'loaded'; saved_turn: number; session: ResumedSession; history: ResumeHistoryEntry[] };

export class GameApiError extends Error {
  readonly status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = 'GameApiError';
    this.status = status;
  }
}

async function requestGame<ResponseBody>(path: string, options: RequestInit): Promise<ResponseBody> {
  let response: Response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new GameApiError('게임 서버에 연결할 수 없습니다.');
  }

  if (!response.ok) {
    const body: { detail?: unknown } | null = await response.json().catch(() => null);
    const detail = typeof body?.detail === 'string' ? body.detail.trim() : '';
    throw new GameApiError(detail || `게임 서버가 오류를 반환했습니다 (${response.status}).`, response.status);
  }

  return response.json();
}

function postGame<ResponseBody>(
  path: string,
  body: StartRequest | TurnRequest | ManualSaveRequest,
  signal?: AbortSignal,
): Promise<ResponseBody> {
  return requestGame(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
}

export function startGame(
  chapterId: string,
  personaInput: string | null,
  signal?: AbortSignal,
): Promise<StartResponse> {
  return postGame('/api/game/start', { chapter_id: chapterId, persona_input: personaInput }, signal);
}

export async function loadSavepoint(chapterId: string, signal?: AbortSignal): Promise<ResumeResponse> {
  const result = await requestGame<ResumeResponse | null>(
    `/api/game/chapters/${encodeURIComponent(chapterId)}/savepoint`,
    { method: 'GET', signal, cache: 'no-store' },
  );
  if (result?.status === 'no_save') return result;
  if (result?.status === 'loaded') {
    const { session, saved_turn: savedTurn, history } = result;
    if (session?.session_id && session.chapter_id === chapterId &&
        session.turn === savedTurn && savedTurn > 0 &&
        session.report?.stats && Array.isArray(session.report.persona) &&
        Array.isArray(session.choices) && Array.isArray(history) && history.length === savedTurn) {
      return result;
    }
  }
  throw new GameApiError('저장된 게임의 응답을 읽을 수 없습니다.');
}

export function submitTurn(sessionId: string, playerInput: string, signal?: AbortSignal): Promise<TurnResponse> {
  return postGame('/api/game/turn', { session_id: sessionId, player_input: playerInput }, signal);
}

export function saveGame(request: ManualSaveRequest, signal?: AbortSignal): Promise<ManualSaveResponse> {
  return postGame('/api/game/save', request, signal);
}
