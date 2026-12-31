import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const chapterId = 'ch1_revolution';
const sceneImagePng = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC', 'base64');
const opening = {
  session_id: 'first-session',
  chapter_id: chapterId,
  turn: 1,
  narrative: '광장에 시민들이 모여듭니다.',
  current_trust: 50,
  source_progress: { sequence: 1, total: 12, title: '베르사유 삼부회 소집과 표결 방식 분쟁' },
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
  source_progress: { sequence: 4, total: 12, title: '바스티유 감옥 습격과 함락' },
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
const timeline = (page: Page) => page.getByRole('group', { name: '사료 진행', exact: true });

test.use({
  reducedMotion: 'reduce',
  launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] },
});

test.beforeEach(async ({ page }) => {
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => route.fulfill({ json: { status: 'no_save' } }));
});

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
  await expect(page.getByRole('log').getByText('1789년 5월 4일', { exact: true })).toBeVisible();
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
    await expect(timeline(page).getByText(opening.source_progress.title, { exact: true })).toBeVisible();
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
  await expect(timeline(page).getByText(nextTurn.source_progress.title, { exact: true })).toBeVisible();
  await expect(endingCard.getByText(ending.ending, { exact: true })).toBeVisible();
  await expect(endingCard.getByRole('heading', { name: '에필로그' })).toHaveCount(0);
  await expect(endingCard.getByRole('heading', { name: '실제 역사와의 비교' })).toHaveCount(0);
  await expect(endingCard.getByText('최종 신뢰도 58', { exact: true })).toBeVisible();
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
  await expect(page.locator('#chat-dashboard')).toContainText('광기 점수 미정');
  await expect(page.locator('#chat-dashboard blockquote')).toBeEmpty();
  expect(starts).toHaveLength(2);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '50');
  await expect(actionInput(page)).toBeEditable();
  await expect(log.getByText(opening.narrative, { exact: true })).toHaveCount(0);
  await expect(endingCard).toHaveCount(0);
});

test('엔딩 카드에 제목과 에필로그, 실제 역사와의 비교를 표시한다', async ({ page }) => {
  const endingDetail = {
    ending_title: '광장에 남은 약속',
    epilogue: '시민 대표들은 광장에 다시 모여 새 협약을 읽었다.',
    real_history_diff: '실제 혁명에서는 국민의회가 봉건적 특권의 폐지를 선언했다.',
  };
  await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
  await page.route('**/api/game/turn', route => route.fulfill({
    json: { ...nextTurn, choices: [], ending: '협상_성공', ending_detail: endingDetail },
  }));

  await page.goto(chapterPath);
  await confirmPersona(page);
  await page.getByRole('button', { name: opening.choices[0], exact: true }).click();

  const endingCard = page.getByRole('region', { name: '엔딩', exact: true });
  await expect(endingCard.getByRole('heading', { name: endingDetail.ending_title })).toBeVisible();
  await expect(endingCard.getByRole('heading', { name: '에필로그' })).toBeVisible();
  await expect(endingCard.getByText(endingDetail.epilogue)).toBeVisible();
  await expect(endingCard.getByRole('heading', { name: '실제 역사와의 비교' })).toBeVisible();
  await expect(endingCard.getByText(endingDetail.real_history_diff)).toBeVisible();
  await expect(endingCard.getByText('협상_성공')).toHaveCount(0);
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
  await expect(page.locator('#chat-dashboard')).toHaveCount(0);
  expect(attempts).toBe(1);

  await confirmPersona(page);
  await expect(page.getByText(opening.narrative, { exact: true })).toBeVisible();
  await expect(actionInput(page)).toBeEditable();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(attempts).toBe(2);
});

test('턴의 연결 실패 후 같은 행동을 로그에 한 번만 남기고 재시도한다', async ({ page }) => {
  const action = '군중과 함께 기다린다';
  let finishRetry = () => {};
  const retryPending = new Promise<void>(resolve => { finishRetry = resolve; });
  const attempts: unknown[] = [];
  await page.route('**/api/game/start', (route) => route.fulfill({ json: opening }));
  await page.route('**/api/game/turn', async (route) => {
    attempts.push(route.request().postDataJSON());
    if (attempts.length === 1) {
      await route.abort('internetdisconnected');
    } else {
      await retryPending;
      await route.fulfill({ json: { ...nextTurn, turn: 3 } });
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
  try {
    await expect.poll(() => attempts.length).toBe(2);
    await expect(timeline(page).getByText(opening.source_progress.title, { exact: true })).toBeVisible();
    await expect(trust(page)).toHaveAttribute('aria-valuenow', '50');
  } finally {
    finishRetry();
  }
  await expect(page.getByText(nextTurn.narrative, { exact: true })).toBeVisible();
  await expect(timeline(page).getByText(nextTurn.source_progress.title, { exact: true })).toBeVisible();
  await expect(actionInput(page)).toBeEditable();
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
    return route.fulfill({ json: { ...opening, persona, report: { ...opening.report, persona } } });
  });
  let failed = false;
  await page.route('**/api/game/turn', (route) => {
    if (failed) return route.fulfill({ json: { ...nextTurn, persona, report: { ...nextTurn.report, persona } } });
    failed = true;
    return route.abort();
  });
  await page.goto(chapterPath);
  const input = page.getByRole('textbox');
  await input.fill('   ');
  await input.press('Enter');
  await expect(page.getByRole('dialog')).toContainText('역사의 한 장면에서, 운명이 정해 준 인물로 살아갑니다.');
  await page.getByText('맞습니다.', { exact: true }).click();
  const hud = page.locator('#chat-dashboard');
  await expect(hud).toContainText(/\$직업.*<b>인쇄공<\/b>.*숨긴\.빚.*12리브르/s);
  await page.getByRole('button', { name: opening.choices[0] }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(hud).toContainText(/재력\s*35/);
  await retry(page).click();
  await expect(hud).toContainText(/재력\s*40/);
  await expect(hud).toContainText(/영향력\s*35/);
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '58');
});

test.describe('상태 보고서', () => {
  test.use({ hasTouch: true });
  for (const mobile of [false, true]) {
    test(`FE-01~09,12~14 실세션 상태 보고서 (${mobile ? '모바일' : '데스크톱'})`, async ({ page }) => {
      const resize = (small: boolean) => page.setViewportSize({ width: small ? 390 : 1280, height: 800 });
      await resize(mobile);
      const persona = [{ key: '가'.repeat(70), value: '길다'.repeat(150) + '끝' }];
      const stats = { trust: 50, wealth: 0, influence: 100 };
      const initial = { ...opening.report, stats, persona };
      const sequence = [
        [null, null, null, null],
        ['moderate', 0, '온건형', '<b>환호</b>'],
        ['radical', 33, '온건형', null],
        [null, 33, '온건형', null],
        ['madness', 50, '급진형', '침묵'],
        ['madness', 100, '광기형', '경악'],
      ] as const;
      let starts = 0, turns = 0;
      await page.route('**/api/game/start', route => {
        starts++;
        return route.fulfill({ json: { ...opening, persona, stats, report: initial } });
      });
      await page.route('**/api/game/turn', route => {
        const [latest_tendency, madness_score, player_type, npc_reaction] = sequence[turns++];
        const stats = { trust: 100, wealth: 50, influence: 0 };
        const report = { persona: [], stats, latest_tendency, madness_score, player_type, npc_reaction };
        return route.fulfill({ json: { ...nextTurn, stats, current_trust: 100, report,
          tendency: latest_tendency ?? 'moderate', turn: turns + 1 } });
      });
      await page.goto(chapterPath);
      await confirmPersona(page);
      const panel = page.locator('#chat-dashboard');
      const toggle = page.getByRole('button', { name: /보고서/ });
      await expect(panel).toHaveCount(1);
      if (mobile) {
        await expect(toggle).toHaveAttribute('aria-controls', 'chat-dashboard');
        await expect(toggle).toHaveAttribute('aria-expanded', 'false');
        await expect(panel).toBeHidden();
        await expect(page.getByRole('complementary', { name: /광기판독기/ })).toHaveCount(0);
        await toggle.tap();
        await expect(toggle).toHaveAttribute('aria-expanded', 'true');
        await expect.poll(() => panel.getByRole('heading').first().evaluate((heading) => {
          const { x, y, width, height } = heading.getBoundingClientRect();
          return heading.contains(document.elementFromPoint(x + width / 2, y + height / 2));
        })).toBe(true);
      }
      await expect(panel).toBeVisible();
      await expect(panel.locator('.chat-portrait')).toBeVisible();
      await expect(panel).not.toContainText(/1789-07|바게트|기념품/);
      await expect(panel.locator('dd')).toHaveText(persona[0].value);
      await panel.locator('dd').scrollIntoViewIfNeeded();
      expect(await panel.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
      const checkStats = async (values: number[]) => {
        for (const [i, name] of ['신뢰도', '재력', '영향력'].entries()) {
          await expect(panel.getByRole('meter', { name, exact: true })).toHaveJSProperty('value', values[i]);
          await expect(panel).toContainText(new RegExp(name + '\\s*' + values[i]));
        }
      };
      await checkStats([50, 0, 100]);
      await expect(panel).toContainText('광기 점수 미정');
      await expect(panel.locator('blockquote')).toBeEmpty();
      const names = { moderate: '온건', radical: '급진', madness: '광기' };
      for (const [latest, score, kind, reaction] of sequence) {
        if (mobile) await toggle.press('Enter');
        await actionInput(page).fill('상황을 살핀다');
        await send(page).click();
        await expect(actionInput(page)).toBeEditable();
        if (mobile) await toggle.click();
        await expect(panel).not.toContainText(/상태 보고서\s+\d+턴/);
        await expect(panel).toContainText('이번 판정 ' + (latest ? names[latest] : '미정'));
        await expect(panel).toContainText('광기 점수 ' + (score === null ? '미정' : score + '점'));
        await expect(panel).toContainText('유형 ' + (kind ?? '미정'));
        await expect(panel.locator('blockquote')).toHaveText(reaction ?? '');
        await expect(panel.locator('blockquote b, dd')).toHaveCount(0);
        const marker = panel.locator('.chat-detector-track > span');
        if (score === null) await expect(marker).toHaveCount(0);
        else expect(await marker.evaluate(el => el.style.left)).toBe(score + '%');
        await checkStats([100, 50, 0]);
      }
      await resize(!mobile);
      await resize(mobile);
      await expect(panel.locator('blockquote')).toHaveText(sequence[sequence.length - 1][3] ?? '');
      expect([starts, turns]).toEqual([1, sequence.length]);
    });
  }
});

test('FE-11 다른 회차와 중복 턴 응답은 반영하지 않는다', async ({ page }) => {
  await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
  const replies = [{ ...nextTurn, session_id: 'old' }, { ...nextTurn, turn: 1 }, nextTurn];
  await page.route('**/api/game/turn', route => route.fulfill({ json: replies.shift() }));
  await page.goto(chapterPath);
  await confirmPersona(page);
  await actionInput(page).fill('대화');
  await send(page).click();
  for (let i = 0; i < 2; i++) {
    await expect(retry(page)).toBeVisible();
    await expect(timeline(page).getByText(opening.source_progress.title, { exact: true })).toBeVisible();
    await retry(page).click();
  }
  await expect(timeline(page).getByText(nextTurn.source_progress.title, { exact: true })).toBeVisible();
});

test('FE-14 모의 챕터는 기존 보고서를 유지한다', async ({ page }) => {
  await page.goto('/#play/last-night-of-joseon');
  await expect(page.locator('#chat-dashboard')).toContainText('상태 보고서 1897-10');
});

for (const width of [390, 1280]) {
  test(`페르소나 입력 화면의 등장 순서와 모션 줄이기 (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.goto(chapterPath);
    const fields = page.locator('.persona-sheet > :is(h1, .persona-presets, input)');
    await expect(fields).toHaveCount(3);
    const animations = await fields.evaluateAll(items => items.map(item => {
      const style = getComputedStyle(item);
      return [style.animationName, style.animationDuration, style.animationDelay];
    }));
    expect(animations).toEqual([
      ['persona-rise', '0.76s', '0s'], ['persona-rise', '0.76s', '0.22s'], ['persona-rise', '0.76s', '0.44s'],
    ]);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    for (const field of await fields.all()) {
      await expect(field).toHaveCSS('animation-name', 'none');
      await expect(field).toBeInViewport();
    }
  });
}

test('저장 조회를 기다린 뒤 저장이 없으면 인물 설정을 연다', async ({ page }) => {
  let releaseLoad = () => {};
  const pending = new Promise<void>(resolve => { releaseLoad = resolve; });
  let starts = 0;
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, async route => {
    expect(route.request().method()).toBe('GET');
    await pending;
    await route.fulfill({ json: { status: 'no_save' } });
  });
  await page.route('**/api/game/start', route => {
    starts++;
    return route.fulfill({ json: opening });
  });

  try {
    await page.goto(chapterPath);
    await expect(page.getByRole('status')).toContainText('저장된 게임을 불러오는 중');
    await expect(page.locator('.persona-sheet')).toHaveCount(0);
    expect(starts).toBe(0);
  } finally {
    releaseLoad();
  }
  await expect(page.locator('.persona-sheet')).toBeVisible();
  expect(starts).toBe(0);
  await confirmPersona(page);
  await expect(page.getByText(opening.narrative, { exact: true })).toBeVisible();
  expect(starts).toBe(1);
});

test('저장 조회 오류를 알리고 재시도한 뒤 저장이 없으면 인물 설정을 연다', async ({ page }) => {
  let reads = 0;
  let starts = 0;
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => {
    reads++;
    return reads === 1
      ? route.fulfill({ status: 503, json: { detail: 'resume_unavailable' } })
      : route.fulfill({ json: { status: 'no_save' } });
  });
  await page.route('**/api/game/start', route => {
    starts++;
    return route.fulfill({ json: opening });
  });

  await page.goto(chapterPath);
  await expect(page.getByRole('alert')).toContainText('저장된 게임을 불러오지 못했습니다');
  await expect(page.getByRole('alert')).toContainText('잠시 후 다시 시도해 주세요.');
  await expect(page.locator('.persona-sheet')).toHaveCount(0);
  expect(starts).toBe(0);
  await retry(page).click();
  await expect(page.locator('.persona-sheet')).toBeVisible();
  expect(reads).toBe(2);
  expect(starts).toBe(0);
});

test('저장된 이력과 장면을 복원하고 진행한 뒤 새 게임을 명시적으로 시작한다', async ({ page }) => {
  const imagePath = '/api/game/sessions/first-session/scene-images/2/content';
  const savedNarrative = '같은 장소에서 협상이 이어집니다.';
  const saved = {
    status: 'loaded', saved_turn: 3,
    session: {
      ...opening,
      turn: 3,
      narrative: savedNarrative,
      current_trust: nextTurn.current_trust,
      source_progress: nextTurn.source_progress,
      stats: nextTurn.stats,
      report: nextTurn.report,
      scene_id: nextTurn.scene_id,
      asset_key: nextTurn.asset_key,
      choices: nextTurn.choices,
      max_turn: 42,
      scene_entry_turn: 2,
      scene_image: { status: 'ready', entry_turn: 2, image_url: imagePath },
    },
    history: [
      { turn: 1, narrative: opening.narrative, choices: opening.choices, player_input: null, trust_delta: null },
      { turn: 2, narrative: nextTurn.narrative, choices: nextTurn.choices, player_input: opening.choices[0], trust_delta: 8 },
      { turn: 3, narrative: savedNarrative, choices: nextTurn.choices, player_input: '협상에 참여한다', trust_delta: 0 },
    ],
  };
  let reads = 0;
  let starts = 0;
  const turns: unknown[] = [];
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => {
    reads++;
    return route.fulfill({ json: saved });
  });
  await page.route(`**${imagePath}`, route => route.fulfill({
    contentType: 'image/png',
    body: sceneImagePng,
  }));
  await page.route('**/api/game/start', route => {
    starts++;
    return route.fulfill({ json: { ...opening, session_id: 'new-session', narrative: '새 회차가 시작됩니다.' } });
  });
  await page.route('**/api/game/turn', route => {
    turns.push(route.request().postDataJSON());
    return route.fulfill({ json: { ...nextTurn, turn: 4, narrative: '협상이 마무리됩니다.', choices: [], trust_delta: 0, ending: '협상_성공' } });
  });

  await page.goto(chapterPath);
  const log = page.getByRole('log');
  await expect(log.getByText(opening.narrative, { exact: true })).toBeVisible();
  await expect(log.getByText(opening.choices[0], { exact: true })).toBeVisible();
  await expect(log.getByText(nextTurn.narrative, { exact: true })).toBeVisible();
  await expect(log.getByText('신뢰도가 8 상승했습니다.', { exact: true })).toBeVisible();
  await expect(log.getByText(savedNarrative, { exact: true })).toBeVisible();
  const savedTimeline = timeline(page);
  await expect(savedTimeline.getByText(saved.session.source_progress.title, { exact: true })).toBeVisible();
  const nodes = savedTimeline.locator('[data-source-state]');
  await expect(nodes).toHaveCount(saved.session.source_progress.total);
  await expect(nodes.nth(saved.session.source_progress.sequence - 1)).toHaveAttribute('aria-current', 'step');
  const sceneImage = log.getByRole('img', { name: '장면 이미지' });
  await expect(sceneImage).toHaveCount(1);
  await expect(sceneImage).toHaveAttribute('src', imagePath);
  await expect(sceneImage).toHaveJSProperty('naturalWidth', 1);
  await expect(log.locator(`:scope > :has(img[src="${imagePath}"]) + *`)).toHaveText(nextTurn.narrative);
  await expect(savedTimeline.getByRole('button', { name: '저장됨' })).toBeDisabled();
  await expect(trust(page)).toHaveAttribute('aria-valuenow', '58');
  expect(starts).toBe(0);
  await page.getByRole('button', { name: nextTurn.choices[0], exact: true }).click();
  await expect(page.getByRole('region', { name: '엔딩' })).toBeVisible();
  expect(turns).toEqual([{ session_id: 'first-session', player_input: nextTurn.choices[0] }]);
  await page.getByRole('button', { name: '처음부터 다시 시작' }).click();
  await expect(page.locator('.persona-sheet')).toBeVisible();
  expect(reads).toBe(1);
  expect(starts).toBe(0);
  await confirmPersona(page);
  await expect(page.getByText('새 회차가 시작됩니다.', { exact: true })).toBeVisible();
  expect(starts).toBe(1);
  expect(reads).toBe(1);
});

test.describe('챕터 대화 너비', () => {
  for (const viewport of [
    { width: 1280, height: 900 },
    { width: 390, height: 844 },
  ]) {
    test(`행동 응답과 장면 이미지가 추가되어도 너비를 유지한다 (${viewport.width}px)`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const scenePath = '/api/game/sessions/first-session/scene-images/2';
      const imagePath = `${scenePath}/content`;
      const narrative = '대표가 시민들의 요구를 듣고 협상을 시작합니다. '.repeat(80).trim();
      let releaseTurn!: () => void;
      let releaseImage!: () => void;
      const turnPending = new Promise<void>(resolve => { releaseTurn = resolve; });
      const imagePending = new Promise<void>(resolve => { releaseImage = resolve; });

      await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
      await page.route('**/api/game/turn', async route => {
        await turnPending;
        await route.fulfill({
          json: {
            ...nextTurn,
            narrative,
            scene_entry_turn: 2,
            scene_image: { status: 'pending', entry_turn: 2 },
          },
        });
      });
      await page.route(`**${scenePath}`, async route => {
        await imagePending;
        await route.fulfill({
          json: {
            session_id: opening.session_id,
            scene_image: { status: 'ready', entry_turn: 2, image_url: imagePath },
          },
        });
      });
      await page.route(`**${imagePath}`, route => route.fulfill({
        contentType: 'image/png',
        body: sceneImagePng,
      }));

      await page.goto(chapterPath);
      await confirmPersona(page);
      const log = page.getByRole('log', { name: '챕터 대화' });
      const measure = () => log.evaluate(element => ({
        width: element.getBoundingClientRect().width,
        clientWidth: element.clientWidth,
        overflowing: element.scrollHeight > element.clientHeight,
      }));

      await expect(log.getByText(opening.narrative, { exact: true })).toBeVisible();
      const before = await measure();

      await actionInput(page).fill('대표와 협상을 시작한다');
      await send(page).click();
      const submitting = log.getByRole('status', { name: '턴 응답을 기다리는 중입니다.' });
      await expect(submitting.locator('.chat-loading-dot')).toHaveCount(3);
      const duringTurn = await measure();

      releaseTurn();
      const waitingImage = log.getByRole('status', { name: '장면과 이야기를 준비하고 있습니다.' });
      await expect(waitingImage.locator('.chat-loading-dot')).toHaveCount(3);
      const duringImage = await measure();

      releaseImage();
      await expect(log.getByText(narrative, { exact: true })).toBeVisible();
      await expect(log.getByRole('img', { name: '장면 이미지' })).toHaveJSProperty('naturalWidth', 1);
      const after = await measure();

      expect(after.overflowing).toBe(true);
      const beforeOverflow = { width: after.width, clientWidth: after.clientWidth, overflowing: false };
      expect({ before, duringTurn, duringImage }).toEqual({
        before: beforeOverflow,
        duringTurn: beforeOverflow,
        duringImage: beforeOverflow,
      });
    });
  }
});
