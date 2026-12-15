// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Worked example: a 2 MB PDF on a slow server. Bytes are reported, then the task
// moves to "processing" instead of sitting at a fake percent, a repeat of the
// same file is refused, and a 503 is retried.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DuplicateUploadError, trackedUpload } from '../trackedUpload';
import { createRateTracker } from '../uploadWithProgress';
import { useUploadQueueStore } from '@/stores/useUploadQueueStore';
import { FakeXhr, resetFakeXhr } from './fakeXhr';

const file = () => new File(['x'.repeat(10)], 'plan.pdf', { type: 'application/pdf' });

beforeEach(() => {
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
  useUploadQueueStore.setState({ tasks: [] });
});
afterEach(() => vi.unstubAllGlobals());

describe('trackedUpload', () => {
  it('goes uploading, then processing, then completed', async () => {
    resetFakeXhr({ status: 201, body: { id: 'd1' }, hold: true });
    const run = trackedUpload({ file: file(), url: '/api/x', stage: 'parse' });
    const task = () => useUploadQueueStore.getState().tasks[0]!;
    expect(task().phase).toBe('processing');
    expect(task().bytesTotal).toBe(1000);
    expect(task().stage).toBe('parse');
    expect(task().processingStartedAt).toBeTypeOf('number');
    FakeXhr.release!();
    const { response } = await run;
    expect(response.status).toBe(201);
    expect(task().status).toBe('completed');
    expect(task().phase).toBeUndefined();
  });

  it('refuses the same file while one is active', async () => {
    resetFakeXhr({ status: 201, body: {}, hold: true });
    const first = trackedUpload({ file: file(), url: '/api/x' });
    await expect(trackedUpload({ file: file(), url: '/api/x' })).rejects.toBeInstanceOf(DuplicateUploadError);
    FakeXhr.release!();
    await first;
    // once finished, the same file may be uploaded again
    resetFakeXhr({ status: 201, body: {} });
    await expect(trackedUpload({ file: file(), url: '/api/x' })).resolves.toBeTruthy();
  });

  it('keeps the server reason and offers a retry when refused', async () => {
    resetFakeXhr({ status: 400, body: { detail: 'This PDF is password-protected' } });
    const { response } = await trackedUpload({ file: file(), url: '/api/x' });
    expect(response.status).toBe(400);
    const task = useUploadQueueStore.getState().tasks[0]!;
    expect(task.status).toBe('error');
    expect(task.error).toBe('This PDF is password-protected');
    expect(task.retry).toBeTypeOf('function');
  });

  it('resends after a 503 and succeeds', async () => {
    let calls = 0;
    class Flaky extends FakeXhr {
      override send(body: unknown) {
        calls += 1;
        FakeXhr.script = calls === 1 ? { status: 503, body: {} } : { status: 201, body: { id: 'd2' } };
        super.send(body);
      }
    }
    vi.stubGlobal('XMLHttpRequest', Flaky);
    const { response } = await trackedUpload({ file: file(), url: '/api/x', retryDelaysMs: [1, 1] });
    expect(calls).toBe(2);
    expect(response.status).toBe(201);
    expect(useUploadQueueStore.getState().tasks[0]!.status).toBe('completed');
  });

  it('gives up after the retries and reports the last 503', async () => {
    resetFakeXhr({ status: 503, body: { detail: 'busy' } });
    const { response } = await trackedUpload({ file: file(), url: '/api/x', retryDelaysMs: [1] });
    expect(response.status).toBe(503);
    expect(useUploadQueueStore.getState().tasks[0]!.status).toBe('error');
  });
});

describe('createRateTracker', () => {
  it('reports speed and time left from a rolling window', () => {
    let now = 0;
    const rate = createRateTracker(() => now);
    expect(rate(0, 1000).speedBps).toBeNull();
    now = 1000;
    const d = rate(500, 1000);
    expect(d.speedBps).toBe(500);
    expect(d.etaS).toBe(1);
    expect(d.percent).toBe(50);
  });
});
