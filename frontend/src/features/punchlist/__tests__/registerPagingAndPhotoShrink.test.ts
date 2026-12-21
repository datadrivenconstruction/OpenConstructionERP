import { afterEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<typeof import('@/shared/lib/api')>()), apiGet }));
const downscalePhoto = vi.fn();
vi.mock('@/shared/lib/offline/storageQuota', () => ({ downscalePhoto }));

const { fetchAllPunchItems, uploadPunchPhoto } = await import('../api');

afterEach(() => {
  vi.unstubAllGlobals();
  apiGet.mockReset();
  downscalePhoto.mockReset();
});

describe('punch register reads every page', () => {
  it('walks offsets until a short page and keeps the server total', async () => {
    const rows = (n: number, from: number) => Array.from({ length: n }, (_, i) => ({ id: `p${from + i}` }));
    apiGet
      .mockResolvedValueOnce({ items: rows(100, 0), total: 230, offset: 0, limit: 100 })
      .mockResolvedValueOnce({ items: rows(100, 100), total: 230, offset: 100, limit: 100 })
      .mockResolvedValueOnce({ items: rows(30, 200), total: 230, offset: 200, limit: 100 });

    const page = await fetchAllPunchItems('proj', { status: 'open' });

    expect(page.items).toHaveLength(230);
    expect(page.total).toBe(230);
    const urls = apiGet.mock.calls.map((c) => String(c[0]));
    expect(urls[2]).toContain('offset=200');
    expect(urls.every((u) => u.includes('status=open') && u.includes('limit=100'))).toBe(true);
  });
});

describe('punch photo upload', () => {
  function stubFetch(res: Response) {
    const f = vi.fn(async () => res);
    vi.stubGlobal('fetch', f);
    return f;
  }
  const sentFile = (f: ReturnType<typeof vi.fn>) =>
    ((f.mock.calls[0] as unknown as [string, RequestInit])[1].body as FormData).get('file') as File;

  it('shrinks a photo just taken in the app before it goes over the site connection', async () => {
    downscalePhoto.mockResolvedValue(new Blob(['small'], { type: 'image/jpeg' }));
    const f = stubFetch(new Response('{"id":"p1"}', { status: 201 }));
    await uploadPunchPhoto('p1', new File(['big-original'], 'IMG_1.HEIC', { type: 'image/heic' }), {
      captured_at: '2026-12-20T08:00:00Z',
    } as never);
    const sent = sentFile(f);
    expect(sent.name).toBe('IMG_1.jpg');
    expect(sent.size).toBe(5);
  });

  it('keeps a picked file untouched so its EXIF evidence survives', async () => {
    const f = stubFetch(new Response('{"id":"p1"}', { status: 201 }));
    await uploadPunchPhoto('p1', new File(['original'], 'a.jpg', { type: 'image/jpeg' }));
    expect(downscalePhoto).not.toHaveBeenCalled();
    expect(sentFile(f).name).toBe('a.jpg');
  });

  it('shows the server message when the photo is over the cap', async () => {
    stubFetch(new Response('{"detail":"Foto zu groß (max. 200 MB)."}', { status: 413 }));
    await expect(uploadPunchPhoto('p1', new File(['x'], 'a.jpg'))).rejects.toThrow('Foto zu groß (max. 200 MB).');
  });
});
