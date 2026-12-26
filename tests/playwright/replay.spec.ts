import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { ensureSelectionPage, installFakeStorySocket, installFakeSupabase } from './helpers';

// Verified against the router's saved chapter response by pytest.
const replay = JSON.parse(readFileSync('tests/playwright/fixtures/replay.json', 'utf8'));

async function emit(page: Page, frames: unknown[]) {
  await page.evaluate(messages => {
    for (const message of messages) (window as any).__fakeStoryServer.emit(message);
  }, frames);
}

test.beforeEach(async ({ page }) => {
  await installFakeSupabase(page);
  await installFakeStorySocket(page);
  await page.addInitScript(() => {
    localStorage.setItem('adventure_state', JSON.stringify({
      storyCategory: 'forest', lessonTopic: 'maps', chapters: [{ chapter_number: 1 }],
    }));
  });
  await ensureSelectionPage(page);
  await page.waitForFunction(() => (window as any).__fakeStoryServer.sentMessages.length === 1);
  await page.clock.install();
  await page.clock.pauseAt(new Date(Date.now() + 1000));
});

test('raw replay preserves numbers, quoted words and other JSON values', async ({ page }) => {
  await emit(page, replay);
  expect((await page.locator('#storyContent p').allTextContents()).map(p => p.trim())).toEqual([
    'Find 42 stars and say "hello" aloud.',
    'Try true false null [] {} today.',
    'Print {"type":"ping"} here.',
  ]);
});

test('same chapter replay replaces previous prose and choices once', async ({ page }) => {
  await emit(page, replay);
  await page.clock.runFor(3500);
  const choices = page.locator('#choicesContainer button');
  expect(await choices.count()).toBe(3);
  const original = await page.locator('#storyContent').textContent();
  await emit(page, replay.slice(0, 2));
  expect.soft(await choices.count()).toBe(0);
  await emit(page, replay.slice(2));
  expect(await page.locator('#storyContent').textContent()).toBe(original);
});

test('saved chapter cancels pending art and shows choices immediately', async ({ page }) => {
  await emit(page, [
    { type: 'chapter_update', current_chapter: 2, total_chapters: 3 },
    { type: 'choices', choices: [{ text: 'Old choice', id: 'old' }] },
  ]);
  await expect(page.locator('#chapterImageSkeleton')).toBeVisible();
  await emit(page, replay);
  const choices = page.locator('#choicesContainer button');
  expect.soft(await choices.count()).toBe(3);
  await page.clock.runFor(3499);
  expect.soft(await choices.count()).toBe(3);
  await page.clock.runFor(1);
  expect(await choices.count()).toBe(3);
  expect(await page.locator('#chapterImageSkeleton').isVisible()).toBe(false);
});

test('final progress update keeps the streamed ending and Memory Lane controls', async ({ page }) => {
  const progress = { type: 'chapter_update', current_chapter: 10, total_chapters: 10 };
  await emit(page, [
    progress, 'The ', 'end.', progress,
    { type: 'story_complete', state: { show_summary_button: true, stats: {
      total_lessons: 3, correct_lesson_answers: 2, completion_percentage: 67,
    } } },
  ]);
  await expect(page.locator('#storyContent')).toHaveText('The end.');
  await expect(page.locator('.summary-btn-memory')).toHaveCount(1);
});

test('control handler errors never print the envelope as prose', async ({ page }) => {
  await emit(page, ['Safe text', { type: 'story', content: null }]);
  expect((await page.locator('#storyContent').textContent())?.trim()).toBe('Safe text');
});

test('stream and replacement keep safe Markdown and paragraph interactions', async ({ page }) => {
  const prose = '"Look" **up**\n\n"Here" <script>bad()</script>';
  const paragraphs = page.locator('#storyContent p');
  for (const frames of [prose.split(/(?="Here")/), [{ type: 'replace_content', content: prose }]]) {
    await emit(page, frames);
    await expect(paragraphs.first()).toHaveClass(/drop-cap/);
    await expect(paragraphs.first()).toHaveText('"Look" up');
    await expect(paragraphs.last()).toHaveText('"Here"');
    await expect(page.locator('#storyContent strong')).toHaveText('up');
    await expect(page.locator('#storyContent script')).toHaveCount(0);
    await paragraphs.last().dispatchEvent('click');
    await expect(paragraphs.last()).toHaveClass(/active/);
  }
  await page.evaluate(() => { (window as any).marked = { parse() { throw Error('bad markdown'); } }; });
  await emit(page, [{ type: 'replace_content', content: '**plain**' }, ' text']);
  await expect(page.locator('#storyContent')).toHaveText('**plain** text');
});

test('fresh choices wait up to 3500 ms and late art still replaces the placeholder', async ({ page }) => {
  await emit(page, [
    { type: 'chapter_update', current_chapter: 2, total_chapters: 3 },
    'Fresh story.',
    { type: 'choices', choices: [{ id: 'next', text: 'Continue' }] },
    { type: 'hide_loader' },
  ]);
  const choices = page.locator('#choicesContainer button');
  await page.clock.runFor(3499);
  expect(await choices.count()).toBe(0);
  await page.clock.runFor(1);
  expect(await choices.count()).toBe(1);
  await expect(page.locator('#chapterImageSkeleton')).toBeVisible();
  await emit(page, [{
    type: 'chapter_image_update', chapter_number: 2,
    image_data: readFileSync('app/static/images/stories/clockwork_sky_city.jpg').toString('base64'),
  }]);
  await expect(page.locator('#chapterImageSkeleton')).toBeHidden();
  await expect(page.locator('#chapterImage')).toHaveAttribute('alt', 'Illustration for Chapter 2');
  expect(await choices.count()).toBe(1);
});
