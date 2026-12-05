import type { AIConnectionStatus, AILastTest } from './api';

/** Status of the settings card: the last test of this provider wins, else whether anything is saved. */
export function aiConnectionStatus(o: {
  provider: string; lastTest?: AILastTest | null; hasKey: boolean; selfHosted: boolean; baseUrl?: string | null;
}): AIConnectionStatus {
  if (o.lastTest?.provider === o.provider) return o.lastTest.ok ? 'connected' : 'error';
  return o.hasKey || (o.selfHosted && Boolean(o.baseUrl)) ? 'configured' : 'not_configured';
}

/** A same-site path to go back to, or null: never another origin. */
export function safeReturnPath(raw: string | null | undefined): string | null {
  const s = raw ?? '';
  return s.startsWith('/') && !s.startsWith('//') && ![...s].some((c) => c.charCodeAt(0) < 32 || c === '\\') ? s : null;
}
