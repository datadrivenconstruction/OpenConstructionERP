/**
 * RFC 38 T15 (drawing to bid) against a running single-server build.
 *
 * Run: OE_TEST_BASE_URL=http://127.0.0.1:8000 OE_TEST_API_URL=http://127.0.0.1:8000 \
 *      npx playwright test --config=playwright.drawing-to-bid.config.ts --project=chromium
 *
 * The app must already be running (no webServer auto-start). CI starts it in
 * e2e-cross-os.yml and runs this right after the smoke sweep.
 */
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e/drawing-to-bid',
  testMatch: ['drawing-to-bid.spec.ts', 'first-run-walk.spec.ts'],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  reporter: [
    ['list'],
    ['json', { outputFile: 'qa-drawing-to-bid/results.json' }],
    ['./tests/e2e/reporters/project-coverage.ts'],
  ],
  outputDir: 'qa-drawing-to-bid/test-results',
  use: {
    baseURL: process.env.OE_TEST_BASE_URL ?? 'http://127.0.0.1:8000',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    ignoreHTTPSErrors: true,
    navigationTimeout: 30_000,
    actionTimeout: 15_000,
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'webkit', use: { ...devices['Desktop Safari'] } },
    // T17: the same path in Microsoft Edge, where the runner has it installed.
    { name: 'edge', use: { ...devices['Desktop Edge'], channel: 'msedge' } },
  ],
});
