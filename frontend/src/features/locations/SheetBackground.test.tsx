// A sheet unmounted while its PDF is still opening must still release that PDF.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({ t: (k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? k }),
}));

let resolveDoc: (d: unknown) => void = () => {};
const closePdf = vi.fn();
vi.mock('@/shared/lib/pdfjs', () => ({
  openPdf: () => ({ promise: new Promise((r) => { resolveDoc = r; }) }),
  closePdf: (d: unknown) => closePdf(d),
}));

import { SheetBackground } from './SheetBackground';

beforeEach(() => {
  cleanup();
  closePdf.mockReset();
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, arrayBuffer: async () => new ArrayBuffer(4) }));
});

describe('SheetBackground', () => {
  it('closes a PDF that finishes opening after unmount', async () => {
    const { unmount } = render(<SheetBackground documentId="d1" page={1} onAspect={() => {}} />);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    unmount();
    const doc = { numPages: 1, getPage: vi.fn() };
    resolveDoc(doc);
    await new Promise((r) => setTimeout(r, 0));
    expect(doc.getPage).not.toHaveBeenCalled();
    expect(closePdf).toHaveBeenCalledWith(doc);
  });

  it('shows the fallback note when the download fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }));
    const { findByText } = render(<SheetBackground documentId="d1" page={1} onAspect={() => {}} />);
    expect(await findByText(/could not be shown/)).toBeTruthy();
  });
});
