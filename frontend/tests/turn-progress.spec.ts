import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const stats = { trust: 50, wealth: 35, influence: 35 };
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

test.use({ reducedMotion: 'reduce' });

test('턴 HUD는 대기와 실패 동안 마지막 확정 턴을 유지하고 42턴 엔딩을 표시한다', async ({ page }) => {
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
    return route.fulfill({ json: {
      ...turn,
      turn: resultTurn,
      choices: resultTurn === 42 ? [] : start.choices,
      ending: resultTurn === 42 ? 'turn_limit_reached' : null,
    } });
  });
  await openMockedChapter(page);
  const progress = page.getByRole('progressbar', { name: '턴 진행도' });
  const choice = page.getByRole('button', { name: start.choices[0], exact: true });
  await expect(progress).toHaveAttribute('value', '1');
  await expect(progress).toHaveAttribute('max', '42');
  await expect(page.getByText('1 / 42턴', { exact: true })).toBeVisible();

  await choice.click();
  try {
    await expect.poll(() => requests).toBe(1);
    await expect(progress).toHaveAttribute('value', '1');
  } finally {
    release();
  }
  await expect(page.getByRole('alert')).toContainText('다시 시도해 주세요.');
  await expect(progress).toHaveAttribute('value', '1');

  for (let confirmedTurn = 2; confirmedTurn <= 42; confirmedTurn++) {
    await choice.click();
    await expect(progress).toHaveAttribute('value', String(confirmedTurn));
  }
  await expect(page.getByText('42 / 42턴', { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: '엔딩' })).toBeVisible();
  await expect(choice).toHaveCount(0);
});

test('모바일 HUD는 이전 회차 한도와 조기 엔딩의 실제 확정 턴을 표시한다', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/game/start', route => route.fulfill({ json: { ...start, max_turn: 20 } }));
  await page.route('**/api/game/turn', route => route.fulfill({ json: {
    ...turn, max_turn: 20, choices: [], ending: '협상을 마쳤다.',
  } }));
  await openMockedChapter(page);
  await expect(page.getByText('1 / 20턴', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: start.choices[0], exact: true }).click();
  await expect(page.getByText('2 / 20턴', { exact: true })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: '턴 진행도' })).toHaveAttribute('value', '2');
  await expect(page.getByRole('region', { name: '엔딩' })).toContainText('협상을 마쳤다.');
});

test('한도 필드가 없는 서버 응답에는 현재 턴만 표시한다', async ({ page }) => {
  await page.route('**/api/game/start', route => route.fulfill({ json: { ...start, max_turn: undefined } }));
  await openMockedChapter(page);
  await expect(page.getByText('1턴', { exact: true })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: '턴 진행도' })).toHaveCount(0);
});

test('실제 API에서 42턴에 도달하면 HUD와 엔딩 기록이 확정된다', async ({ page }) => {
  test.skip(process.env.RUN_GAME_API_E2E !== '1', '격리된 FastAPI와 MongoDB를 연결할 때 실행합니다.');
  test.setTimeout(120_000);
  const [started] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith('/api/game/start')),
    openChapter(page),
  ]);
  expect(started.ok()).toBe(true);
  const { session_id: sessionId } = await started.json();
  const progress = page.getByRole('progressbar', { name: '턴 진행도' });
  await expect(progress).toHaveAttribute('value', '1');
  await expect(progress).toHaveAttribute('max', '42');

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
    await expect(progress).toHaveAttribute('value', String(resultTurn));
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
