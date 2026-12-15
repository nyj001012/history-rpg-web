import { expect, test, type Page } from '@playwright/test';

import { confirmPersona } from './persona';

const chapterPath = '/#play/french-revolution';
const chapterId = 'ch1_revolution';
const sessionId = 'e2e-scene-session';
const openingKey = 'ch1_revolution_scene_01';
const nextKey = 'ch1_revolution_scene_02';
const openingSlot = '대성공, 군림';
const openingChoice = '군중 대표에게 말을 건다';
const nextNarrative = '대표가 좁은 골목을 가리킵니다.';
const pixelPng = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
  'base64',
);

const imagePath = (key: string) => `/assets/scenes/${key}.png`;
const sceneImage = (page: Page, key: string) => page.locator(`img[src="${imagePath(key)}"]`);
const fallbackCard = (page: Page) => page.getByRole('region', { name: '장면 이미지 대체 카드' });

test.use({ reducedMotion: 'reduce' });

async function mockGame(page: Page, startingAssetKey = openingKey) {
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
      asset_key: startingAssetKey,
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
      choices: ['골목으로 들어간다'],
      tendency: 'moderate',
      trust_delta: 0,
      ending: null,
    },
  }));
}

async function servePng(page: Page, key: string) {
  await page.route(`**${imagePath(key)}`, (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: pixelPng,
  }));
}

async function expectFallback(page: Page, key: string, slot: string) {
  const card = fallbackCard(page);
  await expect(card).toBeVisible();
  await expect(card.getByText(key, { exact: true })).toBeVisible();
  await expect(card.getByText(slot, { exact: true })).toBeVisible();
  await expect(sceneImage(page, key)).toHaveCount(0);
}

async function expectLoadedImage(page: Page, key: string) {
  const image = sceneImage(page, key);
  await expect(image).toBeVisible();
  await expect(image).toHaveJSProperty('naturalWidth', 1);
}

test('FE-ASSET-01 장면 PNG가 404이면 대체 카드를 표시하고 턴을 진행한다', async ({ page }) => {
  const defaultKey = 'default_scene_08';
  await mockGame(page, defaultKey);
  await page.route(`**${imagePath(defaultKey)}`, (route) => route.fulfill({ status: 404 }));
  await servePng(page, nextKey);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, defaultKey, openingSlot);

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

test('FE-ASSET-02 200 응답을 PNG로 디코딩할 수 없으면 대체 카드를 표시한다', async ({ page }) => {
  await mockGame(page);
  await page.route(`**${imagePath(openingKey)}`, (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: 'corrupt image payload',
  }));
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, openingKey, openingSlot);
});

test('FE-ASSET-03 다음 장면의 PNG가 로드되면 대체 카드에서 이미지로 바뀐다', async ({ page }) => {
  await mockGame(page);
  await page.route(`**${imagePath(openingKey)}`, (route) => route.fulfill({ status: 404 }));
  await servePng(page, nextKey);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectFallback(page, openingKey, openingSlot);

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expectLoadedImage(page, nextKey);
  await expect(fallbackCard(page)).toHaveCount(0);
});

test('FE-ASSET-04 이전 장면의 지연된 오류가 새 이미지를 가리지 않는다', async ({ page }) => {
  await mockGame(page);
  await servePng(page, openingKey);
  await servePng(page, nextKey);
  await page.goto(chapterPath);
  await confirmPersona(page);
  await expectLoadedImage(page, openingKey);
  const previousImage = await sceneImage(page, openingKey).elementHandle();

  await page.getByRole('button', { name: openingChoice, exact: true }).click();
  await expectLoadedImage(page, nextKey);
  await expect(fallbackCard(page)).toHaveCount(0);
  await previousImage.evaluate((image) => image.dispatchEvent(new Event('error')));

  await expectLoadedImage(page, nextKey);
  await expect(fallbackCard(page)).toHaveCount(0);
});
