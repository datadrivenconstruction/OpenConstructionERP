import { defineConfig, devices } from '@playwright/test';

/**
 * Design geometry benchmark (not part of any CI suite; the shared configs never reach `bench/`).
 * Run through `py scripts/design_geometry_bench.py run`, which sets BENCH_FIXTURES and BENCH_OUT.
 * One worker: parallel specs would distort every timing in it.
 */
export default defineConfig({
  testDir: './bench',
  testMatch: /.*\.bench\.ts$/,
  grep: /@bench/,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 300_000,
  reporter: [['list']],
  use: {
    baseURL: process.env.OE_TEST_BASE_URL ?? 'http://localhost:5173',
    ...devices['Desktop Chrome'],
    viewport: { width: 1280, height: 800 },
    channel: process.env.BENCH_CHANNEL || undefined, // e.g. BENCH_CHANNEL=chrome when the bundled chromium is not installed
    launchOptions: { args: ['--enable-precise-memory-info', '--js-flags=--expose-gc'] },
  },
});
