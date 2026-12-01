import { useAuthStore } from '../../stores/useAuthStore';

export interface UploadedTakeoffDocument {
  id: string;
  filename: string;
  pages: number;
  size_bytes: number;
}

/** Store a PDF as a takeoff document of the project, so its measurements sync. */
export async function uploadTakeoffPdf(file: File, projectId: string): Promise<UploadedTakeoffDocument> {
  const formData = new FormData();
  formData.append('file', file);
  const token = useAuthStore.getState().accessToken;
  const headers: HeadersInit = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const response = await fetch(
    `/api/v1/takeoff/documents/upload/?project_id=${encodeURIComponent(projectId)}`,
    { method: 'POST', headers, body: formData },
  );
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
