import { expect, test, type Page } from '@playwright/test';

import {
  ensureSelectionPage,
  installFakeStorySocket,
  installFakeSupabase,
  waitForCarousel,
} from './helpers';

const saveFailed = { type: 'save_failed', retryable: true, message: 'Unable to save progress.' };
const initialSaveFailed = { ...saveFailed, retry_action: 'start' };

test.beforeEach(async ({ page }) => {
  await installFakeSupabase(page);
  await installFakeStorySocket(page);
  await page.route('**/api/adventure/active_by_client_uuid/**', (route) =>
    route.fulfill({ json: { adventure: null } }));
  await page.route('**/api/telemetry/client-event', (route) => route.fulfill({ status: 204 }));
  await page.route('**/api/feedback/check**', (route) =>
    route.fulfill({ json: { has_given_feedback: true } }));

  await ensureSelectionPage(page);
  await waitForCarousel(page, 'categoryCarousel');
  await page.evaluate(() => (window as any).categoryCarousel.select('clockwork_sky_city'));
  await page.locator('#category-continue-btn').click();
  await waitForCarousel(page, 'lessonCarousel');
  await page.evaluate(() => (window as any).lessonCarousel.select('Astronomy'));
  await page.locator('#lesson-start-btn').click();
  await page.waitForFunction(() => (window as any).__fakeStoryServer.sentMessages.length === 1);
});

async function emit(page: Page, payload: object) {
  await page.evaluate((data) => (window as any).__fakeStoryServer.emit(data), payload);
}

async function requests(page: Page) {
  return page.evaluate(() => {
    const server: { sockets: unknown[]; sentMessages: string[] } = (window as any).__fakeStoryServer;
    return {
      sockets: server.sockets.length,
      messages: server.sentMessages.map((message) => JSON.parse(message)),
    };
  });
}

async function receiveFirstChapter(page: Page) {
  await page.evaluate(() => {
    const server = (window as any).__fakeStoryServer;
    server.emit({ type: 'adventure_created', adventure_id: 'server-id', total_chapters: 10 });
    server.streamChapter(1, 'The moon appears.');
    server.emit({
      type: 'choices',
      choices: [1, 2, 3].map((id) => ({ id: 'path-' + id, text: 'Path ' + id })),
    });
  });
  await expect(page.locator('#loaderOverlay')).toBeHidden();
  await expect(page.locator('#choicesContainer .choice-card')).toHaveCount(3);
}

test('failed first save retries once per click on the same socket and accepts server progress', async ({ page }) => {
  const [start] = (await requests(page)).messages;
  expect(start.choice).toBe('start');
  await emit(page, initialSaveFailed);
  const retry = page.getByRole('button', { name: /try again/i });
  await expect(retry).toBeVisible();
  await expect(retry).toBeFocused();
  await expect(retry).toBeInViewport();
  await expect(page.locator('#choicesContainer .choice-card')).toHaveCount(0);

  // Another tab can change the shared cache while this reader waits for a retry.
  await page.evaluate(() => localStorage.setItem('adventure_state', JSON.stringify({
    adventure_id: 'stale-id', chapters: [{ chapter_number: 8 }],
  })));
  await retry.evaluate((button: HTMLButtonElement) => {
    button.click();
    button.click();
  });
  await expect(retry).toBeHidden();
  expect(await requests(page)).toEqual({ sockets: 1, messages: [start, start] });

  await emit(page, initialSaveFailed);
  await retry.click();
  await receiveFirstChapter(page);
  await expect(page.locator('#storyContent')).toHaveText('The moon appears.');
  await expect(page.locator('#current-chapter')).toHaveText('1');
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('adventure_state')!));
  expect(saved).toMatchObject({ adventure_id: 'server-id', chapters: [] });
  expect(await requests(page)).toEqual({ sockets: 1, messages: [start, start, start] });
});

test('later saves keep choices and a generation failure never replays a submitted answer', async ({ page }) => {
  await receiveFirstChapter(page);
  await emit(page, saveFailed);
  await expect(page.locator('.toast-notification')).toHaveText(saveFailed.message);
  await expect(page.getByRole('button', { name: /try again/i })).toBeHidden();
  await page.getByRole('button', { name: 'Path 2' }).click();

  const failure = { type: 'error', code: 'generation_failed', message: 'Could not create the next chapter.' };
  await emit(page, failure);
  await page.evaluate(() => (window as any).__fakeStoryServer.sockets[0].close());
  await expect(page.locator('#loaderOverlay')).toBeHidden();
  await expect(page.locator('#storyContainer').getByRole('alert')).toHaveText(failure.message);
  await expect(page.getByRole('link', { name: 'Return home' })).toHaveAttribute('href', '/');
  await expect(page.getByRole('button', { name: /try again/i })).toBeHidden();
  const { sockets, messages } = await requests(page);
  expect(sockets).toBe(1);
  expect(messages.map((message) => message.choice)).toEqual([
    'start', expect.objectContaining({ id: 'path-2', chapter_number: 1 }),
  ]);
});

test('a final save failure leaves Memory Lane available and only retries summary reveal', async ({ page }) => {
  await page.evaluate(() => {
    const server = (window as any).__fakeStoryServer;
    server.emit({ type: 'adventure_loaded', adventure_id: 'conclusion-id', current_chapter: 10, total_chapters: 10 });
    server.streamChapter(10, 'The journey ends.');
    server.emit({
      type: 'story_complete',
      state: {
        show_summary_button: true,
        stats: { total_lessons: 3, correct_lesson_answers: 2, completion_percentage: 67 },
      },
    });
  });
  const memoryLane = page.getByRole('button', { name: /Take a Trip Down Memory Lane/ });
  await memoryLane.click();
  await emit(page, saveFailed);
  await expect(page.locator('.toast-notification')).toHaveText(saveFailed.message);
  await expect(page.getByRole('button', { name: /try again/i })).toBeHidden();
  await memoryLane.click();
  const { sockets, messages } = await requests(page);
  expect(sockets).toBe(1);
  expect(messages.map((message) => message.choice)).toEqual(['start', 'reveal_summary', 'reveal_summary']);
});

test('a failed resume lookup directs the reader home without submitting another start', async ({ page }) => {
  const failure = { type: 'error', code: 'resume_failed', message: 'Unable to check saved progress.' };
  await emit(page, failure);
  await page.evaluate(() => (window as any).__fakeStoryServer.sockets[0].close());
  await expect(page.locator('#loaderOverlay')).toBeHidden();
  await expect(page.locator('#storyContainer').getByRole('alert')).toHaveText(failure.message);
  await expect(page.getByRole('link', { name: 'Return home' })).toHaveAttribute('href', '/');
  await expect(page.getByRole('button', { name: /try again/i })).toBeHidden();
  expect((await requests(page)).messages).toHaveLength(1);
});

test('a lost connection during first save recovery cannot start on another socket', async ({ page }) => {
  await emit(page, initialSaveFailed);
  const retry = page.getByRole('button', { name: /try again/i });
  await retry.click();
  await page.evaluate(() => {
    const socket = (window as any).__fakeStoryServer.sockets[0];
    (window as any).appState.wsManager.baseDelayMs = 0;
    socket.readyState = WebSocket.CLOSED;
    socket.onclose(new CloseEvent('close', { wasClean: false }));
  });
  await expect(page.locator('#storyContainer').getByRole('alert')).toContainText('connection closed');
  await expect(page.getByRole('link', { name: 'Return home' })).toHaveAttribute('href', '/');
  await expect(retry).toBeHidden();
  const { sockets, messages } = await requests(page);
  expect(sockets).toBe(1);
  expect(messages.map((message) => message.choice)).toEqual(['start', 'start']);
});

test('a stale first save error after creation cannot replace current chapter choices', async ({ page }) => {
  await receiveFirstChapter(page);
  await emit(page, initialSaveFailed);
  await expect(page.getByRole('button', { name: /try again/i })).toBeHidden();
  await expect(page.locator('#choicesContainer .choice-card')).toHaveCount(3);
  expect((await requests(page)).messages).toHaveLength(1);
});

test('a quick save retry keeps the reader busy while the first chapter is generated', async ({ page }) => {
  await page.clock.install();
  await emit(page, initialSaveFailed);
  await page.getByRole('button', { name: /try again/i }).evaluate((button: HTMLButtonElement) => button.click());
  await emit(page, { type: 'adventure_created', adventure_id: 'server-id', total_chapters: 10 });
  // Advance beyond the previous error's 300 ms loader fade.
  await page.clock.runFor(500);
  await expect(page.locator('#loaderOverlay')).toBeVisible();
  await expect(page.locator('.loader-step.active')).toHaveText('Crafting Story');

  await expect(page.locator('#loadingPhrase')).toHaveText(/\S/);
  const retry = page.locator('#loaderRetryBtn');
  await page.clock.fastForward(60_000);
  await expect(page.locator('#loadingPhrase')).toBeVisible();
  await expect(retry).toBeHidden();

  await page.clock.fastForward(30_000);
  await expect(page.locator('#loaderError')).toContainText('taking longer than expected');
  await retry.click();
  await page.clock.runFor(1200);
  expect((await requests(page)).sockets).toBe(2);
  await expect(retry).toBeHidden();
  await expect(page.locator('.loader-progress')).toHaveCSS('opacity', '1');
});
