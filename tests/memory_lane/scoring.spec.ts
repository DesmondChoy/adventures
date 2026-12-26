import { expect, test } from '@playwright/test';
import saved from './chapter_10.json';
import { openChapterTen } from './openChapter';

const cases = [
  { correct: 0, percentage: 0, answers: ['Sirius', 'It makes its own light', 'Venus'] },
  { correct: 1, percentage: 33, answers: ['Sirius', 'It reflects sunlight', 'Venus'] },
  { correct: 2, percentage: 67, answers: undefined }, // Use the saved responses as-is.
  { correct: 3, percentage: 100, answers: ['The Sun', 'It reflects sunlight', 'Mars'] },
];

for (const { correct, percentage, answers } of cases) {
  test(`Memory Lane preserves ${correct}/3 correct (${percentage}%)`, async ({ page }) => {
    const { id, button } = await openChapterTen(page, answers);
    const before = await page.request.get(`/fixtures/${id}`);
    expect(await before.json()).toEqual({
      complete: false, chapters: saved.planned_chapter_types,
      recaps: saved.chapter_summaries, modelCalls: 0,
    });
    await expect(page.locator('.journey-stats p')).toHaveText([
      'Total Lessons: 3', `Correct Answers: ${correct}`, `Success Rate: ${percentage}%`,
    ]);

    const summary = page.waitForResponse(response =>
      response.url().includes(`/adventure/api/adventure-summary?state_id=${id}`),
    );
    await button.click();
    await expect(page).toHaveURL(`/adventure/summary?state_id=${id}`);
    const response = await summary;
    expect(response.status()).toBe(200);
    const payload = await response.json();
    expect(payload.statistics).toMatchObject({
      chaptersCompleted: 10, questionsAnswered: 3, correctAnswers: correct,
    });
    const after = await page.request.get(`/fixtures/${id}`);
    const stored = await after.json();
    expect(stored).toEqual({
      complete: true, chapters: [...saved.planned_chapter_types, 'summary'],
      recaps: [...saved.chapter_summaries, expect.stringContaining('the first passenger off the sky ferry')],
      modelCalls: 0,
    });

    const stats = page.locator('.glass-card');
    await expect(stats.filter({ hasText: 'Chapters Completed' }).locator('p'))
      .toHaveText(['Chapters Completed', '10']);
    await expect(stats.filter({ hasText: 'Questions Answered' }).locator('p'))
      .toHaveText(['Questions Answered', '3']);

    expect(payload.educationalQuestions).toHaveLength(3);
    const cards = page.locator('.educational-card');
    await expect(cards).toHaveCount(3);
    await expect(page.locator('.educational-card.correct')).toHaveCount(correct);
    for (const [i, lesson] of saved.lesson_questions.entries()) {
      const answer = answers?.[i] ?? lesson.chosen_answer;
      const right = answer === lesson.correct_answer;
      expect(payload.educationalQuestions[i]).toMatchObject({
        question: lesson.question, userAnswer: answer, isCorrect: right,
      });
      const card = cards.nth(i);
      await expect(card).toHaveClass(right ? /\bcorrect\b/ : /\bincorrect\b/);
      await expect(card).toContainText(lesson.question);
      await expect(card).toContainText(`Your answer: ${answer}`);
      if (!right) await expect(card).toContainText(`Correct answer: ${lesson.correct_answer}`);
    }

    const chapters = page.locator('.chapter-card');
    await expect(chapters).toHaveCount(10);
    expect(payload.chapterSummaries).toHaveLength(10);
    for (const [i, chapter] of payload.chapterSummaries.entries()) {
      const card = chapters.nth(i);
      expect(chapter.number).toBe(i + 1);
      expect(chapter.chapterType).toBe(saved.planned_chapter_types[i]);
      expect(chapter.title).toBe(saved.summary_chapter_titles[i] ?? 'The Last Ferry Home');
      expect(chapter.summary).toBe(stored.recaps[i]);
      await expect(card.locator('h3')).toHaveText(chapter.title);
      await card.getByRole('button', { name: 'Expand chapter' }).click();
      await expect(card.getByText(chapter.summary, { exact: true }).first()).toBeVisible();
    }
  });
}

test('an unfinished checkpoint prompts the player to finish', async ({ page }) => {
  const checkpoint = await page.request.post('/fixtures');
  await expect(checkpoint).toBeOK();
  const { id } = await checkpoint.json();
  await page.route(url => url.hostname !== '127.0.0.1', route => route.abort());
  await page.addInitScript(() => localStorage.setItem('summary_access_token', 'test-token'));
  await page.goto(`/adventure/summary?state_id=${id}`);
  await expect(page.getByText(/Please finish all chapters/)).toBeVisible();
  await expect(page.locator('.educational-card, .chapter-card')).toHaveCount(0);
});

for (const scenario of ['missing explanation', 'no answers']) {
  test(`Memory Lane displays recorded results with ${scenario}`, async ({ page }) => {
    const noAnswers = scenario === 'no answers';
    const imported = await page.request.post('/adventure/api/store-adventure-state', {
      headers: { Authorization: 'Bearer test-token' },
      data: {
        ...saved,
        lesson_questions: noAnswers ? [] : [
          { ...saved.lesson_questions[0], explanation: null },
          ...saved.lesson_questions.slice(1),
        ],
        chapters: saved.chapters.map(chapter => noAnswers && chapter.chapter_type === 'lesson'
          ? { ...chapter, response: null } : chapter),
      },
    });
    await expect(imported).toBeOK();
    const { state_id } = await imported.json();
    await page.route(url => url.hostname !== '127.0.0.1', route => route.abort());
    await page.addInitScript(() => localStorage.setItem('summary_access_token', 'test-token'));
    await page.goto(`/adventure/summary?state_id=${state_id}`);
    await expect(page.locator('.chapter-card')).toHaveCount(10);
    await expect(page.locator('.glass-card').filter({ hasText: 'Questions Answered' }).locator('p'))
      .toHaveText(['Questions Answered', noAnswers ? '0' : '3']);
    await expect(page.locator('.educational-card')).toHaveCount(noAnswers ? 0 : 3);
    await expect(page.locator('.educational-card.correct')).toHaveCount(noAnswers ? 0 : 2);
    if (!noAnswers) {
      const first = page.locator('.educational-card').first();
      await expect(first).toContainText('Your answer: The Sun');
      await first.getByRole('button', { name: 'Show explanation' }).click();
      await expect(first.getByText(saved.lesson_questions[0].explanation)).toBeVisible();
    }
    await expect(page.locator('body')).not.toContainText(/NaN|Infinity|No answer recorded/);
  });
}
