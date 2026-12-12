// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// An upload the server answers with status "ready" (no polling) must keep the
// IFC quantity warnings of that response, as the polled path does.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('@/features/bim/api', () => ({
  uploadCADFile: vi.fn(),
  uploadBIMData: vi.fn(),
  generateBIMPDFSheets: vi.fn(),
  fetchBIMModel: vi.fn(),
  deleteBIMModel: vi.fn(),
}));

import * as bimApi from '@/features/bim/api';
import { useBIMUploadStore } from '../useBIMUploadStore';

const upload = vi.mocked(bimApi.uploadCADFile);
const job = (id: string) => useBIMUploadStore.getState().jobs.get(id);

beforeEach(() => {
  vi.useFakeTimers();
  upload.mockReset();
});

afterEach(() => {
  useBIMUploadStore.setState({ jobs: new Map() });
  vi.useRealTimers();
});

describe('BIM upload dock, immediate ready', () => {
  it('keeps the quantity warnings of the upload response', async () => {
    const warnings = [{ set: 'Qto_WallBaseQuantities', quantity: 'NetVolume', reason: 'zero' }];
    upload.mockResolvedValue({
      model_id: 'm-1',
      status: 'ready',
      element_count: 12,
      quantity_warnings: warnings,
    } as never);
    const id = useBIMUploadStore.getState().startUpload({
      file: new File(['ISO'], 'house.ifc'),
      projectId: 'p-1',
      modelName: 'House',
      discipline: 'architecture',
      uploadType: 'cad',
    });
    await vi.advanceTimersByTimeAsync(100);

    expect(job(id)?.status).toBe('ready');
    expect(job(id)?.quantityWarnings).toEqual(warnings);
  });
});
