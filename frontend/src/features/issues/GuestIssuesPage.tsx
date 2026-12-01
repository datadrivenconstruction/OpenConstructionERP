// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Public guest view of a shared issue set (`/share/issues/:token`). No login:
// the link token, an optional password and the guest's own name and email are
// all it takes. A reply is stored as a guest response next to the issue (never
// written into the source record) and the assignee is notified.

import { useEffect, useState, type FormEvent } from 'react';
import { useParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Button, Logo } from '@/shared/ui';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import {
  fetchGuestIssues,
  fetchGuestLinkInfo,
  postGuestResponse,
  type GuestIssue,
  type GuestIssueList,
  type GuestLinkInfo,
} from './api';

type Phase =
  | { kind: 'loading' }
  | { kind: 'not_found' }
  | { kind: 'expired' }
  | { kind: 'password'; info: GuestLinkInfo }
  | { kind: 'open'; info: GuestLinkInfo; list: GuestIssueList };

export function GuestIssuesPage() {
  const { t } = useTranslation();
  const { token = '' } = useParams<{ token: string }>();
  const [phase, setPhase] = useState<Phase>({ kind: 'loading' });
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);

  const load = async (info: GuestLinkInfo, pw?: string) => {
    try {
      const list = await fetchGuestIssues(token, pw);
      setPhase({ kind: 'open', info, list });
      setError(null);
    } catch (e) {
      const msg = (e as Error).message;
      if (msg === 'UNAUTHORIZED') {
        setPhase({ kind: 'password', info });
        if (pw) setError(t('share.page.bad_password', { defaultValue: 'Wrong password. Please try again.' }));
      } else setPhase({ kind: 'not_found' });
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const info = await fetchGuestLinkInfo(token);
        if (cancelled) return;
        if (info.expired) setPhase({ kind: 'expired' });
        else if (info.requires_password) setPhase({ kind: 'password', info });
        else await load(info);
      } catch {
        if (!cancelled) setPhase({ kind: 'not_found' });
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  const submitPassword = (e: FormEvent) => {
    e.preventDefault();
    if (phase.kind === 'password') void load(phase.info, password);
  };

  return (
    <div className="min-h-screen bg-surface-secondary p-4">
      <div className="mx-auto w-full max-w-3xl space-y-4">
        <header className="flex items-center gap-3">
          <Logo size="md" />
          <h1 className="text-base font-semibold text-content-primary">
            {phase.kind === 'open' && phase.info.project_name
              ? phase.info.project_name
              : t('issues.guest_title', { defaultValue: 'Shared issues' })}
          </h1>
        </header>

        {phase.kind === 'loading' && (
          <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>
        )}
        {phase.kind === 'not_found' && (
          <p className="text-sm text-content-secondary" data-testid="guest-not-found">
            {t('issues.guest_not_found', {
              defaultValue: 'This link does not exist or was revoked.',
            })}
          </p>
        )}
        {phase.kind === 'expired' && (
          <p className="text-sm text-content-secondary">
            {t('issues.guest_expired', { defaultValue: 'This link has expired.' })}
          </p>
        )}
        {phase.kind === 'password' && (
          <form onSubmit={submitPassword} className="space-y-2 rounded-xl border border-border-light bg-surface-elevated p-4">
            <label htmlFor="guest-password" className="text-sm text-content-secondary">
              {t('issues.guest_password', { defaultValue: 'Enter the password to see the issues.' })}
            </label>
            <input
              id="guest-password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="oe-input oe-input-lg w-full"
            />
            {error && <p className="text-xs text-semantic-error">{error}</p>}
            <Button type="submit" disabled={!password}>
              {t('common.continue', { defaultValue: 'Continue' })}
            </Button>
          </form>
        )}
        {phase.kind === 'open' && (
          <>
            {phase.list.label && <p className="text-sm text-content-secondary">{phase.list.label}</p>}
            <p className="text-xs text-content-tertiary">
              {t('issues.guest_count', { defaultValue: '{{count}} issues', count: phase.list.total })}
            </p>
            {phase.list.items.map((issue) => (
              <GuestIssueCard
                key={issue.id}
                token={token}
                password={password}
                issue={issue}
                canReply={phase.list.permission !== 'view'}
                onReplied={() => void load(phase.info, password)}
              />
            ))}
          </>
        )}
      </div>
    </div>
  );
}

const IDENTITY_KEY = 'oe.guest.identity';

function readIdentity(): { name: string; email: string; company: string } {
  try {
    const raw = localStorage.getItem(IDENTITY_KEY);
    if (raw) return { name: '', email: '', company: '', ...JSON.parse(raw) };
  } catch {
    // Storage blocked: the guest types it again.
  }
  return { name: '', email: '', company: '' };
}

function GuestIssueCard({
  token,
  password,
  issue,
  canReply,
  onReplied,
}: {
  token: string;
  password: string;
  issue: GuestIssue;
  canReply: boolean;
  onReplied: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [who, setWho] = useState(readIdentity);
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await postGuestResponse(token, issue.id, {
        password: password || undefined,
        guest_name: who.name.trim(),
        guest_email: who.email.trim(),
        guest_company: who.company.trim() || undefined,
        body: body.trim(),
      });
      try {
        localStorage.setItem(IDENTITY_KEY, JSON.stringify(who));
      } catch {
        // Not critical.
      }
      setBody('');
      setOpen(false);
      onReplied();
    } catch {
      setError(t('issues.guest_reply_failed', { defaultValue: 'Your reply could not be sent. Check the fields and try again.' }));
    } finally {
      setBusy(false);
    }
  };

  const valid = who.name.trim() && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(who.email.trim()) && body.trim();

  return (
    <article className="space-y-2 rounded-xl border border-border-light bg-surface-elevated p-4" data-testid="guest-issue">
      <div className="flex flex-wrap items-center gap-2 text-xs text-content-tertiary">
        <span className="uppercase">{t(`issues.source_${issue.source}`, { defaultValue: issue.source })}</span>
        {issue.reference && <span className="font-mono">{issue.reference}</span>}
        <span>{t(`issues.status_${issue.status}`, { defaultValue: issue.status })}</span>
        {issue.due_date && (
          <span className={issue.is_overdue ? 'font-medium text-semantic-error' : undefined}>
            {t('issues.col_due', { defaultValue: 'Due' })} <DateDisplay value={issue.due_date} />
          </span>
        )}
        {issue.location && <span>{issue.location}</span>}
        {issue.staleness?.is_stale && (
          <span className="text-semantic-warning">
            {t('issues.stale_badge', {
              defaultValue: 'Raised on {{raised}}, now {{current}}',
              raised: issue.staleness.raised_label ?? '?',
              current: issue.staleness.current_label ?? '?',
            })}
          </span>
        )}
      </div>
      <h2 className="text-sm font-medium text-content-primary">{issue.title}</h2>
      {issue.responses.length > 0 && (
        <ul className="space-y-1 border-l-2 border-border-light pl-3 text-sm">
          {issue.responses.map((r) => (
            <li key={r.id}>
              <span className="font-medium">{r.guest_name}</span>
              {r.guest_company && <span className="text-content-tertiary"> ({r.guest_company})</span>}
              <span className="text-content-tertiary"> - <DateDisplay value={r.created_at} /></span>
              <p className="whitespace-pre-wrap text-content-secondary">{r.body}</p>
            </li>
          ))}
        </ul>
      )}
      {canReply && !open && (
        <button type="button" className="text-sm text-oe-blue" onClick={() => setOpen(true)}>
          {t('issues.guest_reply', { defaultValue: 'Reply' })}
        </button>
      )}
      {canReply && open && (
        <form onSubmit={send} className="space-y-2">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              value={who.name}
              onChange={(e) => setWho({ ...who, name: e.target.value })}
              placeholder={t('issues.guest_name', { defaultValue: 'Your name' })}
              aria-label={t('issues.guest_name', { defaultValue: 'Your name' })}
              className="oe-input"
            />
            <input
              type="email"
              value={who.email}
              onChange={(e) => setWho({ ...who, email: e.target.value })}
              placeholder={t('issues.guest_email', { defaultValue: 'Your email' })}
              aria-label={t('issues.guest_email', { defaultValue: 'Your email' })}
              className="oe-input"
            />
            <input
              value={who.company}
              onChange={(e) => setWho({ ...who, company: e.target.value })}
              placeholder={t('issues.guest_company', { defaultValue: 'Company' })}
              aria-label={t('issues.guest_company', { defaultValue: 'Company' })}
              className="oe-input"
            />
          </div>
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={3}
            maxLength={10000}
            aria-label={t('issues.guest_reply', { defaultValue: 'Reply' })}
            className="oe-input w-full"
          />
          {error && <p className="text-xs text-semantic-error">{error}</p>}
          <Button type="submit" disabled={!valid || busy}>
            {t('issues.guest_send', { defaultValue: 'Send reply' })}
          </Button>
        </form>
      )}
    </article>
  );
}
