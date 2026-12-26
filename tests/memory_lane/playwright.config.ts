import { defineConfig } from '@playwright/test';
import { resolve } from 'node:path';

const baseURL = 'http://127.0.0.1:8179';
const root = resolve(__dirname, '../..');

export default defineConfig({
  forbidOnly: Boolean(process.env.CI),
  expect: { timeout: 10_000 },
  projects: [
    { name: 'scoring', testMatch: 'scoring.spec.ts' },
    { name: 'preview', testMatch: 'preview.ts' },
  ],
  use: { baseURL, screenshot: 'only-on-failure' },
  reporter: process.env.CI
    ? [['list'], ['html', { outputFolder: resolve(root, 'playwright-report/memory-lane'), open: 'never' }]]
    : 'list',
  webServer: {
    cwd: root,
    command: '.venv/bin/python -m tests.memory_lane.server',
    url: `${baseURL}/select`,
    reuseExistingServer: false,
  },
});
