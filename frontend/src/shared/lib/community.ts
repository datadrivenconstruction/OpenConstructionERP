/**
 * Links to the public community page (questions, problem reports, ideas).
 *
 * Every placement (help menu, sidebar, error screens) builds its URL here so
 * the page parameters and the privacy rules for prefilled reports live in one
 * place. The workspace can switch all of them off (white-label instances).
 */
import { useBrandingStore } from '@/stores/useBrandingStore';
import { APP_VERSION } from './version';

export const COMMUNITY_URL = 'https://openconstructionerp.com/community';

export type CommunityTopic = 'question' | 'bug' | 'idea';

const MAX_TITLE = 120;
const MAX_MESSAGE = 300;

/** Community page, optionally opened on the composer for one topic type. */
export function communityUrl(type?: CommunityTopic): string {
  if (!type) return `${COMMUNITY_URL}?product=erp`;
  return `${COMMUNITY_URL}?${new URLSearchParams({ type, product: 'erp' })}#ask`;
}

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
const EMAIL = /[^\s@'"<>()]+@[^\s@'"<>()]+\.[a-z]{2,}/gi;
const URL_RE = /\b(?:https?|file|wss?):\/\/\S+/gi;
const QUOTED = /(["'`«“„])[^"'`«»“”„\n]{1,200}(["'`»”“])/g;
const LONG_NUMBER = /\b\d{4,}\b/g;
const TOKEN = /\b[A-Za-z0-9_-]{24,}\b/g;

/**
 * Route shape without identifiers: query, hash and every segment that looks
 * like an id (numbers, UUIDs, long tokens) are dropped, so `/projects/7f3...`
 * becomes `/projects/:id`.
 */
export function sanitizeRoute(pathname: string | null | undefined): string {
  const path = ((pathname ?? '').split(/[?#]/)[0] ?? '').trim();
  const parts = path
    .split('/')
    .filter(Boolean)
    .map((seg) => {
      let s = seg;
      try {
        s = decodeURIComponent(seg);
      } catch {
        /* keep the raw segment */
      }
      if (/^\d+$/.test(s) || /^[0-9a-f-]{16,}$/i.test(s) || /^[A-Za-z0-9_-]{20,}$/.test(s) || /[@\s.]/.test(s)) {
        return ':id';
      }
      return s.length > 40 ? ':id' : s;
    });
  return `/${parts.join('/')}`;
}

/**
 * Error text safe to publish: addresses, links, quoted values (usually user
 * input such as file or project names), ids and long numbers are masked, and
 * the result is cut to a fixed length.
 */
export function sanitizeErrorMessage(message: string, max = MAX_MESSAGE): string {
  const clean = message
    .replace(URL_RE, '[url]')
    .replace(EMAIL, '[email]')
    .replace(UUID, '[id]')
    .replace(QUOTED, '$1…$2')
    .replace(TOKEN, '[id]')
    .replace(LONG_NUMBER, '[n]')
    .replace(/\s+/g, ' ')
    .trim();
  return clean.length > max ? `${clean.slice(0, max - 1).trimEnd()}…` : clean;
}

export interface ProblemReportInput {
  /** `location.pathname`; ids, query and hash are removed. */
  pathname: string | null | undefined;
  /** Raw error message; masked and truncated. */
  message?: string | null;
  /** Short label of the failing area, e.g. "Import". */
  context?: string;
}

/** Community composer for a bug, prefilled with version, route and error. */
export function problemReportUrl({ pathname, message, context }: ProblemReportInput): string {
  const route = sanitizeRoute(pathname);
  const error = message ? sanitizeErrorMessage(message) : '';
  const head = context ? `${context}: ` : '';
  const rawTitle = `${head}${error || `Error on ${route}`}`;
  const title = rawTitle.length > MAX_TITLE ? `${rawTitle.slice(0, MAX_TITLE - 1).trimEnd()}…` : rawTitle;
  const details = [
    `App version: ${APP_VERSION}`,
    `Page: ${route}`,
    error ? `Error: ${error}` : null,
    '',
    'What I was doing:',
  ]
    .filter((l): l is string => l !== null)
    .join('\n');
  const params = new URLSearchParams({ type: 'bug', product: 'erp', title, details });
  return `${COMMUNITY_URL}?${params}#ask`;
}

/** False when the workspace hides community links (self-hosted or white-label). */
export function useCommunityLinksEnabled(): boolean {
  return useBrandingStore((s) => s.options.showCommunityLinks);
}
