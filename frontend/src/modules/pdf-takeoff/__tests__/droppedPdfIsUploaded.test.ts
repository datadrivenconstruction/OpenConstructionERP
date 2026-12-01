// A PDF dropped on the Measurements tab stayed in one browser: its measurements
// never reached the server. With a project it is now stored as a takeoff
// document first, and a refused upload says the file stays local.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { uploadTakeoffPdf } from '../uploadTakeoffPdf';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'modules/pdf-takeoff/TakeoffViewerModule.tsx')),
) as string;
const viewer = readFileSync(join(srcRoot, 'modules/pdf-takeoff/TakeoffViewerModule.tsx'), 'utf8');
const start = viewer.indexOf('const handleFileUpload = useCallback(');
const handler = viewer.slice(start, viewer.indexOf('\n  }, [', start));

afterEach(() => vi.unstubAllGlobals());

describe('a PDF dropped on the Measurements tab', () => {
  it('is uploaded to the project before its id is set', () => {
    expect(start).toBeGreaterThan(-1);
    const uploaded = handler.indexOf('uploadTakeoffPdf(file, projectId)');
    expect(uploaded).toBeGreaterThan(-1);
    expect(handler.indexOf('setDocumentId(uploaded?.id ?? null)')).toBeGreaterThan(uploaded);
    expect(handler).toContain("t('takeoff_viewer.upload_kept_local'");
  });

  it('posts the file under the project', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 'doc-1', filename: 'a.pdf', pages: 1, size_bytes: 3 }), { status: 201 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const doc = await uploadTakeoffPdf(new File(['pdf'], 'a.pdf', { type: 'application/pdf' }), 'p 1');
    expect(doc.id).toBe('doc-1');
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/v1/takeoff/documents/upload/?project_id=p%201');
    expect((fetchMock.mock.calls[0]![1] as RequestInit).body).toBeInstanceOf(FormData);
  });

  it('surfaces the server reason when refused', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'This PDF is password-protected' }), { status: 400 }),
    ));
    await expect(uploadTakeoffPdf(new File(['x'], 'b.pdf'), 'p')).rejects.toThrow('This PDF is password-protected');
  });
});
