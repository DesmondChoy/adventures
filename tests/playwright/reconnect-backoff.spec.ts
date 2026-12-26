import { expect, test, type Page } from '@playwright/test';

import { installFakeStorySocket, installFakeSupabase } from './helpers';

async function disconnectReader(page: Page, resume = true, clean = false) {
  await installFakeSupabase(page);
  await installFakeStorySocket(page);
  await page.route('**/api/telemetry/client-event', route => route.fulfill({ status: 204 }));
  await page.addInitScript(() => {
    localStorage.setItem('adventure_state', JSON.stringify({
      storyCategory: 'clockwork_sky_city', lessonTopic: 'Astronomy',
      adventure_id: 'saved', chapters: [{ chapter_number: 1 }],
    }));
  });
  await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') });
  await page.goto(resume ? '/select?resume_adventure_id=saved' : '/select');
  await page.waitForFunction(() => (window as any).__fakeStoryServer.sentMessages.length === 1);
  await page.evaluate(() => {
    const server = (window as any).__fakeStoryServer;
    function replay() {
      const progress = { current_chapter: 1, total_chapters: 10 };
      server.emit({
        type: 'adventure_loaded', ...progress, adventure_id: 'saved',
        story_category: 'clockwork_sky_city', lesson_topic: 'Astronomy',
      });
      server.emit({ type: 'chapter_update', replay: true, ...progress });
      for (const frame of ['Choose ', 'wisely. ', '\n\n']) server.emit(frame);
      server.emit({
        type: 'choices',
        choices: ['Sun', 'Moon', 'Stars'].map(text => ({ id: text.toLowerCase(), text })),
      });
      server.emit({ type: 'hide_loader' });
    }
    replay();
    server.onSend = (raw: string) => {
      if (typeof JSON.parse(raw).choice === 'string') replay();
    };
  });
  await expect(page.getByRole('button', { name: 'Moon' })).toBeVisible();
  await page.clock.pauseAt(new Date('2026-01-01T00:01:00Z'));
  await page.evaluate((clean) => {
    const socket = (window as any).__fakeStoryServer.sockets[0];
    if (clean) return socket.close();
    socket.readyState = WebSocket.CLOSED;
    socket.onclose(new CloseEvent('close', { code: 1006, wasClean: false }));
  }, clean);
  await page.clock.runFor(100);
}

function requests(page: Page) {
  return page.evaluate(() => {
    const server = (window as any).__fakeStoryServer;
    return {
      sockets: server.sockets.length,
      choices: server.sentMessages.map((raw: string) => JSON.parse(raw).choice),
    };
  });
}

for (const handshake of ['start', 'resume_specific_adventure']) {
  test(`a click during backoff shares the automatic ${handshake} reconnect`, async ({ page }) => {
    await disconnectReader(page, handshake === 'resume_specific_adventure');
    const moon = page.getByRole('button', { name: 'Moon' });
    await moon.dispatchEvent('click');
    await page.clock.runFor(901);
    await expect.poll(async () => (await requests(page)).choices).toEqual([handshake, handshake]);
    await page.clock.runFor(399);
    expect(await requests(page)).toEqual({ sockets: 2, choices: [handshake, handshake] });

    await moon.dispatchEvent('click');
    expect((await requests(page)).choices).toEqual([
      handshake, handshake, { id: 'moon', text: 'Moon', chapter_number: 1 },
    ]);
  });
}

test('reset during backoff prevents a delayed connection from reopening the adventure', async ({ page }) => {
  await disconnectReader(page);
  await page.evaluate(() => (window as any).resetApplicationState());
  await page.clock.runFor(1300);
  expect(await requests(page)).toEqual({ sockets: 1, choices: ['resume_specific_adventure'] });
});

test('a reconnect click cannot submit a choice before the server replays the chapter', async ({ page }) => {
  await disconnectReader(page);
  await page.evaluate(() => { (window as any).__fakeStoryServer.onSend = null; });
  await page.getByRole('button', { name: 'Moon' }).dispatchEvent('click');
  await page.clock.runFor(901);
  await expect.poll(async () => (await requests(page)).choices.length).toBe(2);
  await page.clock.runFor(399);
  expect((await requests(page)).choices.filter((choice: unknown) => typeof choice !== 'string')).toEqual([]);
});

test('an automatic reopen cannot send an old button on the new socket', async ({ page }) => {
  await disconnectReader(page);
  await page.evaluate(() => { (window as any).__fakeStoryServer.onSend = null; });
  await page.clock.runFor(901);
  const handshakes = ['resume_specific_adventure', 'resume_specific_adventure'];
  await expect.poll(async () => (await requests(page)).choices).toEqual(handshakes);
  await page.getByRole('button', { name: 'Moon' }).dispatchEvent('click');
  expect((await requests(page)).choices).toEqual(handshakes);
});

for (const reason of ['no saved state', 'too many attempts']) {
  test(`a choice with ${reason} ends the loader and offers recovery`, async ({ page }) => {
    await disconnectReader(page, false, true);
    await page.evaluate(reason => {
      const manager = (window as any).appState.wsManager;
      if (reason === 'no saved state') localStorage.removeItem('adventure_state');
      else manager.reconnectAttempts = manager.maxReconnectAttempts;
    }, reason);
    await page.getByRole('button', { name: 'Moon' }).dispatchEvent('click');
    await page.clock.runFor(5500);
    expect(await page.locator('#loaderOverlay').isVisible()).toBe(false);
    await expect(page.getByRole('link', { name: 'Return home' })).toBeVisible();
    expect(await requests(page)).toEqual({ sockets: 1, choices: ['start'] });
  });
}
