import { test } from '@playwright/test';
import { openChapterTen } from './openChapter';

test.skip(({ headless }) => headless, 'Open the interactive preview with npm run preview:memory-lane.');

test('preview the saved adventure', async ({ page }) => {
  const { button } = await openChapterTen(page);
  await button.scrollIntoViewIfNeeded();
  console.log('Chapter 10 is ready. Click Take a Trip Down Memory Lane. Close the window to stop.');
  test.setTimeout(0);
  await page.waitForEvent('close', { timeout: 0 });
});
