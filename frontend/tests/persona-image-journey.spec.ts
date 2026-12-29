import { expect, test } from '@playwright/test';
import { confirmPersona } from './persona';

test('페르소나 입력 후 이미지 대기 중 엔딩에 도달하고 기록에서 완성된 이미지를 확인한다', async ({ page }) => {
  const session = 'journey-session';
  const imagePath = `/api/game/sessions/${session}/scene-images/1/content`;
  const pending = { status: 'pending', entry_turn: 1 };
  const ready = { status: 'ready', entry_turn: 1, image_url: imagePath };
  const stats = { trust: 50, wealth: 35, influence: 35 };
  const base = {
    session_id: session, chapter_id: 'ch1_revolution', turn: 1, scene_id: 1,
    asset_key: 'ch1_revolution_scene_01', narrative: '광장의 아침이 밝았습니다.',
    choices: ['군중에게 다가간다'], current_trust: 50, persona: [], stats,
    report: { persona: [], stats, latest_tendency: null, madness_score: null, player_type: null, npc_reaction: null },
    scene_entry_turn: 1, scene_image: pending,
  };
  let ended = false;
  let imageReady = false;
  await page.route('**/api/game/chapters/ch1_revolution/savepoint', route => route.fulfill({ json: { status: 'no_save' } }));
  await page.route('**/api/game/start', route => route.fulfill({ json: base }));
  await page.route('**/api/game/turn', route => {
    ended = true;
    return route.fulfill({ json: { ...base, turn: 2, narrative: '군중이 길을 열어 줍니다.', choices: [], tendency: 'moderate', trust_delta: 0, ending: '새로운_시작', ending_scene_entry_turn: 1 } });
  });
  await page.route('**/api/game/endings', route => route.fulfill({ json: { items: ended ? [{
    session_id: session, chapter_id: 'ch1_revolution', ending_code: '새로운_시작',
    ending_title: '새로운 시작', real_history_diff: null, ended_at: '2026-12-15T00:00:00Z',
    scene_image: imageReady ? ready : pending,
  }] : [] } }));
  await page.route(`**/api/game/sessions/${session}/scene-images/1`, route => route.fulfill({ json: { session_id: session, scene_image: imageReady ? ready : pending } }));
  await page.route(`**${imagePath}`, route => route.fulfill({ contentType: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC', 'base64') }));
  await page.goto('/#play/french-revolution');
  await confirmPersona(page);
  await expect(page.getByRole('status').filter({ hasText: /생성/ })).toBeVisible();
  await page.getByRole('button', { name: '군중에게 다가간다' }).click();
  await expect(page.getByRole('region', { name: '엔딩', exact: true })).toBeVisible();
  await page.goto('/#endings');
  await expect(page.getByRole('heading', { name: '새로운 시작', exact: true })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: /생성/ })).toBeVisible();
  imageReady = true;
  await expect(page.locator(`img[src="${imagePath}"]`)).toHaveJSProperty('naturalWidth', 1, { timeout: 10000 });
  await page.reload();
  await expect(page.locator(`img[src="${imagePath}"]`)).toHaveJSProperty('naturalWidth', 1);
});
