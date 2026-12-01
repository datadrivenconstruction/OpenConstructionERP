// The Bid day and Bid / no-bid buttons on a tender package must open a route
// App.tsx actually declares. They navigated to /tenders/:id/..., which no
// route matches, while the pages live under /tendering/:id/....
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, it, expect } from 'vitest';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'app/App.tsx')),
) as string;

const page = readFileSync(join(srcRoot, 'features/tendering/TenderingPage.tsx'), 'utf8');
const app = readFileSync(join(srcRoot, 'app/App.tsx'), 'utf8');

// The catch-all route is left out: it matches anything, including a bad link.
const routePatterns = [...app.matchAll(/<Route\s+path="([^"]+)"/g)]
  .map((m) => m[1] as string)
  .filter((path) => !path.includes('*'))
  .map((path) => new RegExp(`^${path.replace(/:[A-Za-z]+/g, '[^/]+')}$`));

describe('tender package bid buttons', () => {
  for (const testId of ['bid-day-open', 'bid-no-bid-open']) {
    it(`${testId} navigates to a declared route`, () => {
      const at = page.indexOf(`data-testid="${testId}"`);
      expect(at).toBeGreaterThan(-1);
      const before = page.slice(Math.max(0, at - 300), at);
      const target = [...before.matchAll(/navigate\(`([^`]+)`\)/g)].pop()?.[1];
      expect(target).toBeDefined();
      const sample = (target as string).replace(/\$\{[^}]+\}/g, 'pkg-1');
      expect(routePatterns.some((re) => re.test(sample))).toBe(true);
    });
  }
});
