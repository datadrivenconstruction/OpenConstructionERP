// Removing a takeoff document from the list deleted the PDF and its
// measurements on the server in one click, and a refused delete was swallowed
// while the document vanished from the list until the next reload. A server
// document must now be confirmed first, and it leaves the list only once the
// server has deleted it; a failure is shown.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, it, expect } from 'vitest';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'features/takeoff/TakeoffPage.tsx')),
) as string;
const page = readFileSync(join(srcRoot, 'features/takeoff/TakeoffPage.tsx'), 'utf8');

const start = page.indexOf('const handleRemoveDocument = useCallback(');
const handler = page.slice(start, page.indexOf('\n  );\n', start));

describe('removing a takeoff document', () => {
  it('asks before the server delete', () => {
    expect(start).toBeGreaterThan(-1);
    const asked = handler.indexOf('await confirm(');
    const deleted = handler.indexOf('takeoffApi.deleteDocument(');
    expect(asked).toBeGreaterThan(-1);
    expect(deleted).toBeGreaterThan(asked);
  });

  it('drops the document only after the server delete succeeded', () => {
    const deleted = handler.indexOf('takeoffApi.deleteDocument(');
    const dropped = handler.lastIndexOf('dropDocumentLocally(docId)');
    expect(dropped).toBeGreaterThan(deleted);
  });

  it('shows a failed delete instead of ignoring it', () => {
    expect(handler).not.toMatch(/\.catch\(\(\) => \{\s*\/\*/);
    expect(handler).toMatch(/type: 'error'/);
  });

  it('renders the confirmation dialog', () => {
    expect(page).toContain('<ConfirmDialog {...confirmProps} />');
  });
});
