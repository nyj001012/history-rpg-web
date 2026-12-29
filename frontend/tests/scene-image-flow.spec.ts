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

test('FE-92-01 추가 챕터나 화풍 조회 없이 대기 중인 첫 장면 이미지를 표시한다', async ({ page }) => {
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

  await expect(generationStatus(page)).toBeVisible();
  await page.clock.runFor(2_500);
  const sceneImage = loaded(page, sessionId, 1);
  await expect(sceneImage).toBeVisible();
  await expect(sceneImage).toHaveJSProperty('naturalWidth', 1);
  await expect(generationStatus(page)).toHaveCount(0);
  expect(unexpectedRequests).toEqual([]);
});

for (const lateResult of ['ready', 'error']) {
  test(`FE-01 대기 중 행동하고 이전 장면의 늦은 ${lateResult} 응답을 무시한다`, async ({ page }) => {
    await page.clock.install({ time: new Date('2026-12-15T12:00:00Z') });
    await page.clock.pauseAt(new Date('2026-12-15T12:01:00Z'));
    let releasePrevious = () => {};
    const previousResponse = new Promise<void>((resolve) => { releasePrevious = resolve; });
    let previousReads = 0;
    let currentReads = 0;
    await page.route(`**${statusPath(sessionId, 1)}`, async (route) => {
      previousReads += 1;
      await previousResponse;
      // 장면이 전환되며 브라우저가 요청을 취소할 수도 있다.
      await (lateResult === 'error'
        ? route.fulfill({ status: 503 })
        : route.fulfill({ json: { session_id: sessionId, scene_image: ready(sessionId, 1) } })
      ).catch(() => {});
    });
    await page.route(`**${statusPath(sessionId, 2)}`, (route) => {
      currentReads += 1;
      const wrongSession = currentReads === 1;
      return route.fulfill({
        json: { session_id: wrongSession ? 'another-session' : sessionId, scene_image: ready(sessionId, 2) },
      });
    });
    await page.route('**/api/game/turn', (route) => route.fulfill({
      json: {
        ...initial, turn: 2, scene_id: 2, narrative: nextNarrative, choices: [nextChoice],
        asset_key: 'ch1_revolution_scene_02', tendency: 'moderate', trust_delta: 0, ending: null,
        scene_entry_turn: 2, scene_image: pending(2),
      },
    }));
    await serveImage(page, sessionId, 1);
    await serveImage(page, sessionId, 2);

    try {
      await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
      await expect(page.getByText(openingNarrative, { exact: true })).toBeVisible();
      await expect(generationStatus(page)).toBeVisible();
      await expect(page.getByRole('textbox', { name: '당신의 행동' })).toBeEditable();

      await page.clock.runFor(2_500);
      await expect.poll(() => previousReads).toBe(1);
      await page.clock.runFor(2_500);
      expect(previousReads).toBe(1);

      await page.getByRole('button', { name: openingChoice, exact: true }).click();
      await expect(page.getByText(nextNarrative, { exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: nextChoice, exact: true })).toBeEnabled();
      await page.clock.runFor(2_500);
      await expect.poll(() => currentReads).toBe(1);
      await expect(generationStatus(page)).toBeVisible();
      await expect(loaded(page, sessionId, 2)).toHaveCount(0);

      await page.clock.runFor(2_500);
      await expect(loaded(page, sessionId, 2)).toHaveJSProperty('naturalWidth', 1);
      releasePrevious();
      await page.clock.runFor(4_500);
      await expect(loaded(page, sessionId, 2)).toBeVisible();
      await expect(loaded(page, sessionId, 1)).toHaveCount(0);
      expect(previousReads).toBe(1);
      expect(currentReads).toBe(2);
    } finally {
      releasePrevious();
    }
  });
}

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
    await expect(fallbackCard(page)).toBeVisible();
    await expect(page.getByRole('button', { name: openingChoice, exact: true })).toBeEnabled();
    await page.clock.runFor(4_500);
    expect(requests).toBe(0);
    expect(staticRequests).toBe(0);
  });
}

test('FE-01 대기에서 생성 실패로 확정되면 상태 조회를 중단한다', async ({ page }) => {
  await page.clock.install();
  let reads = 0;
  await page.route(`**${statusPath(sessionId, 1)}`, (route) => {
    reads += 1;
    return route.fulfill({
      json: { session_id: sessionId, scene_image: { status: 'fallback', entry_turn: 1, reason: 'generation_failed' } },
    });
  });
  await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
  await expect(generationStatus(page)).toBeVisible();
  await page.clock.runFor(2_500);
  await expect(fallbackCard(page)).toBeVisible();
  await page.clock.runFor(4_500);
  expect(reads).toBe(1);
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

test('FE-110 같은 이미지 키의 진행 응답 뒤에도 조회가 끝난 이미지를 표시한다', async ({ page }) => {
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
      scene_entry_turn: 1, scene_image: null,
    },
  }));
  await serveImage(page, sessionId, 1);
  await startGame(page, { scene_entry_turn: 1, scene_image: pending(1) });
  await expect(generationStatus(page)).toBeVisible();
  await page.clock.runFor(2_500);
  await expect(loaded(page, sessionId, 1)).toHaveJSProperty('naturalWidth', 1);

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expect(page.getByText(nextNarrative, { exact: true })).toBeVisible();
  await expect(loaded(page, sessionId, 1)).toBeVisible();
  await expect(fallbackCard(page)).toHaveCount(0);
  await page.clock.runFor(4_500);
  expect(reads).toBe(1);
});
