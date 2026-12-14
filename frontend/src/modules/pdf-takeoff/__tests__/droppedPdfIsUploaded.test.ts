// A PDF dropped on the Measurements tab stayed in one browser: its measurements
// never reached the server. With a project it is now stored as a takeoff
// document first, and a refused upload says the file stays local.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { uploadTakeoffPdf } from '../uploadTakeoffPdf';
import { FakeXhr, resetFakeXhr } from '@/shared/lib/__tests__/fakeXhr';
import { useUploadQueueStore } from '@/stores/useUploadQueueStore';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'modules/pdf-takeoff/TakeoffViewerModule.tsx')),
) as string;
const viewer = readFileSync(join(srcRoot, 'modules/pdf-takeoff/TakeoffViewerModule.tsx'), 'utf8');
const start = viewer.indexOf('const handleFileUpload = useCallback(');
const handler = viewer.slice(start, viewer.indexOf('\n  }, [', start));

afterEach(() => {
  vi.unstubAllGlobals();
  useUploadQueueStore.setState({ tasks: [] });
});

describe('a PDF dropped on the Measurements tab', () => {
  it('is uploaded to the project before its id is set', () => {
    expect(start).toBeGreaterThan(-1);
    const uploaded = handler.indexOf('uploadTakeoffPdf(file, projectId)');
    expect(uploaded).toBeGreaterThan(-1);
    expect(handler.indexOf('setDocumentId(uploaded?.id ?? null)')).toBeGreaterThan(uploaded);
    expect(handler).toContain("t('takeoff_viewer.upload_kept_local'");
  });

  it('posts the file under the project', async () => {
    resetFakeXhr({ status: 201, body: { id: 'doc-1', filename: 'a.pdf', pages: 1, size_bytes: 3 } });
    vi.stubGlobal('XMLHttpRequest', FakeXhr);
    const doc = await uploadTakeoffPdf(new File(['pdf'], 'a.pdf', { type: 'application/pdf' }), 'p 1');
    expect(doc.id).toBe('doc-1');
    expect(FakeXhr.last!.url).toBe('/api/v1/takeoff/documents/upload/?project_id=p%201');
    expect(FakeXhr.last!.sent).toBeInstanceOf(FormData);
  });

  it('surfaces the server reason when refused', async () => {
    resetFakeXhr({ status: 400, body: { detail: 'This PDF is password-protected' } });
    vi.stubGlobal('XMLHttpRequest', FakeXhr);
    await expect(uploadTakeoffPdf(new File(['x'], 'b.pdf'), 'p')).rejects.toThrow('This PDF is password-protected');
  });
});
