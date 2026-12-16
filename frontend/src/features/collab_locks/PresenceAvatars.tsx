// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Avatar stack of the people currently on a document or BOQ (RFC 38 R10). */

import { useTranslation } from '@/app/i18n';
import { fmtList } from '@/shared/lib/formatters';

import type { PresenceStatus, PresenceUser } from './usePresenceWebSocket';

const PALETTE = [
  'bg-blue-600',
  'bg-emerald-600',
  'bg-amber-600',
  'bg-rose-600',
  'bg-violet-600',
  'bg-cyan-700',
];

export function initialsOf(name: string): string {
  const parts = name.trim().split(/[\s@._-]+/).filter(Boolean);
  if (parts.length === 0) return '?';
  const first = parts[0] ?? '';
  const last = parts.length > 1 ? (parts[parts.length - 1] ?? '') : '';
  return (first.charAt(0) + last.charAt(0)).toUpperCase();
}

function colourOf(userId: string): string {
  let h = 0;
  for (let i = 0; i < userId.length; i++) h = (h * 31 + userId.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length] ?? PALETTE[0]!;
}

export interface PresenceAvatarsProps {
  users: PresenceUser[];
  status?: PresenceStatus;
  /** Avatars shown before the "+N" chip. */
  max?: number;
  /** The host refetches on a timer while the socket is down: say so instead of "reconnecting". */
  pollingFallback?: boolean;
}

export function PresenceAvatars({ users, status, max = 4, pollingFallback = false }: PresenceAvatarsProps): JSX.Element | null {
  const { t } = useTranslation();
  if (users.length === 0 && status !== 'closed' && status !== 'error') return null;
  const shown = users.slice(0, max);
  const rest = users.length - shown.length;
  const names = fmtList(users.map((u) => u.user_name));
  return (
    <span
      className="inline-flex items-center"
      data-testid="presence-avatars"
      role="group"
      aria-label={t('collab_locks.live_viewers_aria', {
        defaultValue: 'People here now: {{names}}',
        names,
      })}
    >
      {shown.map((u) => (
        <span
          key={u.user_id}
          title={u.user_name}
          data-testid="presence-avatar"
          className={`-ml-1.5 first:ml-0 flex h-6 w-6 items-center justify-center rounded-full border-2 border-surface-primary text-2xs font-semibold text-white ${colourOf(u.user_id)}`}
        >
          {initialsOf(u.user_name)}
        </span>
      ))}
      {rest > 0 && (
        <span className="-ml-1.5 flex h-6 min-w-6 items-center justify-center rounded-full border-2 border-surface-primary bg-surface-secondary px-1 text-2xs font-semibold text-content-secondary">
          +{rest}
        </span>
      )}
      {(status === 'closed' || status === 'error') && pollingFallback && (
        <span className="ml-2 text-2xs text-semantic-warning" data-testid="presence-polling" title={t('collab_locks.live_polling_hint', { defaultValue: 'The live connection is unavailable. Changes by others are loaded every 10 seconds while this tab is open.' })}>
          {t('collab_locks.live_polling', { defaultValue: 'Live updates offline, refreshing every 10 s' })}
        </span>
      )}
      {(status === 'closed' || status === 'error') && !pollingFallback && (
        <span className="ml-2 text-2xs text-semantic-warning" data-testid="presence-reconnecting">
          {t('collab_locks.live_reconnecting', { defaultValue: 'Reconnecting to live updates' })}
        </span>
      )}
    </span>
  );
}
