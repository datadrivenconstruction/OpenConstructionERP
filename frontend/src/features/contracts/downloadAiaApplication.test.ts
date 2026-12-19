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

import { downloadAiaApplication } from './api';

describe('downloadAiaApplication', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue({ ok: true, blob: async () => new Blob(['x']) });
    vi.stubGlobal('fetch', fetchMock);
  });

  it('asks for the document in the interface language', async () => {
    language.tag = 'de';
    await downloadAiaApplication('c-1', 'pdf', '3');
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      '/api/v1/contracts/progress-claims/c-1/aia-application/pdf?locale=de',
    );
  });

  it('sends no locale when the interface language cannot be read', async () => {
    language.tag = null;
    await downloadAiaApplication('c-1', 'xlsx');
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/contracts/progress-claims/c-1/aia-application/xlsx');
  });
});
