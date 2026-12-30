import { describe, expect, it } from 'vitest';
import fr from '@/app/locales/fr';

describe('the French payment schedule editor', () => {
  it('heads the instalment column with the instalment, not the due date', () => {
    expect(fr.translation['offers.schedule.instalment']).toBe('Versement');
  });
});
