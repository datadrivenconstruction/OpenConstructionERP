import { describe, expect, it, vi } from 'vitest';

vi.mock('@/shared/lib/formatters', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/shared/lib/formatters')>()),
  getIntlLocale: () => 'de-DE',
}));

import { rotatedWeekdays } from '../FieldReportsPage';

describe('field report calendar weekday headers', () => {
  it('are named by the active locale, starting on the chosen day', () => {
    const days = rotatedWeekdays(1);
    expect(days.map((d) => d.key)).toEqual(['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']);
    expect(days.map((d) => d.label.replace('.', ''))).toEqual(['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']);
  });
});
