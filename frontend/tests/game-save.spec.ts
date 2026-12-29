import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const stats = { trust: 50, wealth: 35, influence: 35 };
const opening = {
  session_id: 'save-first', chapter_id: 'ch1_revolution', turn: 1, scene_id: 1,
  asset_key: 'ch1_revolution_scene_01', narrative: '시민들이 광장에 모입니다.',
  choices: ['대표에게 다가간다'], current_trust: 50, persona: [], stats,
  report: { persona: [], stats, latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null },
};
const nextTurn = {
  ...opening, turn: 2, scene_id: 2, asset_key: 'ch1_revolution_scene_02',
  narrative: '대표가 협상을 제안합니다.', choices: ['협상안을 검토한다'],
  report: { ...opening.report, latest_tendency: 'moderate', madness_score: 0, player_type: '온건형', npc_reaction: '대표가 안도합니다.' },
  tendency: 'moderate', trust_delta: 0, ending: null,
  save: { status: 'not_attempted' },
};
const ending = { ...nextTurn, narrative: '협상이 성사되었습니다.', choices: [], ending: '협상_성공' };
const saveButton = (page: Page) => page.getByRole('button', { name: /저장/ });
const action = (page: Page) => page.getByRole('textbox', { name: '당신의 행동' });
const send = (page: Page) => page.getByRole('button', { name: '실행', exact: true });
const choice = (page: Page, label: string) => page.getByRole('button', { name: label, exact: true });
const log = (page: Page) => page.getByRole('log');
const saveNotice = (page: Page) => page.getByRole('status').or(page.getByRole('alert')).filter({ hasText: /저장|보관|정리/ });

function holdResponse() {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  return { pending, release };
}

async function openRun(page: Page) {
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expect(log(page).getByText(opening.narrative, { exact: true })).toBeVisible();
}

async function expectEnding(page: Page) {
  await expect(log(page).getByText(ending.narrative, { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: '엔딩', exact: true })).toContainText(ending.ending);
}

test.use({ reducedMotion: 'reduce' });

test.beforeEach(async ({ page }) => {
  await page.route('**/api/game/chapters/ch1_revolution/savepoint', route => route.fulfill({ json: { status: 'no_save' } }));
});

test('FE-94-01 확정 턴만 저장하고 대기 중 제출 및 이전 회차 응답을 차단한다', async ({ page }) => {
  const heldTurn = holdResponse();
  const heldSave = holdResponse();
  const saves: unknown[] = [];
  const turns: unknown[] = [];
  const restart = { ...opening, session_id: 'save-second', narrative: '광장에 새로운 하루가 시작됩니다.' };
  let starts = 0;
  await page.route('**/api/game/start', route => route.fulfill({ json: ++starts === 1 ? opening : restart }));
  await page.route('**/api/game/endings', route => route.fulfill({ json: { items: [] } }));
  await page.route('**/api/game/turn', async route => {
    turns.push(route.request().postDataJSON());
    if (turns.length === 1) {
      await heldTurn.pending;
      await route.fulfill({ json: nextTurn });
    } else {
      await route.fulfill({
        json: { ...ending, session_id: restart.session_id, save: { status: 'archived', operation: 'ending' } },
      });
    }
  });
  await page.route('**/api/game/save', async route => {
    const body = route.request().postDataJSON();
    saves.push({ method: route.request().method(), body });
    if (saves.length === 1) {
      await route.fulfill({ json: { ...body, save: { status: 'saved', operation: 'manual' } } });
    } else {
      await heldSave.pending;
      await route.fulfill({ status: 503, json: { detail: 'save_failed' } });
    }
  });

  await openRun(page);
  const save = saveButton(page);
  await expect(save).toBeEnabled();
  await save.click();
  await expect.poll(() => saves.length).toBe(1);
  await expect(save).toHaveText('저장됨');
  await expect(save).toBeDisabled();
  await save.press('Enter');
  expect(saves).toHaveLength(1);

  try {
    await choice(page, opening.choices[0]).click();
    await expect.poll(() => turns.length).toBe(1);
    await expect(save).toBeDisabled();
    await save.press('Enter');
    expect(saves).toHaveLength(1);
    heldTurn.release();

    const nextChoice = choice(page, nextTurn.choices[0]);
    await expect(nextChoice).toBeEnabled();
    const pendingRequest = page.waitForRequest('**/api/game/save');
    await save.click();
    const oldRequest = await pendingRequest;
    await expect.poll(() => saves.length).toBe(2);
    await expect(save).toBeDisabled();
    await expect(nextChoice).toBeDisabled();
    await expect(action(page)).not.toBeEditable();
    await expect(send(page)).toBeDisabled();
    await save.press('Enter');
    await nextChoice.press('Enter');
    await action(page).press('Enter');

    await page.evaluate(() => { location.hash = 'endings'; });
    await expect(log(page)).toHaveCount(0);
    await page.evaluate(() => { location.hash = 'play/french-revolution'; });
    await confirmPersona(page);
    await expect(log(page).getByText(restart.narrative, { exact: true })).toBeVisible();

    heldSave.release();
    await (await oldRequest.response())?.finished();
    await expect(save).toBeEnabled();
    await expect(saveNotice(page)).toHaveCount(0);
    await expect(log(page).getByText(nextTurn.narrative, { exact: true })).toHaveCount(0);
    expect(turns).toHaveLength(1);

    await choice(page, opening.choices[0]).click();
    await expectEnding(page);
    await expect.poll(async () => await save.count() === 0 || await save.isDisabled()).toBe(true);
    if (await save.count()) await save.press('Enter');
    expect(saves).toEqual([
      { method: 'POST', body: { session_id: opening.session_id, turn: 1 } },
      { method: 'POST', body: { session_id: opening.session_id, turn: 2 } },
    ]);
  } finally {
    heldTurn.release();
    heldSave.release();
  }
});

test('자동 저장에 성공한 턴에서도 수동 저장 요청을 보내지 않는다', async ({ page }) => {
  let saves = 0;
  await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
  await page.route('**/api/game/turn', route => route.fulfill({
    json: { ...nextTurn, save: { status: 'saved', operation: 'automatic' } },
  }));
  await page.route('**/api/game/save', route => {
    saves += 1;
    return route.abort();
  });

  await openRun(page);
  await choice(page, opening.choices[0]).click();
  await expect(choice(page, nextTurn.choices[0])).toBeEnabled();
  const save = saveButton(page);
  await expect(save).toHaveText('저장됨');
  await expect(save).toBeDisabled();
  await save.press('Enter');
  expect(saves).toBe(0);
});

test('FE-94-02 자동 및 수동 저장 실패를 알리고 확정 화면을 유지한다', async ({ page }) => {
  const failures = [
    { status: 503, detail: 'save_failed', message: /저장.*(실패|못|없)/ },
    { status: 409, detail: 'turn_mismatch', message: /턴/ },
    { status: 409, detail: 'session_ended', message: /종료|끝난|끝났/ },
    { status: 409, detail: 'save_superseded', message: /새(로운)?\s*회차|다른\s*회차|최신|교체/ },
  ];
  let saves = 0;
  let turns = 0;
  await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
  await page.route('**/api/game/turn', route => {
    turns++;
    return route.fulfill({
      json: { ...nextTurn, save: { status: 'failed', operation: 'automatic', stage: 'write' } },
    });
  });
  await page.route('**/api/game/save', route => {
    const { status, detail } = failures[saves++] ?? failures[0];
    return route.fulfill({ status, json: { detail } });
  });

  await openRun(page);
  await choice(page, opening.choices[0]).click();
  const notice = saveNotice(page);
  const expectProgress = async () => {
    for (const text of [opening.narrative, opening.choices[0], nextTurn.narrative]) {
      await expect(log(page).getByText(text, { exact: true })).toBeVisible();
    }
    await expect(choice(page, nextTurn.choices[0])).toBeEnabled();
    await expect(page.getByText(nextTurn.report.npc_reaction, { exact: true })).toBeVisible();
  };
  await expect(notice).toContainText(/저장.*(실패|못|없)/);
  await expectProgress();
  expect(saves).toBe(0);

  const reasons = new Set<string>();
  for (const [index, failure] of failures.entries()) {
    const response = page.waitForResponse(reply =>
      reply.url().endsWith('/api/game/save') && reply.status() === failure.status,
    );
    await saveButton(page).click();
    await response;
    await expect(saveButton(page)).toBeEnabled();
    await expect(notice).toContainText(failure.message);
    reasons.add((await notice.innerText()).trim());
    await expectProgress();
    expect(saves).toBe(index + 1);
    expect(turns).toBe(1);
  }
  expect(reasons.size).toBe(failures.length);
});

const cleanupFailure = /(?=.*(?:보관|저장)[^.!?]*(?:완료|성공|됐|되었))(?=.*(?:정리|삭제).*(?:실패|못|없))/s;

for (const [stage, message] of [
  ['archive', /(?=.*(?:엔딩|결말))(?=.*(?:보관|저장).*(?:실패|못|없))/s],
  ['cleanup', cleanupFailure],
] as const) {
  test(`FE-94-02 엔딩과 ${stage} 실패 안내를 함께 표시한다`, async ({ page }) => {
    let turns = 0;
    let saves = 0;
    await page.route('**/api/game/start', route => route.fulfill({ json: opening }));
    await page.route('**/api/game/turn', route => {
      turns++;
      return route.fulfill({ json: { ...ending, save: { status: 'failed', operation: 'ending', stage } } });
    });
    await page.route('**/api/game/save', route => {
      saves++;
      return route.fulfill({ status: 503, json: { detail: 'save_failed' } });
    });

    await openRun(page);
    await choice(page, opening.choices[0]).click();
    await expectEnding(page);
    const notice = saveNotice(page);
    await expect(notice).toContainText(message);
    if (stage === 'archive') await expect(notice).not.toContainText(cleanupFailure);
    expect(turns).toBe(1);
    expect(saves).toBe(0);
  });
}
