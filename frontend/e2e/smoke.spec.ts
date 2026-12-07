import { expect, test } from '@playwright/test';

test('arrival -> talk -> camera toggle -> notebook -> dev HUD', async ({ page }) => {
  await page.goto('/');

  // Arrival screen
  await expect(page.getByRole('heading', { name: 'Lyra' })).toBeVisible();
  await expect(page.getByText(/API in POC mode/i)).toBeVisible();

  // Start voice conversation (camera off by default)
  await page.getByRole('button', { name: 'talk', exact: true }).click();
  await expect(page.getByRole('button', { name: /camera off/i })).toBeVisible();

  // Toggle camera on -> off with fake media device
  await page.getByRole('button', { name: /camera off/i }).click();
  await expect(page.getByRole('button', { name: /camera on/i })).toBeVisible();
  await page.getByRole('button', { name: /camera on/i }).click();
  await expect(page.getByRole('button', { name: /camera off/i })).toBeVisible();

  // Open Notebook drawer and switch to Settings tab
  await page.getByRole('button', { name: 'notebook' }).click();
  await expect(page.getByRole('dialog', { name: 'notebook' })).toBeVisible();
  await page.getByRole('tab', { name: 'settings' }).click();
  await expect(page.getByText('brain API egress')).toBeVisible();
  await page.getByRole('button', { name: 'Close notebook' }).click();

  // Toggle Dev HUD with `?`
  await page.keyboard.press('?');
  await expect(page.getByRole('dialog', { name: 'Developer HUD' })).toBeVisible();
});
