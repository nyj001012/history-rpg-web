import { expect, test, type Page } from '@playwright/test';

const chapterPath = '/#play/french-revolution';
const chapterId = 'ch1_revolution';
const opening = {
  session_id: 'first-session',
  chapter_id: chapterId,
  turn: 1,
  narrative: '광장에 시민들이 모여듭니다.',
  current_trust: 50,
  scene_id: 1,
  asset_key: 'ch1_revolution_scene_01',
  choices: ['군중 대표에게 다가간다', '광장을 살펴본다'],
};
const nextTurn = {
  ...opening,
  turn: 2,
  narrative: '대표가 당신의 제안에 고개를 끄덕입니다.',
  current_trust: 58,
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
  await expect(page.getByText(opening.narrative, { exact: true })).toBeVisible();
  expect(starts).toEqual([{ method: 'POST', body: { chapter_id: chapterId } }]);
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
  await expect(page.getByRole('alert')).toContainText(detail);
  await expect(actionInput(page)).toBeDisabled();
  await expect(send(page)).toBeDisabled();
  expect(attempts).toBe(1);

  await retry(page).click();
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
