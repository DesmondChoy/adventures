import { expect, test, type Page } from '@playwright/test';

import {
  ensureSelectionPage,
  installFakeStorySocket,
  installFakeSupabase,
  waitForCarousel,
} from './helpers';

const adventure = {
  adventure_id: '11111111-1111-4111-8111-111111111111',
  story_category_id: 'clockwork_sky_city',
  story_category: 'Clockwork Sky City',
  lesson_topic: 'Astronomy',
  current_chapter: 4,
  total_chapters: 10,
  last_updated: '2026-01-01T00:00:00Z',
};

async function chooseAdventure(
  page: Page, guest: boolean, world: string, topic: string, failFirstLookup = false,
) {
  await page.route('https://**', (route) => route.abort());
  await installFakeSupabase(page, guest);
  await installFakeStorySocket(page);
  const lookup = guest ? '**/api/adventure/active_by_client_uuid/**' : '**/api/user/current-adventure';
  await page.route(lookup, (route) => route.fulfill({ json: { adventure } }));
  if (failFirstLookup) {
    await page.route(lookup, (route) => route.fulfill({ status: 500 }), { times: 1 });
  }
  const abandonments: string[] = [];
  await page.route('**/api/adventure/*/abandon', (route) => {
    abandonments.push(route.request().url());
    return route.fulfill({ json: {} });
  });

  await ensureSelectionPage(page);
  await waitForCarousel(page, 'categoryCarousel');
  await page.evaluate((id) => (window as any).categoryCarousel.select(id), world);
  await page.locator('#category-continue-btn').click();
  await waitForCarousel(page, 'lessonCarousel');
  await page.evaluate((name) => (window as any).lessonCarousel.select(name), topic);
  await page.locator('#lesson-start-btn').click();
  if (failFirstLookup) {
    await expect(page.getByText('Could not check for existing adventures.', { exact: false })).toBeVisible();
    expect(await page.evaluate(() => (window as any).__fakeStoryServer.sockets.length)).toBe(0);
    await page.locator('#lesson-start-btn').click();
  }
  await page.waitForFunction(() =>
    document.getElementById('conflictModal')!.style.display === 'flex'
      || (window as any).__fakeStoryServer.sentMessages.length > 0,
  );
  return abandonments;
}

test('a failed lookup lets the player retry before confirming a replacement', async ({ page }) => {
  const abandonments = await chooseAdventure(page, false, 'jade_mountain', 'Astronomy', true);
  await expect(page.locator('#conflictModal')).toBeVisible();
  await expect(page.locator('#conflictModalCurrentAdventureName')).toHaveText(adventure.story_category);
  expect(abandonments).toEqual([]);
  expect(await page.evaluate(() => (window as any).__fakeStoryServer.sockets.length)).toBe(0);
});

test('Start Fresh on the landing page still explicitly abandons the selected save', async ({ page }) => {
  await page.route('https://**', (route) => route.abort());
  await installFakeSupabase(page, false);
  await page.route('**/api/user/current-adventure', (route) => route.fulfill({ json: { adventure } }));
  const abandonments: string[] = [];
  await page.route('**/api/adventure/*/abandon', (route) => {
    const request = route.request();
    abandonments.push(`${request.method()} ${new URL(request.url()).pathname}`);
    return route.fulfill({ json: {} });
  });
  await page.route('**/select', (route) => route.fulfill({ contentType: 'text/html', body: 'Select' }));
  await page.goto('/');
  await page.getByRole('button', { name: 'Start Fresh' }).click();
  await expect(page).toHaveURL(/\/select$/);
  expect(abandonments).toEqual([`POST /api/adventure/${adventure.adventure_id}/abandon`]);
});

for (const guest of [false, true]) {
  test(`confirming a replacement keeps the ${guest ? 'guest' : 'signed-in player'} save until the server writes`, async ({ page }) => {
    const abandonments = await chooseAdventure(page, guest, 'jade_mountain', 'Astronomy');
    await page.locator('#abandonAndStartBtn').click();
    await expect(page.locator('#conflictModal')).toBeHidden();
    await page.waitForFunction(() => (window as any).__fakeStoryServer.sentMessages.length > 0);
    const socket = await page.evaluate(() => {
      const server = (window as any).__fakeStoryServer;
      return { url: server.sockets[0].url, message: JSON.parse(server.sentMessages[0]) };
    });
    expect(new URL(socket.url).pathname).toBe('/ws/story/jade_mountain/Astronomy');
    expect(new URL(socket.url).searchParams.has('resume_adventure_id')).toBe(false);
    expect(socket.message.choice).toBe('start');
    expect(abandonments).toEqual([]);
  });

  test(`matching world and topic resume directly for a ${guest ? 'guest' : 'signed-in player'}`, async ({ page }) => {
    const abandonments = await chooseAdventure(page, guest, 'clockwork_sky_city', 'Astronomy');
    await expect(page.locator('#conflictModal')).toBeHidden();
    expect(abandonments).toEqual([]);
    expect(new URL(page.url()).searchParams.get('resume_adventure_id')).toBe(adventure.adventure_id);
    const socket = await page.evaluate(() => {
      const server = (window as any).__fakeStoryServer;
      return { url: server.sockets[0].url, message: JSON.parse(server.sentMessages[0]) };
    });
    expect(new URL(socket.url).pathname).toBe('/ws/story/clockwork_sky_city/Astronomy');
    expect(new URL(socket.url).searchParams.get('resume_adventure_id')).toBe(adventure.adventure_id);
    expect(socket.message).toEqual({
      choice: 'resume_specific_adventure',
      adventure_id_to_resume: adventure.adventure_id,
    });
  });
}

for (const change of [
  { field: 'world', world: 'jade_mountain', name: 'Jade Mountain', topic: 'Astronomy' },
  { field: 'topic', world: 'clockwork_sky_city', name: 'Clockwork Sky City', topic: 'Farm Animals' },
]) {
  test(`a different ${change.field} requires confirmation before replacing`, async ({ page }) => {
    const abandonments = await chooseAdventure(page, false, change.world, change.topic);
    await expect(page.locator('#conflictModal')).toBeVisible();
    await expect(page.locator('#conflictModalCurrentAdventureName')).toHaveText(adventure.story_category);
    await expect(page.locator('#conflictModalNewAdventureName')).toHaveText(change.name);
    await expect(page.locator('#conflictModalNewLessonTopic')).toHaveText(change.topic);
    await page.locator('#cancelConflictBtn').click();
    await expect(page.locator('#conflictModal')).toBeHidden();
    expect(abandonments).toEqual([]);
    expect(await page.evaluate(() => (window as any).__fakeStoryServer.sockets.length)).toBe(0);
  });
}
