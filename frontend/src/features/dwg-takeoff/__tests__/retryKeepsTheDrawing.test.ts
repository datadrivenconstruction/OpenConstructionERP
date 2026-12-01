// Retrying a failed conversion must not delete the drawing. Deleting a drawing
// removes every version and file it has, and the Retry button and the
// "converter installed" callback did that without asking. Only the Delete
// action, which goes through the confirmation dialog, may delete.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, it, expect } from 'vitest';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'features/dwg-takeoff/DwgTakeoffPage.tsx')),
) as string;
const page = readFileSync(join(srcRoot, 'features/dwg-takeoff/DwgTakeoffPage.tsx'), 'utf8');

function handlerBody(prop: string): string[] {
  const bodies: string[] = [];
  const opener = `${prop}={() => {`;
  for (let at = page.indexOf(opener); at !== -1; at = page.indexOf(opener, at + 1)) {
    const m = { index: at, 0: opener };
    let depth = 1;
    let i = (m.index ?? 0) + m[0].length;
    const start = i;
    while (depth > 0 && i < page.length) {
      if (page[i] === '{') depth += 1;
      if (page[i] === '}') depth -= 1;
      i += 1;
    }
    bodies.push(page.slice(start, i));
  }
  return bodies;
}

describe('DWG conversion retry', () => {
  for (const prop of ['onRetry', 'onConverted']) {
    it(`${prop} reopens the upload without deleting the drawing`, () => {
      const bodies = handlerBody(prop);
      expect(bodies.length).toBeGreaterThan(0);
      for (const body of bodies) {
        expect(body).not.toMatch(/deleteMutation|deleteDrawing/);
        expect(body).toContain('setShowUpload(true)');
      }
    });
  }
});
