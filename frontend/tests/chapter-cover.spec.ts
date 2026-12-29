import { expect, test, type Locator } from '@playwright/test';

const coverPath = '/assets/chapters/ch1_revolution.png';
const coverImage = '.chapter-photo .chapter-cover-image';
const validPng = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO7+8n8AAAAASUVORK5CYII=',
  'base64',
);

test.use({ reducedMotion: 'reduce' });

async function expectLoadedCover(photoContainer: Locator) {
  const image = photoContainer.locator(coverImage);
  await expect(image).toBeVisible();
  await expect(image).toHaveAttribute('src', coverPath);
  await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth)).toBeGreaterThan(0);
  await expect(photoContainer.locator('.chapter-photo .chapter-scene')).toHaveCount(0);
}

async function expectSceneFallback(photoContainer: Locator, scene: string) {
  await expect(photoContainer.locator(`.chapter-photo .chapter-scene--${scene}`)).toBeVisible();
  await expect(photoContainer.locator(coverImage)).toHaveCount(0);
}

test('프랑스 대혁명 카드와 확인 모달에서 커버 이미지를 불러온다', async ({ page }) => {
  await page.route(`**${coverPath}`, (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: validPng }),
  );
  await page.goto('/');
  const card = page.getByRole('link', { name: '프랑스 대혁명 상세 보기', exact: true });
  await expectLoadedCover(card);

  await card.click();
  await expectLoadedCover(page.getByRole('dialog', { name: '프랑스 대혁명이(가) 맞습니까?' }));
});

test('커버가 지정되지 않은 조선의 마지막 밤은 카드와 확인 모달에서 CSS 일러스트를 표시한다', async ({ page }) => {
  await page.goto('/');
  const card = page.getByRole('link', { name: '조선의 마지막 밤 상세 보기', exact: true });
  await expectSceneFallback(card, 'palace');

  await card.click();
  await expectSceneFallback(page.getByRole('dialog', { name: '조선의 마지막 밤이(가) 맞습니까?' }), 'palace');
});

test('커버 요청이 404이면 카드와 확인 모달에서 CSS 일러스트로 전환한다', async ({ page }) => {
  await page.route(`**${coverPath}`, (route) => route.fulfill({ status: 404 }));
  const response = page.waitForResponse((response) => new URL(response.url()).pathname === coverPath);
  await page.goto('/');
  expect((await response).status()).toBe(404);

  const card = page.getByRole('link', { name: '프랑스 대혁명 상세 보기', exact: true });
  await expectSceneFallback(card, 'gate');

  await card.click();
  await expectSceneFallback(page.getByRole('dialog', { name: '프랑스 대혁명이(가) 맞습니까?' }), 'gate');
});

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`챕터 확정 후 인물 설정으로 전환한다 (${reducedMotion})`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion });
    await page.route('**/api/game/chapters/ch1_revolution/savepoint', route => route.fulfill({ json: { status: 'no_save' } }));
    await page.goto('/');
    const chapter = page.getByRole('link', { name: '프랑스 대혁명 상세 보기' });
    await chapter.click();
    await page.evaluate(() => {
      document.addEventListener('animationstart', event => {
        if (event.animationName.startsWith('chapter-')) {
          document.body.classList.add(event.animationName);
        }
      });
    });
    await page.getByRole('button', { name: '네', exact: true }).click();
    await expect(page).toHaveURL(/#play\/french-revolution$/);
    await expect(page.locator('html')).not.toHaveClass(/chapter-entering/);
    await expect(page.getByRole('textbox')).toBeFocused();
    const animated = reducedMotion === 'no-preference' && await page.evaluate(() => !!document.startViewTransition);
    for (const name of ['chapter-impact', 'chapter-freeze']) {
      expect(await page.locator('body').evaluate((body, key) => body.classList.contains(key), name)).toBe(animated);
    }
    await page.goBack();
    await expect(chapter).toBeVisible();
  });
}
