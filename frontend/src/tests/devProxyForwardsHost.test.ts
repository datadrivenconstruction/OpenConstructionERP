import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect } from 'vitest';

// The backend builds the map style's absolute URLs from X-Forwarded-Host. The
// dev proxy rewrites Host (changeOrigin), so without xfwd the sprite/glyph/tile
// requests would point at the backend port and be CORS-blocked.
describe('vite dev proxy', () => {
  it('forwards the original host to the backend', () => {
    const cfg = readFileSync(resolve(__dirname, '../../vite.config.ts'), 'utf8');
    const apiBlock = cfg.slice(cfg.indexOf("'/api': {"));
    expect(apiBlock.slice(0, apiBlock.indexOf('timeout') > 0 ? apiBlock.indexOf('timeout') : 3000)).toMatch(/xfwd:\s*true/);
  });
});
