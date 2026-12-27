import { downloadWithAuth, extractErrorMessageFromBody, getAuthToken } from '@/shared/lib/api';
import { isTauri, openInNewTab } from '@/shared/lib/desktop';

/** What a browser tab can show safely. XML opens as plain text, so markup inside a supplier's file never runs. */
export function viewableType(mime: string, filename: string): string | null {
  const type = (mime.split(';')[0] ?? '').trim().toLowerCase();
  const ext = filename.toLowerCase().split('.').pop() ?? '';
  if (type === 'application/pdf' || ext === 'pdf') return 'application/pdf';
  if (['image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(type)) return type;
  if (type === 'application/xml' || type === 'text/xml' || ext === 'xml') return 'text/plain;charset=utf-8';
  return null;
}

/**
 * Open a stored document in a new tab; a type the browser cannot show, and the
 * desktop shell (which has no tabs), get a download instead.
 *
 * The document routes read only the bearer header, which a plain link never sends.
 */
export async function openDocumentWithAuth(url: string, filename: string): Promise<void> {
  if (isTauri) return downloadWithAuth(url, filename);
  const token = getAuthToken();
  const response = await fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      detail = extractErrorMessageFromBody(await response.json()) ?? detail;
    } catch {
      /* not JSON: keep the status */
    }
    throw new Error(detail);
  }
  const type = viewableType(response.headers.get('Content-Type') ?? '', filename);
  if (!type) return downloadWithAuth(url, filename);
  const objectUrl = URL.createObjectURL(new Blob([await response.arrayBuffer()], { type }));
  openInNewTab(objectUrl);
  setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
}
