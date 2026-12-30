import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const chapterId = 'ch1_revolution';
const sessionId = 'e2e-scene-session';
const openingKey = 'ch1_revolution_scene_01';
const nextKey = 'ch1_revolution_scene_02';
const openingChoice = '군중 대표에게 말을 건다';
const nextNarrative = '대표가 좁은 골목을 가리킵니다.';
const pixelPng = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
  'base64',
);

const imagePath = (turn: number) => `/api/game/sessions/${sessionId}/scene-images/${turn}/content`;
const sceneImage = (page: Page, turn: number) => page.locator(`img[src="${imagePath(turn)}"]`);
const fallbackCard = (page: Page) => page.getByRole('region', { name: '장면 이미지 대체 카드' });

test.use({ reducedMotion: 'reduce' });

async function mockGame(page: Page) {
  await page.route(`**/api/game/chapters/${chapterId}/savepoint`, route => route.fulfill({ json: { status: 'no_save' } }));
  await page.route('**/api/game/start', (route) => route.fulfill({
    json: {
      session_id: sessionId,
      chapter_id: chapterId,
      turn: 1,
      report: {
        persona: [], stats: { trust: 50, wealth: 35, influence: 35 },
        latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null,
      },
      narrative: '광장에 군중이 모이고 있습니다.',
      current_trust: 50,
      persona: [],
      stats: { trust: 50, wealth: 35, influence: 35 },
      scene_id: 1,
      asset_key: openingKey,
      scene_entry_turn: 1,
      scene_image: { status: 'ready', entry_turn: 1, image_url: imagePath(1) },
      choices: [openingChoice],
    },
  }));
  await page.route('**/api/game/turn', (route) => route.fulfill({
    json: {
      session_id: sessionId,
      chapter_id: chapterId,
      turn: 2,
      report: {
        persona: [], stats: { trust: 50, wealth: 35, influence: 35 },
        latest_tendency: 'moderate', madness_score: 0, player_type: '온건형', npc_reaction: null,
      },
      narrative: nextNarrative,
      current_trust: 50,
      persona: [],
      stats: { trust: 50, wealth: 35, influence: 35 },
      scene_id: 2,
      asset_key: nextKey,
      scene_entry_turn: 2,
      scene_image: { status: 'ready', entry_turn: 2, image_url: imagePath(2) },
      choices: ['골목으로 들어간다'],
      tendency: 'moderate',
      trust_delta: 0,
      ending: null,
    },
  }));
}

async function servePng(page: Page, turn: number) {
  await page.route(`**${imagePath(turn)}`, (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: pixelPng,
  }));
}

async function expectFallback(page: Page, turn: number) {
  await expect(fallbackCard(page)).toBeVisible();
  await expect(sceneImage(page, turn)).toHaveCount(0);
}

async function expectLoadedImage(page: Page, turn: number) {
  const image = sceneImage(page, turn);
  await expect(image).toBeVisible();
  await expect(image).toHaveJSProperty('naturalWidth', 1);
}

test('FE-02 장면 이미지가 404이면 대체 카드를 표시하고 턴을 진행한다', async ({ page }) => {
  await mockGame(page);
  await page.route(`**${imagePath(1)}`, (route) => route.fulfill({ status: 404 }));
  await servePng(page, 2);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, 1);

  const turnRequest = page.waitForRequest((request) =>
    request.method() === 'POST' && new URL(request.url()).pathname === '/api/game/turn',
  );
  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  expect((await turnRequest).postDataJSON()).toEqual({
    session_id: sessionId,
    player_input: openingChoice,
  });
  await expect(page.getByText(nextNarrative, { exact: true })).toBeVisible();
});

test('FE-02 200 응답을 PNG로 디코딩할 수 없으면 대체 카드를 표시한다', async ({ page }) => {
  await mockGame(page);
  await page.route(`**${imagePath(1)}`, (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: 'corrupt image payload',
  }));
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, 1);
});

test('FE-126 다음 장면의 PNG를 표시하고 이전 장면의 대체 카드를 남긴다', async ({ page }) => {
  await mockGame(page);
  await page.route(`**${imagePath(1)}`, (route) => route.fulfill({ status: 404 }));
  await servePng(page, 2);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, 1);

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expectLoadedImage(page, 2);
  await expect(page.getByRole('log').getByRole('region', { name: '장면 이미지 대체 카드' })).toHaveCount(1);
});

test('FE-01 이전 장면 이미지의 지연된 오류가 새 이미지를 가리지 않는다', async ({ page }) => {
  await mockGame(page);
  await servePng(page, 1);
  await servePng(page, 2);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectLoadedImage(page, 1);
  const previousImage = await sceneImage(page, 1).elementHandle();

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expectLoadedImage(page, 2);
  await expect(fallbackCard(page)).toHaveCount(0);
  await previousImage.evaluate((image) => image.dispatchEvent(new Event('error')));

  await expectLoadedImage(page, 2);
  await expectFallback(page, 1);
});
