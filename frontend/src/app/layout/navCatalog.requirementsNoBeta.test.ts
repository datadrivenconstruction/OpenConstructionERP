import { describe, expect, it } from 'vitest';
import { navGroups } from './navCatalog';

describe('graduated module menu entry', () => {
  it('/requirements/matrix carries no BETA badge', () => {
    const item = navGroups.flatMap((g) => g.items).find((i) => i.to === '/requirements/matrix');
    expect(item).toBeDefined();
    expect(item?.badge).toBeUndefined();
  });
});
