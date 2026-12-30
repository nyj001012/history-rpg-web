import { expect, test, type Locator, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const stats = { trust: 50, wealth: 35, influence: 35 };
const sourceTitles = [
  '베르사유 삼부회 소집과 표결 방식 분쟁',
  '바스티유 감옥 습격과 함락',
  '튈르리 궁전 습격과 왕정 정지',
];
const start = {
  session_id: 'revolution-run',
  chapter_id: 'ch1_revolution',
  turn: 1,
  max_turn: 42,
  scene_id: 1,
  asset_key: 'ch1_revolution_scene_01',
  narrative: '빵집 앞에 사람들이 모입니다.',
  choices: ['빵값을 묻는다'],
  current_trust: 50,
  source_progress: { sequence: 1, total: 12, title: sourceTitles[0] },
  persona: [],
  stats,
  report: { persona: [], stats, latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null },
};
const turn = {
  ...start,
  turn: 2,
  narrative: '이웃이 빵값을 알려 줍니다.',
  tendency: 'moderate',
  trust_delta: 0,
  ending: null,
};

async function openChapter(page: Page) {
  await page.goto('/#play/french-revolution');
  await confirmPersona(page);
}

async function openMockedChapter(page: Page) {
  await page.route('**/api/game/chapters/ch1_revolution/savepoint', route => route.fulfill({ json: { status: 'no_save' } }));
  await openChapter(page);
}

async function expectSource(
  timeline: Locator,
  { sequence, total, title }: { sequence: number; total: number; title: string },
) {
  const nodes = timeline.locator('[data-source-state]');
  await expect(timeline.getByText(title, { exact: true })).toBeVisible();
  await expect(nodes).toHaveCount(total);
  await expect(timeline.locator('[data-source-state="completed"]')).toHaveCount(sequence - 1);
  await expect(timeline.locator('[data-source-state="current"]')).toHaveCount(1);
  await expect(nodes.nth(sequence - 1)).toHaveAttribute('data-source-state', 'current');
  await expect(nodes.nth(sequence - 1)).toHaveAttribute('aria-current', 'step');
  await expect(timeline.locator('[data-source-state="upcoming"]')).toHaveCount(total - sequence);
}

test.use({ reducedMotion: 'reduce' });

test('사료 연표는 대기와 실패 중 확정 사료를 유지하고 재시도와 엔딩을 반영한다', async ({ page }) => {
  test.setTimeout(60_000);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route('**/api/game/start', route => route.fulfill({ json: start }));
  await page.route('**/api/game/turn', async route => {
    requests++;
    if (requests === 1) {
      await pending;
      return route.fulfill({ status: 503, json: { detail: '다시 시도해 주세요.' } });
    }
    const resultTurn = requests;
    const sequence = resultTurn === 42 ? 12 : 4;
    const title = resultTurn === 42 ? sourceTitles[2] : sourceTitles[1];
    return route.fulfill({ json: {
      ...turn,
      turn: resultTurn,
      source_progress: { sequence, total: 12, title },
      choices: resultTurn === 42 ? [] : start.choices,
      ending: resultTurn === 42 ? 'turn_limit_reached' : null,
    } });
  });
  await openMockedChapter(page);
  const timeline = page.getByRole('group', { name: '사료 진행', exact: true });
  const choice = page.getByRole('button', { name: start.choices[0], exact: true });
  await expectSource(timeline, start.source_progress);
  await expect(page.locator('progress')).toHaveCount(0);
  await expect(page.getByText(/^(?:\d+\s*\/\s*)?\d+턴$|^(?:발단|전개|위기|절정|결말)$/)).toHaveCount(0);

  await choice.click();
  try {
    await expect.poll(() => requests).toBe(1);
    await expectSource(timeline, start.source_progress);
  } finally {
    release();
  }
  await expect(page.getByRole('alert')).toContainText('다시 시도해 주세요.');
  await expectSource(timeline, start.source_progress);

  await page.getByRole('button', { name: '다시 시도', exact: true }).click();
  await expectSource(timeline, { sequence: 4, total: 12, title: sourceTitles[1] });
  for (let confirmedTurn = 3; confirmedTurn <= 42; confirmedTurn++) {
    await choice.click();
    await expect.poll(() => requests).toBe(confirmedTurn);
  }
  await expectSource(timeline, { sequence: 12, total: 12, title: sourceTitles[2] });
  await expect(page.getByRole('region', { name: '엔딩' })).toBeVisible();
  await expect(choice).toHaveCount(0);
});

test('모바일 연표는 서버의 사료 수와 조기 엔딩 시점의 사료를 표시한다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const firstSource = { ...start.source_progress, total: 6 };
  const finalSource = { sequence: 3, total: 6, title: sourceTitles[1] };
  await page.route('**/api/game/start', route => route.fulfill({ json: {
    ...start, max_turn: 20, source_progress: firstSource,
  } }));
  await page.route('**/api/game/turn', route => route.fulfill({ json: {
    ...turn, max_turn: 20, source_progress: finalSource, choices: [], ending: '협상을 마쳤다.',
  } }));
  await openMockedChapter(page);
  const timeline = page.getByRole('group', { name: '사료 진행', exact: true });
  await expectSource(timeline, firstSource);
  const save = timeline.getByRole('button', { name: '저장', exact: true });
  await expect(save).toBeVisible();
  await expect(save).toBeEnabled();
  expect(await timeline.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);

  await page.getByRole('button', { name: start.choices[0], exact: true }).click();
  await expectSource(timeline, finalSource);
  await expect(save).toBeDisabled();
  await expect(page.getByRole('region', { name: '엔딩' })).toContainText('협상을 마쳤다.');
});

for (const [scenario, sourceProgress] of [
  ['누락', undefined],
  ['빈 값', null],
  ['범위를 벗어난 값', { sequence: 13, total: 12, title: sourceTitles[0] }],
] as const) {
  test(`사료 진행 정보가 없는 경우 예정 노드와 저장을 표시한다 (${scenario})`, async ({ page }) => {
    await page.route('**/api/game/start', route => route.fulfill({ json: { ...start, source_progress: sourceProgress } }));
    await openMockedChapter(page);
    const timeline = page.getByRole('group', { name: '사료 진행', exact: true });
    await expect(timeline.locator('[data-source-state]')).toHaveCount(12);
    await expect(timeline.locator('[data-source-state="upcoming"]')).toHaveCount(12);
    await expect(timeline.getByText(sourceTitles[0], { exact: true })).toHaveCount(0);
    await expect(timeline.getByRole('button', { name: '저장', exact: true })).toBeEnabled();
  });
}

test('실제 API에서 사료 연표가 갱신되고 42턴 엔딩이 기록된다', async ({ page }) => {
  test.skip(process.env.RUN_GAME_API_E2E !== '1', '격리된 FastAPI와 MongoDB를 연결할 때 실행합니다.');
  test.setTimeout(120_000);
  const [started] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/game/start')),
    openChapter(page),
  ]);
  expect(started.ok()).toBe(true);
  const { session_id: sessionId, source_progress: sourceProgress } = await started.json();
  const timeline = page.getByRole('group', { name: '사료 진행', exact: true });
  expect(sourceProgress).toEqual(expect.objectContaining({ sequence: 1 }));
  await expectSource(timeline, sourceProgress);

  const action = page.getByRole('textbox', { name: '당신의 행동' });
  const submit = page.getByRole('button', { name: '실행', exact: true });
  for (let resultTurn = 2; resultTurn <= 42; resultTurn++) {
    await action.fill('광장에 모인 사람들의 말을 듣는다');
    const [response] = await Promise.all([
      page.waitForResponse(result => result.url().endsWith('/api/game/turn')),
      submit.click(),
    ]);
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.turn).toBe(resultTurn);
    expect(result.ending).toBe(resultTurn === 42 ? 'turn_limit_reached' : null);
    if (resultTurn === 42) {
      expect(result.save).toEqual({ status: 'archived', operation: 'ending' });
    }
    await expectSource(timeline, result.source_progress);
  }
  await expect(page.getByRole('region', { name: '엔딩' })).toBeVisible();
  const archive = await page.request.get('/api/game/endings');
  expect(archive.ok()).toBe(true);
  const { items } = await archive.json();
  expect(items).toEqual(expect.arrayContaining([expect.objectContaining({
    session_id: sessionId,
    ending_code: 'turn_limit_reached',
  })]));
});
