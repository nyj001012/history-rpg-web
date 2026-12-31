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

export type SourceProgress = { sequence: number; total: number; title: string };

type GameResponse = {
  source_progress: SourceProgress | null;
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

export type EndingDetail = {
  ending_title: string;
  epilogue: string;
  real_history_diff: string;
};

export type EndingArchiveItem = {
  session_id: string;
  chapter_id: string;
  ending_code: string;
  ending_title: string;
  epilogue: string | null;
  real_history_diff: string | null;
  ended_at: string;
  scene_image: SceneImageStatus | null;
};

export type TurnResponse = GameResponse & {
  turn: number;
  tendency: Tendency;
  trust_delta: number;
  ending: string | null;
  ending_detail: EndingDetail | null;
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
  scene_images: SceneImageStatus[];
};

type ResumeResponse =
  | { status: 'no_save' }
  | { status: 'loaded'; saved_turn: number; session: ResumedSession; history: ResumeHistoryEntry[] };

type WireGameResponse<Body extends GameResponse> =
  Omit<Body, 'source_progress'> & { source_progress?: unknown };

type WireTurnResponse = Omit<WireGameResponse<TurnResponse>, 'ending_detail'> & { ending_detail?: unknown };

type WireEndingArchiveItem = Omit<EndingArchiveItem, 'epilogue' | 'real_history_diff'> & {
  epilogue?: unknown;
  real_history_diff?: unknown;
};

type WireResumeResponse =
  | { status: 'no_save' }
  | { status: 'loaded'; saved_turn: number; session: Omit<WireGameResponse<ResumedSession>, 'scene_images'> & { scene_images?: unknown }; history: ResumeHistoryEntry[] };

function parseSceneImages(value: unknown): SceneImageStatus[] {
  if (!Array.isArray(value)) return [];
  const images: SceneImageStatus[] = [];
  const turns = new Set<number>();
  for (const item of value) {
    if (typeof item !== 'object' || item === null) continue;
    const { entry_turn: entryTurn, status, image_url: imageUrl, reason } = item as Record<string, unknown>;
    if (typeof entryTurn !== 'number' || !Number.isSafeInteger(entryTurn) || entryTurn < 1 || turns.has(entryTurn)) continue;
    if (status === 'pending') images.push({ entry_turn: entryTurn, status });
    else if (status === 'ready' && typeof imageUrl === 'string' && imageUrl.trim()) {
      images.push({ entry_turn: entryTurn, status, image_url: imageUrl });
    } else if (status === 'fallback' && typeof reason === 'string' && reason.trim()) {
      images.push({ entry_turn: entryTurn, status, reason });
    } else continue;
    turns.add(entryTurn);
  }
  return images.sort((first, second) => first.entry_turn - second.entry_turn);
}

function parseSourceProgress(value: unknown): SourceProgress | null {
  if (typeof value !== 'object' || value === null) return null;

  const { sequence, total, title } = value as Record<string, unknown>;
  if (typeof sequence !== 'number' || !Number.isSafeInteger(sequence) || sequence < 1 ||
      typeof total !== 'number' || !Number.isSafeInteger(total) || total < sequence ||
      typeof title !== 'string' || !title.trim()) {
    return null;
  }
  return { sequence, total, title };
}

function parseOptionalText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null;
}

function parseEndingDetail(value: unknown): EndingDetail | null {
  if (typeof value !== 'object' || value === null) return null;
  const detail = value as Record<string, unknown>;
  const endingTitle = parseOptionalText(detail.ending_title);
  const epilogue = parseOptionalText(detail.epilogue);
  const realHistoryDiff = parseOptionalText(detail.real_history_diff);
  if (!endingTitle || !epilogue || !realHistoryDiff) return null;
  return { ending_title: endingTitle, epilogue, real_history_diff: realHistoryDiff };
}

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

export async function startGame(
  chapterId: string,
  personaInput: string | null,
  signal?: AbortSignal,
): Promise<StartResponse> {
  const result = await postGame<WireGameResponse<StartResponse>>(
    '/api/game/start', { chapter_id: chapterId, persona_input: personaInput }, signal,
  );
  return { ...result, source_progress: parseSourceProgress(result.source_progress) };
}

export async function loadSavepoint(chapterId: string, signal?: AbortSignal): Promise<ResumeResponse> {
  const result = await requestGame<WireResumeResponse | null>(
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
      return { ...result, session: {
        ...session,
        scene_images: parseSceneImages(session.scene_images),
        source_progress: parseSourceProgress(session.source_progress),
      } };
    }
  }
  throw new GameApiError('저장된 게임의 응답을 읽을 수 없습니다.');
}

export async function submitTurn(sessionId: string, playerInput: string, signal?: AbortSignal): Promise<TurnResponse> {
  const result = await postGame<WireTurnResponse>(
    '/api/game/turn', { session_id: sessionId, player_input: playerInput }, signal,
  );
  return {
    ...result,
    source_progress: parseSourceProgress(result.source_progress),
    ending_detail: parseEndingDetail(result.ending_detail),
  };
}

export async function loadEndings(signal?: AbortSignal): Promise<EndingArchiveItem[]> {
  const result = await requestGame<{ items: WireEndingArchiveItem[] }>('/api/game/endings', { method: 'GET', signal });
  return result.items.map((item) => ({
    ...item,
    epilogue: parseOptionalText(item.epilogue),
    real_history_diff: parseOptionalText(item.real_history_diff),
  }));
}

export function saveGame(request: ManualSaveRequest, signal?: AbortSignal): Promise<ManualSaveResponse> {
  return postGame('/api/game/save', request, signal);
}
