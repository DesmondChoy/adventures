import { expect, type Page } from '@playwright/test';
import { installFakeSupabase } from '../playwright/helpers';
import saved from './chapter_10.json';

export async function openChapterTen(page: Page, answers?: string[]) {
  // Playwright checks the last matching route first. Serve the reader's scripts locally.
  await page.route(url => url.hostname !== '127.0.0.1', route => route.abort());
  await page.route('**/marked/marked.min.js', route =>
    route.fulfill({ path: 'node_modules/marked/lib/marked.umd.js' }),
  );
  await page.route('**/dompurify@*/dist/purify.min.js', route =>
    route.fulfill({ path: 'node_modules/dompurify/dist/purify.min.js' }),
  );
  await installFakeSupabase(page, false);
  await page.route('**/api/feedback/check**', route =>
    route.fulfill({ json: { has_given_feedback: true } }),
  );
  await page.addInitScript(({ story_category, lesson_topic }) => {
    sessionStorage.setItem('resume_story_category', story_category);
    sessionStorage.setItem('resume_lesson_topic', lesson_topic);
  }, saved.metadata);

  const response = await page.request.post('/fixtures', { data: answers });
  await expect(response).toBeOK();
  const { id } = await response.json();
  await page.goto(`/select?resume_adventure_id=${id}`);
  await expect(page.locator('#current-chapter')).toHaveText('10');
  const ending = saved.chapters[9].content.replace(/[“”]/g, '"');
  await expect(page.locator('#storyContent')).toHaveText(ending);
  await expect(page.locator('#chapterImage')).toHaveAttribute('alt', 'Illustration for Chapter 10');
  const button = page.getByRole('button', { name: /Take a Trip Down Memory Lane/ });
  await expect(button).toBeVisible();
  return { id, button };
}
