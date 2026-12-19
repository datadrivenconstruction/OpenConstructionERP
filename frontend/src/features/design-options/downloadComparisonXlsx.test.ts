import { describe, it, expect, vi, beforeEach } from 'vitest';

const language = vi.hoisted(() => ({ tag: 'de' as string | null }));

vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return {
    ...actual,
    activeLanguageTag: () => language.tag,
    getAuthToken: () => 'token',
    triggerDownload: vi.fn(),
  };
});

import { downloadComparisonXlsx } from './api';

describe('downloadComparisonXlsx', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue({ ok: true, blob: async () => new Blob(['x']) });
    vi.stubGlobal('fetch', fetchMock);
  });

  it('asks for the workbook in the interface language', async () => {
    language.tag = 'de';
    await downloadComparisonXlsx('s-1', 'a.xlsx');
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/sets\/s-1\/comparison\.xlsx\?locale=de$/);
  });

  it('sends no locale when the interface language cannot be read', async () => {
    language.tag = null;
    await downloadComparisonXlsx('s-1', 'a.xlsx');
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/comparison\.xlsx$/);
  });
});
