import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const chapterId = 'ch1_revolution';
const opening = {
  session_id: 'first-session',
  chapter_id: chapterId,
  turn: 1,
  narrative: '광장에 시민들이 모여듭니다.',
  current_trust: 50,
  persona: [],
  stats: { trust: 50, wealth: 35, influence: 35 },
  report: {
    persona: [], stats: { trust: 50, wealth: 35, influence: 35 },
    latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null,
  },
  scene_id: 1,
  asset_key: 'ch1_revolution_scene_01',
  choices: ['군중 대표에게 다가간다', '광장을 살펴본다'],
};
const nextTurn = {
  ...opening,
  turn: 2,
  narrative: '대표가 당신의 제안에 고개를 끄덕입니다.',
  current_trust: 58,
  stats: { trust: 58, wealth: 40, influence: 35 },
  report: {
    persona: [], stats: { trust: 58, wealth: 40, influence: 35 },
    latest_tendency: 'moderate', madness_score: 0, player_type: '온건형', npc_reaction: '대표가 고개를 끄덕입니다.',
  },
  scene_id: 2,
  asset_key: 'ch1_revolution_scene_02',
  choices: ['대표와 함께 협상한다'],
  tendency: 'moderate',
  trust_delta: 8,
  ending: null,
};

const actionInput = (page: Page) => page.getByRole('textbox', { name: '당신의 행동' });
const send = (page: Page) => page.getByRole('button', { name: '실행', exact: true });
const trust = (page: Page) => page.getByRole('meter', { name: '신뢰도' });
const retry = (page: Page) => page.getByRole('button', { name: '다시 시도', exact: true });

test.use({ reducedMotion: 'reduce' });

test('세션을 시작해 선택지와 자유 입력으로 진행하고 엔딩에서 다시 시작한다', async ({ page }) => {
  const restart = { ...opening, session_id: 'second-session', narrative: '광장의 새로운 하루가 시작됩니다.' };
  const ending = {
    ...nextTurn,
    turn: 3,
    narrative: '협상 끝에 대표가 약속을 받아들입니다.',
    choices: [],
    trust_delta: 0,
    ending: '협상_성공',
  };
  const starts: unknown[] = [];
  const turns: unknown[] = [];
  let releaseTurn = () => {};
  const pendingTurn = new Promise<void>((resolve) => { releaseTurn = resolve; });

  await page.route('**/api/game/start', async (route) => {
    starts.push({ method: route.request().method(), body: route.request().postDataJSON() });
    await route.fulfill({ json: starts.length === 1 ? opening : restart });
  });
  await page.route('**/api/game/turn', async (route) => {
    turns.push({ method: route.request().method(), body: route.request().postDataJSON() });
    if (turns.length === 1) {
      await pendingTurn;
      await route.fulfill({ json: nextTurn });
    } else {
      await route.fulfill({ json: ending });
    }
  });

  await page.goto(chapterPath);
  await confirmPersona(page);
  await expect(page.getByText(opening.narrative, { exact: true })).toBeVisible();
  expect(starts).toEqual([{ method: 'POST', body: { chapter_id: chapterId, persona_input: null } }]);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '50');

  const choice = page.getByRole('button', { name: opening.choices[0], exact: true });
  const otherChoice = page.getByRole('button', { name: opening.choices[1], exact: true });
  const log = page.getByRole('log');
  try {
    await expect(otherChoice).toBeVisible();
    await choice.click();
    await expect(log.getByText(opening.choices[0], { exact: true })).toHaveCount(1);
    await expect(otherChoice).toBeDisabled();
    await expect(actionInput(page)).not.toBeEditable();
    await expect(send(page)).toBeDisabled();
    await actionInput(page).press('Enter');
  } finally {
    releaseTurn();
  }

  await expect(log.getByText(nextTurn.narrative, { exact: true })).toBeVisible();
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '58');
  await expect(log.getByText('신뢰도가 8 상승했습니다.', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: nextTurn.choices[0], exact: true })).toBeEnabled();
  await expect(choice).toHaveCount(0);

  const action = '시민을 대신해 협상안을 읽는다';
  await actionInput(page).fill(`  ${action}  `);
  await send(page).click();
  await expect(log.getByText(ending.narrative, { exact: true })).toBeVisible();
  const endingCard = page.getByRole('region', { name: '엔딩', exact: true });
  await expect(endingCard.getByText(ending.ending, { exact: true })).toBeVisible();
  await expect(endingCard.getByText('최종 신뢰도 58, 3턴', { exact: true })).toBeVisible();
  await expect(actionInput(page)).toBeDisabled();
  await expect(send(page)).toBeDisabled();
  await expect(page.getByRole('button', { name: nextTurn.choices[0], exact: true })).toHaveCount(0);
  expect(turns).toEqual([
    { method: 'POST', body: { session_id: opening.session_id, player_input: opening.choices[0] } },
    { method: 'POST', body: { session_id: opening.session_id, player_input: action } },
  ]);

  await endingCard.getByRole('button', { name: '처음부터 다시 시작' }).click();
  await confirmPersona(page);
  await expect(log.getByText(restart.narrative, { exact: true })).toBeVisible();
  expect(starts).toHaveLength(2);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '50');
  await expect(actionInput(page)).toBeEditable();
  await expect(log.getByText(opening.narrative, { exact: true })).toHaveCount(0);
  await expect(endingCard).toHaveCount(0);
});

test('시작 API의 503 오류를 표시하고 다시 시도한다', async ({ page }) => {
  let attempts = 0;
  const detail = '게임 서버가 혼잡합니다.';
  await page.route('**/api/game/start', async (route) => {
    attempts += 1;
    if (attempts === 1) {
      await route.fulfill({ status: 503, json: { detail } });
    } else {
      await route.fulfill({ json: opening });
    }
  });

  await page.goto(chapterPath);
  await confirmPersona(page);
  await expect(page.getByRole('alert')).toContainText(detail);
  await expect(actionInput(page)).toHaveCount(0);
  expect(attempts).toBe(1);

  await confirmPersona(page);
  await expect(page.getByText(opening.narrative, { exact: true })).toBeVisible();
  await expect(actionInput(page)).toBeEditable();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBe(2);
});

test('턴의 연결 실패 후 같은 행동을 로그에 한 번만 남기고 재시도한다', async ({ page }) => {
  const action = '군중과 함께 기다린다';
  const attempts: unknown[] = [];
  await page.route('**/api/game/start', (route) => route.fulfill({ json: opening }));
  await page.route('**/api/game/turn', async (route) => {
    attempts.push(route.request().postDataJSON());
    if (attempts.length === 1) {
      await route.abort('internetdisconnected');
    } else {
      await route.fulfill({ json: nextTurn });
    }
  });

  await page.goto(chapterPath);
  await confirmPersona(page);
  await actionInput(page).fill(action);
  await send(page).click();
  await expect(page.getByRole('alert')).toContainText('연결할 수 없습니다');
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '50');
  await expect(page.getByRole('button', { name: opening.choices[0], exact: true })).toBeEnabled();
  const loggedAction = page.getByRole('log').getByText(action, { exact: true });
  await expect(loggedAction).toHaveCount(1);
  expect(attempts).toHaveLength(1);

  await retry(page).click();
  await expect(page.getByText(nextTurn.narrative, { exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(loggedAction).toHaveCount(1);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '58');
  const request = { session_id: opening.session_id, player_input: action };
  expect(attempts).toEqual([request, request]);
});

test('F01 F02 설정을 확인하고 실패하면 초안을 유지한 채 다시 확인한다', async ({ page }) => {
  const requests: unknown[] = [];
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/game/start', async (route) => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) {
      await pending;
      await route.fulfill({ status: 503, json: { detail: '혼잡합니다.' } });
    } else {
      await route.fulfill({ json: opening });
    }
  });
  await page.goto(chapterPath);
  await expect(page.getByRole('heading', { name: '당신은 어떤 사람입니까?' })).toBeVisible();
  await expect(page.getByRole('log')).toHaveCount(0);
  const input = page.getByRole('textbox');
  await page.getByText('몰락한 귀족', { exact: true }).click();
  await expect(input).toHaveValue('몰락한 귀족');
  await input.fill('가'.repeat(301));
  await input.press('Enter');
  if ((await input.inputValue()).length > 300) {
    await expect(page.getByRole('dialog')).toHaveCount(0);
  } else {
    await page.getByText('다시 생각해 보겠습니다.').click();
  }
  const text = ' ' + '가'.repeat(298) + ' ';
  await input.fill(text);
  await input.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('이대로 시작하시겠습니까?');
  await expect(dialog).toContainText(text.trim());
  await dialog.getByText('다시 생각해 보겠습니다.').click();
  await expect(input).toHaveValue(text);
  expect(requests).toHaveLength(0);
  await input.press('Enter');
  await dialog.getByText('맞습니다.', { exact: true }).dblclick();
  await expect.poll(() => requests.length).toBe(1);
  release();
  await expect(page.getByRole('alert')).toContainText('혼잡합니다.');
  await expect(input).toHaveValue(text);
  await confirmPersona(page);
  await expect(actionInput(page)).toBeEditable();
  expect(requests).toEqual(Array(2).fill({ chapter_id: chapterId, persona_input: text }));
});

test('F01 F03 무작위 인물의 속성은 텍스트로 표시하고 성공한 턴만 HUD에 반영한다', async ({ page }) => {
  const persona = [{ key: '$직업', value: '<b>인쇄공</b>' }, { key: '숨긴.빚', value: '12리브르' }];
  await page.route('**/api/game/start', (route) => {
    expect(route.request().postDataJSON()).toEqual({ chapter_id: chapterId, persona_input: null });
    return route.fulfill({ json: { ...opening, persona } });
  });
  let failed = false;
  await page.route('**/api/game/turn', (route) => {
    if (failed) return route.fulfill({ json: { ...nextTurn, persona } });
    failed = true;
    return route.abort();
  });
  await page.goto(chapterPath);
  const input = page.getByRole('textbox');
  await input.fill('   ');
  await input.press('Enter');
  await expect(page.getByRole('dialog')).toContainText('역사의 한 장면에서, 운명이 정해 준 인물로 살아갑니다.');
  await page.getByText('맞습니다.', { exact: true }).click();
  const hud = page.getByRole('region', { name: '주인공 정보' });
  await expect(hud).toContainText(/\$직업.*<b>인쇄공<\/b>.*숨긴\.빚.*12리브르/s);
  await page.getByRole('button', { name: opening.choices[0] }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(hud).toContainText(/재력\s*35/);
  await retry(page).click();
  await expect(hud).toContainText(/재력\s*40/);
  await expect(hud).toContainText(/영향력\s*35/);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '58');
});
