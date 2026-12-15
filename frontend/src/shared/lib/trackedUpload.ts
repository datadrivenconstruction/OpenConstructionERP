// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

/**
 * Upload one file with real byte progress and record it in the global queue.
 *
 * The queue task moves through two honest phases: `uploading` (bytes, speed,
 * time left, Cancel) and `processing` (the server works on the file; no
 * percent is invented). The task lives in `useUploadQueueStore`, so it keeps
 * showing after the user navigates away, and a second upload of the same file
 * is refused while the first is active.
 */

import { useAuthStore } from '@/stores/useAuthStore';
import { useUploadQueueStore, type QueueTask, type TaskType } from '@/stores/useUploadQueueStore';
import { createRateTracker, postWithUploadProgress } from '@/shared/lib/uploadWithProgress';
import { RESUMABLE_THRESHOLD_BYTES, uploadResumable } from '@/features/file-manager/resumableUpload';
import { uuid } from '@/shared/lib/browser';

export class DuplicateUploadError extends Error {
  constructor(public readonly filename: string) {
    super(`${filename} is already uploading`);
    this.name = 'DuplicateUploadError';
  }
}

export interface TrackedUploadOptions {
  file: File;
  url: string;
  type?: TaskType;
  /** Multipart field name; the ingest endpoints all read `file`. */
  field?: string;
  /** Named server stage shown once the bytes are sent (e.g. `parse`). */
  stage?: string;
  /** Where the finished task links to. */
  resultUrl?: string;
  /** Text for the card when the upload and processing succeed. */
  doneMessage?: string;
  /** Large files of at least the resumable threshold go in chunks to the document store. */
  resumable?: { projectId: string; category: string };
  /** Waits (ms) before each automatic retry after a network error, 502, 503 or 504. */
  retryDelaysMs?: readonly number[];
  /** Turns a failed response body into the message shown on the card; return null for the default. */
  describeError?: (body: unknown, taskId: string) => string | null;
  /** Runs once, after a successful response, before the task is marked done. */
  onSuccess?: (response: Response) => void | Partial<QueueTask> | Promise<void | Partial<QueueTask>>;
}

export interface TrackedUploadResult {
  response: Response;
  taskId: string;
}

async function errorDetail(
  response: Response,
  fallback: string,
  taskId: string,
  describe?: TrackedUploadOptions['describeError'],
): Promise<string> {
  try {
    const raw = (await response.clone().json()) as unknown;
    const custom = describe?.(raw, taskId);
    if (custom) return custom;
    const body = raw as { detail?: unknown };
    if (typeof body?.detail === 'string' && body.detail) return body.detail;
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: unknown };
      if (typeof first?.msg === 'string') return first.msg;
    }
  } catch {
    // non-JSON body: keep the fallback
  }
  return response.statusText || fallback;
}

const DEFAULT_RETRY_DELAYS_MS = [1000, 3000, 8000] as const;
const RETRYABLE_STATUS = new Set([502, 503, 504]);

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException('Aborted', 'AbortError'));
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer);
        reject(new DOMException('Aborted', 'AbortError'));
      },
      { once: true },
    );
  });
}

export function uploadFingerprint(type: TaskType, file: File): string {
  return `${type}:${file.name}:${file.size}`;
}

/**
 * Start the upload. Resolves with the server response once it arrived (also
 * for an HTTP error, so the caller keeps its own error path); rejects with
 * `DuplicateUploadError` when the same file is already active, with an
 * `AbortError` when the user cancels, and with the network error otherwise.
 */
export async function trackedUpload(options: TrackedUploadOptions): Promise<TrackedUploadResult> {
  const { file, url, field = 'file', stage = 'process', type = 'file_upload' } = options;
  const store = useUploadQueueStore;
  const fingerprint = uploadFingerprint(type, file);
  if (store.getState().findActive(fingerprint)) throw new DuplicateUploadError(file.name);

  const taskId = uuid();
  const controller = new AbortController();
  const update = (u: Partial<QueueTask>) => store.getState().updateTask(taskId, u);

  store.getState().addTask({
    id: taskId,
    type,
    filename: file.name,
    status: 'processing',
    progress: 0,
    phase: 'uploading',
    bytesLoaded: 0,
    bytesTotal: file.size,
    speedBps: null,
    etaS: null,
    stage,
    fingerprint,
    resultUrl: options.resultUrl,
    cancel: () => controller.abort(),
  });

  const fail = (message: string) =>
    update({
      status: 'error',
      error: message,
      completedAt: Date.now(),
      cancel: undefined,
      retry: () => {
        store.getState().removeTask(taskId);
        void trackedUpload(options).catch(() => undefined);
      },
    });

  const form = new FormData();
  form.append(field, file);
  const headers: Record<string, string> = { 'X-DDC-Client': 'OE/1.0' };
  const token = useAuthStore.getState().accessToken;
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const toProcessing = (): Partial<QueueTask> => ({
    phase: 'processing',
    processingStartedAt: Date.now(),
    cancel: undefined,
    retrying: undefined,
  });

  let response: Response;
  try {
    if (options.resumable && file.size >= RESUMABLE_THRESHOLD_BYTES) {
      // Chunked path: each chunk retries with backoff, and only gaps are resent.
      const rate = createRateTracker();
      const result = await uploadResumable(file, {
        projectId: options.resumable.projectId,
        category: options.resumable.category,
        signal: controller.signal,
        onProgress: (percent) => {
          const d = rate(Math.round((percent / 100) * file.size), file.size);
          update({
            bytesLoaded: d.loaded,
            bytesTotal: d.total,
            speedBps: d.speedBps,
            etaS: d.etaS,
            progress: percent,
            ...(percent >= 99 ? toProcessing() : {}),
          });
        },
      });
      response = new Response(
        JSON.stringify({ document_id: result.documentId, filename: result.filename, size_bytes: result.fileSize }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      );
    } else {
      const delays = options.retryDelaysMs ?? DEFAULT_RETRY_DELAYS_MS;
      for (let attempt = 0; ; attempt += 1) {
        let failure: unknown = null;
        try {
          response = await postWithUploadProgress(
            url,
            headers,
            form,
            () => undefined,
            controller.signal,
            (d) => {
              update({
                bytesLoaded: d.loaded,
                bytesTotal: d.total,
                speedBps: d.speedBps,
                etaS: d.etaS,
                progress: d.percent,
                ...(d.loaded >= d.total ? toProcessing() : {}),
              });
            },
          );
          if (!RETRYABLE_STATUS.has(response.status) || attempt >= delays.length) break;
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') throw err;
          if (attempt >= delays.length) throw err;
          failure = err;
        }
        // A server that is briefly overloaded or a dropped connection: send again.
        update({
          phase: 'uploading',
          cancel: () => controller.abort(),
          retrying: { attempt: attempt + 1, max: delays.length, reason: failure ? 'network' : 'busy' },
        });
        await wait(delays[attempt]!, controller.signal);
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      store.getState().removeTask(taskId);
      throw err;
    }
    fail(err instanceof Error ? err.message : 'Upload failed');
    throw err;
  }

  if (!response.ok) {
    fail(await errorDetail(response, file.name, taskId, options.describeError));
    return { response, taskId };
  }
  const extra = await options.onSuccess?.(response);
  update({
    status: 'completed',
    progress: 100,
    phase: undefined,
    cancel: undefined,
    message: options.doneMessage,
    completedAt: Date.now(),
    ...(extra ?? {}),
  });
  return { response, taskId };
}
