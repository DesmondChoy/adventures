import { expect, test } from '@playwright/test';

import { ensureSelectionPage, installFakeStorySocket, installFakeSupabase } from './helpers';

test('a click waiting on reconnect cannot answer the resumed chapter', async ({ page }) => {
  await installFakeSupabase(page);
  await installFakeStorySocket(page);
  await page.addInitScript(() => {
    localStorage.setItem('adventure_state', JSON.stringify({
      storyCategory: 'clockwork_sky_city',
      lessonTopic: 'Astronomy',
      chapters: [{ chapter_number: 1 }],
    }));
  });
  await ensureSelectionPage(page);
  await page.waitForFunction(() => (window as any).__fakeStoryServer.sentMessages.length === 1);
  await page.evaluate(() => {
    const server = (window as any).__fakeStoryServer;
    server.streamChapter(1, 'The adventure begins.');
    server.emit({ type: 'choices', choices: [{ id: 'chapter_1_0', text: 'Open the door' }] });
    server.onSend = (raw: string) => {
      if (JSON.parse(raw).choice !== 'start') return;
      server.emit({ type: 'adventure_loaded', current_chapter: 2, total_chapters: 10 });
      server.emit({ type: 'story', content: 'Choose a planet.' });
      server.emit({ type: 'choices', choices: [{ id: 'correct', text: 'Saturn' }] });
    };
  });

  await expect(page.locator('#loaderOverlay')).toBeHidden();
  await page.evaluate(() => (window as any).__fakeStoryServer.sockets[0].close());
  await page.getByRole('button', { name: 'Open the door' }).click();
  await expect(page.locator('#current-chapter')).toHaveText('2');
  await expect(page.locator('#loaderOverlay')).toBeHidden();

  const choices = () => page.evaluate(() =>
    (window as any).__fakeStoryServer.sentMessages.map((raw: string) => JSON.parse(raw).choice));
  expect(await choices()).toEqual(['start', 'start']);
  await expect(page.locator('#storyContent')).toContainText('Choose a planet.');
  await page.getByRole('button', { name: 'Saturn' }).click();
  expect(await choices()).toEqual([
    'start', 'start', { id: 'correct', text: 'Saturn', chapter_number: 2 },
  ]);
});
