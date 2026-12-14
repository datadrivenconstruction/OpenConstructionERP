import { trackedUpload } from '@/shared/lib/trackedUpload';

export interface UploadedTakeoffDocument {
  id: string;
  filename: string;
  pages: number;
  size_bytes: number;
}

/**
 * Store a PDF as a takeoff document of the project, so its measurements sync.
 *
 * Goes through the tracked upload: real byte progress while sending, then the
 * named "reading pages" stage while the server parses, visible in the queue
 * panel and over the viewer. Rejects with the server's reason when refused.
 */
export async function uploadTakeoffPdf(file: File, projectId: string): Promise<UploadedTakeoffDocument> {
  const { response } = await trackedUpload({
    file,
    url: `/api/v1/takeoff/documents/upload/?project_id=${encodeURIComponent(projectId)}`,
    stage: 'parse',
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body?.detail === 'string' && body.detail) detail = body.detail;
    } catch {
      // non-JSON body: keep statusText
    }
    throw new Error(detail || `Upload failed (${response.status})`);
  }
  return (await response.json()) as UploadedTakeoffDocument;
}
