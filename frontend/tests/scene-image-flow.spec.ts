import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const archivePath = '/#endings';
const chapterId = 'ch1_revolution';
const sessionId = 'scene-flow';
const openingNarrative = '새벽 안개가 골목에 내려앉습니다.';
const openingChoice = '운하 쪽으로 걸어간다';
const nextNarrative = '운하 건너편에서 횃불이 보입니다.';
const nextChoice = '횃불이 있는 쪽을 살핀다';
const stats = { trust: 50, wealth: 35, influence: 35 };
const pixelPng = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
  'base64',
);
const statusPath = (id: string, turn: number) => `/api/game/sessions/${id}/scene-images/${turn}`;
const imagePath = (id: string, turn: number) => `${statusPath(id, turn)}/content`;
const pending = (entry_turn: number) => ({ status: 'pending', entry_turn });
const ready = (id: string, entry_turn: number) => ({ status: 'ready', entry_turn, image_url: imagePath(id, entry_turn) });
const loaded = (page: Page, id: string, turn: number) => page.locator(`img[src="${imagePath(id, turn)}"]`);
const fallbackCard = (page: Page) => page.getByRole('region', { name: '장면 이미지 대체 카드' });
const generationStatus = (page: Page) => page.getByRole('status').filter({ hasText: /생성/ });
const loadingCard = (page: Page) => page.getByRole('status').and(page.locator('.chat-loading-card'));
const chatLoadingCard = (page: Page) => page.getByRole('log').getByRole('status').and(page.locator('.chat-loading-card:last-child'));
const actionInput = (page: Page) => page.getByRole('textbox', { name: '당신의 행동' });

const initial = {
  session_id: sessionId, chapter_id: chapterId, turn: 1, scene_id: 1, asset_key: 'ch1_revolution_scene_01',
  narrative: openingNarrative, choices: [openingChoice], current_trust: 50, persona: [], stats,
  report: { persona: [], stats, latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null },
};

async function startGame(page: Page, extra: Record<string, unknown> = {}) {
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => route.fulfill({ json: { status: 'no_save' } }));
  await page.route('**/api/game/start', (route) => route.fulfill({ json: { ...initial, ...extra } }));
  await page.goto(chapterPath);
  await confirmPersona(page);
}

async function serveImage(page: Page, id: string, turn: number) {
  await page.route(`**${imagePath(id, turn)}`, (route) => route.fulfill({ contentType: 'image/png', body: pixelPng }));
}

async function expectSceneWaiting(page: Page, narrative: string, choice: string) {
  const card = chatLoadingCard(page);
  const message = '장면과 이야기를 준비하고 있습니다.';
  await expect(card).toBeVisible();
  await expect(card).toHaveText(message);
  await expect(card.locator('.chat-loading-dot')).toHaveCount(3);
  await expect(card.locator('.chat-loading-dot').first()).toBeVisible();
  await expect(page.getByText(message, { exact: true })).toHaveCount(1);
  await expect(page.getByText(narrative, { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: choice, exact: true })).toHaveCount(0);
  await expect(actionInput(page)).toBeDisabled();
}

async function expectSceneRevealed(page: Page, bubble: string, narrative: string, choice: string) {
  const followingMessage = page.getByRole('log').locator(`:scope > ${bubble} + *`).filter({ hasText: narrative });
  await expect(followingMessage).toBeVisible();
  await expect(page.getByRole('button', { name: choice, exact: true })).toBeEnabled();
  await expect(actionInput(page)).toBeEditable();
  await expect(loadingCard(page)).toHaveCount(0);
}

const imageBubble = (turn: number) => `:has(img[src="${imagePath(sessionId, turn)}"])`;
const fallbackBubble = ':has([aria-label="장면 이미지 대체 카드"])';

test.use({ reducedMotion: 'reduce' });

for (const { status, detail } of [
  { status: 404, detail: '지원하지 않는 챕터입니다.' },
  { status: 500, detail: '챕터 이미지 설정을 사용할 수 없습니다.' },
  { status: 503, detail: '챕터 설정을 일시적으로 조회할 수 없습니다.' },
]) {
  test(`FE-92-01 시작 오류 ${status}의 상세 메시지를 표시한다`, async ({ page }) => {
    await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => route.fulfill({ json: { status: 'no_save' } }));
    await page.route('**/api/game/start', (route) => route.fulfill({ status, json: { detail } }));

    await page.goto(chapterPath);
    await confirmPersona(page);

    await expect(page.getByRole('alert')).toContainText(detail);
  });
}

test('FE-128 저장 조회와 게임 시작 대기에 로딩 카드를 표시한다', async ({ page }) => {
  let releaseLoad = () => {};
  let releaseStart = () => {};
  const load = new Promise<void>(resolve => { releaseLoad = resolve; });
  const start = new Promise<void>(resolve => { releaseStart = resolve; });
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, async route => {
    await load;
    await route.fulfill({ json: { status: 'no_save' } });
  });
  await page.route('**/api/game/start', async route => {
    await start;
    await route.fulfill({ json: initial });
  });

  try {
    await page.goto(chapterPath);
    await expect(loadingCard(page)).toHaveText('저장된 게임을 불러오는 중입니다.');
    releaseLoad();
    await expect(loadingCard(page)).toHaveCount(0);

    await confirmPersona(page);
    await expect(loadingCard(page)).toHaveText('첫 장면을 준비하고 있습니다.');
    releaseStart();

    await expectSceneRevealed(page, fallbackBubble, openingNarrative, openingChoice);
  } finally {
    releaseLoad();
    releaseStart();
  }
});

test('FE-130 저장한 두 장면 이미지를 다시 불러와 각 서사 위에 표시한다', async ({ page }) => {
  const openingImage = ready(sessionId, 1);
  const latestImage = ready(sessionId, 2);
  const latest = {
    ...initial, turn: 2, max_turn: 42, scene_id: 2, asset_key: 'ch1_revolution_scene_02',
    narrative: nextNarrative, choices: [nextChoice], trust_delta: 0, ending: null,
    scene_entry_turn: 2, scene_image: latestImage,
  };
  let saved = false;
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => route.fulfill({
    json: saved ? {
      status: 'loaded', saved_turn: latest.turn,
      session: { ...latest, scene_images: [pending(1), latestImage] },
      history: [
        { turn: 1, narrative: openingNarrative, choices: [openingChoice], player_input: null, trust_delta: null },
        { turn: 2, narrative: nextNarrative, choices: [nextChoice], player_input: openingChoice, trust_delta: 0 },
      ],
    } : { status: 'no_save' },
  }));
  await page.route('**/api/game/start', route => route.fulfill({
    json: { ...initial, scene_entry_turn: 1, scene_image: openingImage },
  }));
  await page.route('**/api/game/turn', route => route.fulfill({ json: latest }));
  await page.route('**/api/game/save', route => {
    expect(route.request().postDataJSON()).toEqual({ session_id: sessionId, turn: 2 });
    saved = true;
    return route.fulfill({ json: { session_id: sessionId, turn: 2, save: { status: 'saved', operation: 'manual' } } });
  });
  await page.route(`**${statusPath(sessionId, 1)}`, route => route.fulfill({
    json: { session_id: sessionId, scene_image: openingImage },
  }));
  await serveImage(page, sessionId, 1);
  await serveImage(page, sessionId, 2);

  await page.goto(chapterPath);
  await confirmPersona(page);
  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expectSceneRevealed(page, imageBubble(2), nextNarrative, nextChoice);
  await page.getByRole('button', { name: '저장', exact: true }).click();
  await expect(page.getByRole('button', { name: '저장됨' })).toBeDisabled();

  await page.reload();
  await expectSceneRevealed(page, imageBubble(2), nextNarrative, nextChoice);
  await expectSceneRevealed(page, imageBubble(1), openingNarrative, nextChoice);
  const images = page.getByRole('log').getByRole('img', { name: '장면 이미지' });
  await expect(images).toHaveCount(2);
  for (const turn of [1, 2]) {
    await expect(images.nth(turn - 1)).toHaveAttribute('src', imagePath(sessionId, turn));
    await expect(images.nth(turn - 1)).toHaveJSProperty('naturalWidth', 1);
  }
});

test('FE-126 첫 장면 준비가 끝나면 이미지와 서사 및 선택지를 함께 표시한다', async ({ page }) => {
  await page.clock.install();
  const unexpectedRequests: string[] = [];
  await page.route('**/*', (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/') || ['fetch', 'xhr'].includes(request.resourceType())) {
      unexpectedRequests.push(`${request.method()} ${url.pathname}${url.search}`);
      return route.abort();
    }
    return route.fallback();
  });

  await page.route(`**${statusPath(sessionId, 1)}`, (route) => route.fulfill({
    json: { session_id: sessionId, scene_image: ready(sessionId, 1) },
  }));
  await serveImage(page, sessionId, 1);
  await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });

  await expectSceneWaiting(page, openingNarrative, openingChoice);
  await page.clock.runFor(2_500);
  await expectSceneRevealed(page, imageBubble(1), openingNarrative, openingChoice);
  await expect(loaded(page, sessionId, 1)).toHaveJSProperty('naturalWidth', 1);
  await expect(page.locator('.chat-header').getByRole('img', { name: '장면 이미지' })).toHaveCount(0);
  expect(unexpectedRequests).toEqual([]);
});

test('FE-126 모바일에서 새 장면은 일치하는 결과를 기다리고 이전 장면을 대화에 남긴다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.install();
  let reads = 0;
  await page.route(`**${statusPath(sessionId, 2)}`, (route) => {
    reads += 1;
    return route.fulfill({
      json: {
        session_id: reads === 1 ? 'another-session' : sessionId,
        scene_image: reads === 2 ? pending(2) : ready(sessionId, 2),
      },
    });
  });
  let releaseTurn = () => {};
  const turn = new Promise<void>(resolve => { releaseTurn = resolve; });
  await page.route('**/api/game/turn', async (route) => {
    await turn;
    await route.fulfill({
      json: {
        ...initial, turn: 2, scene_id: 2, narrative: nextNarrative, choices: [nextChoice],
        asset_key: 'ch1_revolution_scene_02', tendency: 'moderate', trust_delta: 0, ending: null,
        scene_entry_turn: 2, scene_image: pending(2),
      },
    });
  });
  await serveImage(page, sessionId, 1);
  await serveImage(page, sessionId, 2);
  await startGame(page, { scene_entry_turn: 1, scene_image: ready(sessionId, 1) });
  await expectSceneRevealed(page, imageBubble(1), openingNarrative, openingChoice);

  try {
    await page.getByRole('button', { name: openingChoice, exact: true }).click();
    const card = chatLoadingCard(page);
    const message = '턴 응답을 기다리는 중입니다.';
    await expect(card).toHaveText(message);
    await expect(page.getByText(message, { exact: true })).toHaveCount(1);
    const dot = card.locator('.chat-loading-dot').first();
    await expect(card.locator('.chat-loading-dot')).toHaveCount(3);
    await expect(dot).toBeInViewport();
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await expect(dot).toHaveCSS('animation-iteration-count', 'infinite');
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await expect(dot).toHaveCSS('animation-name', 'none');
    await expect(page.getByText(nextNarrative, { exact: true })).toHaveCount(0);
  } finally {
    releaseTurn();
  }

  await expectSceneWaiting(page, nextNarrative, nextChoice);
  await expect(page.getByRole('log').getByText(openingChoice, { exact: true })).toBeVisible();
  await expect(loaded(page, sessionId, 1)).toBeVisible();

  for (const expectedReads of [1, 2]) {
    await page.clock.runFor(2_500);
    await expect.poll(() => reads).toBe(expectedReads);
    await expectSceneWaiting(page, nextNarrative, nextChoice);
    await expect(loaded(page, sessionId, 2)).toHaveCount(0);
  }
  await page.clock.runFor(2_500);
  await expectSceneRevealed(page, imageBubble(2), nextNarrative, nextChoice);
  await expect(loaded(page, sessionId, 2)).toHaveJSProperty('naturalWidth', 1);
  await expect(page.getByRole('log').getByRole('img', { name: '장면 이미지' })).toHaveCount(2);
});

for (const reason of ['legacy', 'limit_reached', 'generation_failed']) {
  test(`FE-02 ${reason} 상태에서 대체 카드를 표시하고 조회하지 않는다`, async ({ page }) => {
    await page.clock.install();
    let requests = 0;
    let staticRequests = 0;
    await page.route('**/assets/scenes/*.png', (route) => {
      staticRequests += 1;
      return route.fulfill({ contentType: 'image/png', body: pixelPng });
    });
    await page.route(`**${statusPath(sessionId, 1)}`, (route) => {
      requests += 1;
      return route.fulfill({ status: 404 });
    });
    await startGame(page, reason === 'legacy' ? {} : {
      scene_entry_turn: 1, scene_image: { status: 'fallback', entry_turn: 1, reason },
    });
    await expectSceneRevealed(page, fallbackBubble, openingNarrative, openingChoice);
    await page.clock.runFor(4_500);
    expect(requests).toBe(0);
    expect(staticRequests).toBe(0);
  });
}

test('FE-126 이미지 생성이 실패하면 대체 카드와 서사 및 선택지를 함께 표시한다', async ({ page }) => {
  await page.clock.install();
  let reads = 0;
  await page.route(`**${statusPath(sessionId, 1)}`, (route) => {
    reads += 1;
    return route.fulfill({
      json: { session_id: sessionId, scene_image: { status: 'fallback', entry_turn: 1, reason: 'generation_failed' } },
    });
  });
  await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
  await expectSceneWaiting(page, openingNarrative, openingChoice);
  await page.clock.runFor(2_500);
  await expectSceneRevealed(page, fallbackBubble, openingNarrative, openingChoice);
  await page.clock.runFor(4_500);
  expect(reads).toBe(1);
});

test('FE-126 조회가 응답하지 않아도 25초가 지나면 대체 카드와 서사를 표시한다', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-15T12:00:00Z') });
  await page.clock.pauseAt(new Date('2026-12-15T12:01:00Z'));
  let releaseResponse = () => {};
  const response = new Promise<void>((resolve) => { releaseResponse = resolve; });
  let reads = 0;
  await page.route(`**${statusPath(sessionId, 1)}`, async (route) => {
    reads += 1;
    await response;
    await route.fulfill({ json: { session_id: sessionId, scene_image: ready(sessionId, 1) } }).catch(() => {});
  });
  await serveImage(page, sessionId, 1);

  try {
    await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
    await expectSceneWaiting(page, openingNarrative, openingChoice);
    await page.clock.runFor(24_000);
    await expect.poll(() => reads).toBe(1);
    await expectSceneWaiting(page, openingNarrative, openingChoice);
    await page.clock.runFor(1_500);
    await expectSceneRevealed(page, fallbackBubble, openingNarrative, openingChoice);
    releaseResponse();
    await page.clock.runFor(4_500);
    await expect(fallbackCard(page)).toBeVisible();
    await expect(loaded(page, sessionId, 1)).toHaveCount(0);
    expect(reads).toBe(1);
  } finally {
    releaseResponse();
  }
});

test('FE-02 엔딩 조회 실패와 빈 목록을 구분한다', async ({ page }) => {
  let failed = true;
  await page.route('**/api/game/endings', (route) => failed
    ? route.fulfill({ status: 503, json: { detail: 'Ending archive unavailable' } })
    : route.fulfill({ json: { items: [] } }));
  await page.goto(archivePath);
  await expect(page.getByText(/엔딩.*(불러올 수 없|불러오지 못|조회.*실패)/)).toBeVisible();
  failed = false;
  await page.reload();
  await expect(page.getByText(/(아직|저장된|기록된).*엔딩.*없/)).toBeVisible();
  await expect(page.getByText(/엔딩.*(불러올 수 없|불러오지 못|조회.*실패)/)).toHaveCount(0);
});

test('엔딩 기록실은 있는 에필로그와 역사 비교만 표시한다', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const record = (id: string, title: string) => ({
    session_id: id,
    chapter_id: chapterId,
    ending_code: id,
    ending_title: title,
    ended_at: '2026-12-15T00:00:00Z',
    scene_image: null,
  });
  const complete = {
    ...record('complete', '협약의 아침'),
    epilogue: '협상단은 해가 뜨자 광장으로 돌아왔다.',
    real_history_diff: '실제 역사에서는 봉건적 특권이 폐지됐다.',
  };
  const historyOnly = {
    ...record('history-only', '의회의 서명'),
    epilogue: null,
    real_history_diff: '당시 국민의회는 권리 선언을 채택했다.',
  };
  const epilogueOnly = {
    ...record('epilogue-only', '광장의 서신'),
    epilogue: '대표들은 각자의 마을로 소식을 보냈다.',
    real_history_diff: '  ',
  };
  const older = record('older', '오래된 기록');
  await page.route('**/api/game/endings', route => route.fulfill({
    json: { items: [complete, historyOnly, epilogueOnly, older] },
  }));

  await page.goto(archivePath);
  const card = (title: string) => page.getByRole('article', { name: title });
  await expect(card(complete.ending_title).getByRole('heading', { name: '에필로그' })).toBeVisible();
  await expect(card(complete.ending_title).getByText(complete.epilogue)).toBeVisible();
  await expect(card(complete.ending_title).getByRole('heading', { name: '실제 역사와의 비교' })).toBeVisible();
  await expect(card(complete.ending_title).getByText(complete.real_history_diff)).toBeVisible();

  const historyCard = card(historyOnly.ending_title);
  await expect(historyCard.getByText(historyOnly.real_history_diff)).toBeVisible();
  await expect(historyCard.getByRole('heading', { name: '에필로그' })).toHaveCount(0);

  const epilogueCard = card(epilogueOnly.ending_title);
  await expect(epilogueCard.getByText(epilogueOnly.epilogue)).toBeVisible();
  await expect(epilogueCard.getByRole('heading', { name: '실제 역사와의 비교' })).toHaveCount(0);

  const olderCard = card(older.ending_title);
  await expect(olderCard).toBeVisible();
  await expect(olderCard.getByRole('heading')).toHaveText([older.ending_title]);
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('FE-02 대기 엔딩만 갱신하고 다시 열면 저장된 장면을 표시한다', async ({ page }) => {
  await page.clock.install();
  const pendingId = 'archive-pending';
  const storedId = 'archive-stored';
  let available = false;
  const reads: string[] = [];
  const record = (id: string, ending_title: string, scene_image: object) => ({
    session_id: id, chapter_id: chapterId, ending_code: id, ending_title, scene_image,
    real_history_diff: null, ended_at: '2026-12-15T00:00:00Z',
  });
  await page.route('**/api/game/endings', (route) => route.fulfill({
    json: { items: [
      record(pendingId, '독립한 운하', available ? ready(pendingId, 2) : pending(2)),
      record(storedId, '오래된 광장의 평화', ready(storedId, 3)),
    ] },
  }));
  for (const { id, turn } of [{ id: pendingId, turn: 2 }, { id: storedId, turn: 3 }]) {
    await serveImage(page, id, turn);
    await page.route(`**${statusPath(id, turn)}`, (route) => {
      reads.push(id);
      available = true;
      return route.fulfill({ json: { session_id: id, scene_image: ready(id, turn) } });
    });
  }
  await page.goto(archivePath);
  await expect(page.getByRole('heading', { name: '독립한 운하', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '오래된 광장의 평화', exact: true })).toBeVisible();
  await expect(generationStatus(page)).toBeVisible();
  await expect(loaded(page, storedId, 3)).toHaveJSProperty('naturalWidth', 1);
  await page.clock.runFor(2_500);
  await expect(loaded(page, pendingId, 2)).toHaveJSProperty('naturalWidth', 1);
  await expect(loaded(page, storedId, 3)).toBeVisible();
  expect(reads).toEqual([pendingId]);

  await page.reload();
  await expect(loaded(page, pendingId, 2)).toHaveJSProperty('naturalWidth', 1);
  await expect(loaded(page, storedId, 3)).toHaveJSProperty('naturalWidth', 1);
  await page.clock.runFor(4_500);
  expect(reads).toEqual([pendingId]);

  const chapterFilter = page.getByRole('group', { name: '챕터 필터' });
  await chapterFilter.getByRole('button', { name: '조선의 마지막 밤' }).click();
  await expect(page.getByRole('status').filter({ hasText: '이 챕터에 기록된 엔딩이 없습니다.' })).toBeVisible();
  await expect(loaded(page, pendingId, 2)).toHaveCount(0);
  await expect(loaded(page, storedId, 3)).toHaveCount(0);
});

test('FE-126 같은 장면 진입 번호를 받은 턴은 서사를 바로 표시하고 이미지를 추가하지 않는다', async ({ page }) => {
  await page.clock.install();
  let reads = 0;
  await page.route(`**${statusPath(sessionId, 1)}`, (route) => {
    reads += 1;
    return route.fulfill({ json: { session_id: sessionId, scene_image: ready(sessionId, 1) } });
  });
  await page.route('**/api/game/turn', (route) => route.fulfill({
    json: {
      ...initial, turn: 2, scene_id: 2, narrative: nextNarrative, choices: [nextChoice],
      asset_key: 'ch1_revolution_scene_02', tendency: 'moderate', trust_delta: 0, ending: null,
      scene_entry_turn: 1, scene_image: pending(1),
    },
  }));
  await serveImage(page, sessionId, 1);
  await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
  await expectSceneWaiting(page, openingNarrative, openingChoice);
  await page.clock.runFor(2_500);
  await expect(loaded(page, sessionId, 1)).toHaveJSProperty('naturalWidth', 1);

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expect(page.getByText(nextNarrative, { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: nextChoice, exact: true })).toBeEnabled();
  await expect(page.getByRole('log').getByRole('img', { name: '장면 이미지' })).toHaveCount(1);
  await expect(loadingCard(page)).toHaveCount(0);
  await expect(fallbackCard(page)).toHaveCount(0);
  await page.clock.runFor(4_500);
  expect(reads).toBe(1);
});
