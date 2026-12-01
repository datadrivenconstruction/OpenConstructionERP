/**
 * A blocked upload: the 422 is read into the refused name, the fields at fault and a
 * suggested name, and the notice offers that name as a one-click retry.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      const fallback = (opts?.defaultValue as string | undefined) ?? key;
      return fallback.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
        opts && opts[name] !== undefined ? String(opts[name]) : `{{${name}}}`,
      );
    },
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

import { failingFields, namingRefusalFrom, renamedFile } from './naming';
import { NamingRefusalNotice } from './NamingRefusalNotice';
import { NamingParts } from './CDENamingCard';

const BODY = {
  detail: {
    code: 'naming_mask_invalid',
    message: "File name 'prj1-a-1.pdf' does not match the naming mask",
    filename: 'prj1-a-1.pdf',
    suggestion: 'PRJ1-A-0001.pdf',
    violations: [
      { code: 'numbering_value_case', field: 'project' },
      { code: 'numbering_value_length', field: 'number' },
      { code: 'numbering_value_case', field: 'project' },
    ],
    parts: [
      { code: 'project', value: 'prj1', required: true, ok: false, issue: 'case', expected: 'PRJ1' },
      { code: 'discipline', value: 'A', required: true, ok: true, issue: null, expected: null },
    ],
  },
};

afterEach(cleanup);

describe('naming refusal', () => {
  it('reads only the naming 422', () => {
    const r = namingRefusalFrom(BODY);
    expect(r?.suggestion).toBe('PRJ1-A-0001.pdf');
    expect(failingFields(r!)).toEqual(['project', 'number']);
    expect(namingRefusalFrom({ detail: 'Not found' })).toBeNull();
    expect(namingRefusalFrom({ detail: { code: 'other' } })).toBeNull();
    expect(namingRefusalFrom(null)).toBeNull();
  });

  it('renames the same bytes', async () => {
    const file = new File(['abc'], 'x.pdf', { type: 'application/pdf' });
    const next = renamedFile(file, 'PRJ1-A-0001.pdf');
    expect(next.name).toBe('PRJ1-A-0001.pdf');
    expect(next.type).toBe('application/pdf');
    expect(next.size).toBe(3);
  });

  it('offers the suggestion as a one-click retry', () => {
    const onUse = vi.fn();
    render(<NamingRefusalNotice refusal={namingRefusalFrom(BODY)!} onUseSuggestion={onUse} />);
    expect(screen.getByRole('alert').textContent).toContain('prj1-a-1.pdf');
    expect(screen.getByRole('alert').textContent).toContain('project, number');
    fireEvent.click(screen.getByTestId('naming-use-suggestion'));
    expect(onUse).toHaveBeenCalledWith('PRJ1-A-0001.pdf');
  });

  it('says so when no name can be suggested', () => {
    const body = { detail: { ...BODY.detail, suggestion: null } };
    render(<NamingRefusalNotice refusal={namingRefusalFrom(body)!} onUseSuggestion={vi.fn()} />);
    expect(screen.queryByTestId('naming-use-suggestion')).toBeNull();
  });

  it('marks each field of a tested name', () => {
    render(<NamingParts check={{ valid: false, configured: true, filename: 'x', violations: [], parts: BODY.detail.parts }} />);
    const chips = screen.getByTestId('naming-parts').children;
    expect(chips[0]?.getAttribute('data-ok')).toBe('false');
    expect(chips[1]?.getAttribute('data-ok')).toBe('true');
  });
});
