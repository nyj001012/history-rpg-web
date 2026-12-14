import type { Page } from '@playwright/test';

export async function confirmPersona(page: Page) {
  await page.getByRole('textbox').press('Enter');
  await page.getByRole('button', { name: '맞습니다.', exact: true }).click();
}
