// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Every entry point that sends a PDF, CAD or BIM file reports real progress
// through the shared upload code, not a timer that guesses.

import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'shared/lib/trackedUpload.ts')),
) as string;
const read = (rel: string) => readFileSync(join(srcRoot, rel), 'utf8');

describe('upload entry points', () => {
  it.each([
    ['documents hub', 'features/documents/DocumentsPage.tsx'],
    ['file manager (documents, BIM, DWG, photos)', 'features/file-manager/useFileUpload.ts'],
    ['CAD data explorer', 'features/cad-explorer/CadDataExplorerPage.tsx'],
    ['PDF takeoff', 'modules/pdf-takeoff/uploadTakeoffPdf.ts'],
  ])('%s uses trackedUpload and no timer-driven progress', (_name, rel) => {
    const code = read(rel);
    expect(code).toContain('trackedUpload');
    expect(code).not.toMatch(/estimatedMs|estimatedSec|Simulate progress/);
  });

  it('the documents hub and file manager send large files in resumable chunks', () => {
    expect(read('features/documents/DocumentsPage.tsx')).toContain('resumable:');
    expect(read('features/file-manager/useFileUpload.ts')).toContain('resumable:');
  });

  it('BIM and DWG uploads record bytes, speed and time left in their stores', () => {
    for (const rel of ['stores/useBIMUploadStore.ts', 'stores/useDwgUploadStore.ts']) {
      const code = read(rel);
      expect(code).toContain('speedBps: d.speedBps');
      expect(code).toContain('etaS: d.etaS');
    }
    expect(read('shared/ui/ConversionStages.tsx')).toContain('uploadDetail');
  });

  it('the queue panel and header menu render tracked tasks with the shared card', () => {
    expect(read('app/layout/FloatingQueuePanel.tsx')).toContain('QueueTaskProgress');
    expect(read('app/layout/Header.tsx')).toContain('QueueTaskProgress');
  });
});
