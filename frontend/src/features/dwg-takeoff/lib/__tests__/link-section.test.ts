import { beforeEach, describe, expect, it } from 'vitest';
import { defaultSection, rememberSection, rememberedSection } from '../link-section';

describe('link section', () => {
  beforeEach(() => localStorage.clear());

  it('defaults to none when nothing was used yet', () => {
    expect(defaultSection([{ id: 's1' }], rememberedSection('b1'))).toBe('');
  });

  it('preselects the section last used on this BOQ', () => {
    rememberSection('b1', 's2');
    expect(defaultSection([{ id: 's1' }, { id: 's2' }], rememberedSection('b1'))).toBe('s2');
    expect(rememberedSection('b2')).toBe('');
  });

  it('falls back to none when the remembered section is gone', () => {
    rememberSection('b1', 'gone');
    expect(defaultSection([{ id: 's1' }], rememberedSection('b1'))).toBe('');
  });

  it('forgets the choice when top level is picked', () => {
    rememberSection('b1', 's1');
    rememberSection('b1', '');
    expect(rememberedSection('b1')).toBe('');
  });
});
