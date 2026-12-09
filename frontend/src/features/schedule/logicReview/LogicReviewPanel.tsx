// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Room-by-room logic review beside the 4D model.
 *
 * The model knows what must physically come first (a wall before the pipe
 * through it, a slab before what stands on it, a substrate before its
 * finish). This panel lists, per room, where the schedule disagrees; one
 * finding at a time is shown in 3D at the date the dependent work starts,
 * and the missing link can be proposed through the change-review gate.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { formatCount } from './formatCount';
import { useProposalRefresh } from './useProposalRefresh';
import { ArrowLeft, Check, ChevronRight, Link2, ScanSearch, X } from 'lucide-react';
import clsx from 'clsx';
import { Badge, Button, EmptyState, Skeleton } from '@/shared/ui';
import { ErrorState } from '@/shared/ui/ErrorState';
import { ActionProposalCard } from '@/features/erp-chat/actions';
import { getChatAction } from '@/features/erp-chat/actions/api';
import { readErrorCode } from '@/features/erp-chat/actions/actionErrors';
import { ApiError } from '@/shared/lib/api';
import { scheduleApi } from '../api';
import { fetchLogicCheck, proposeLogicLink, setRoomReviewed, type LogicFinding, type ReviewedRoom } from './api';
import {
  findingElementIds,
  findingsOfRoom,
  focusTimeMs,
  nextOpenRoom,
  reviewMarkOf,
  reviewedRoomIds,
  roomKey,
} from './reviewState';

export interface LogicFocus {
  elementIds: string[];
  timeMs: number | null;
}

export interface LogicReviewPanelProps {
  projectId: string;
  modelId: string;
  /** Show a finding in 3D: isolate its elements and move the timeline to the conflict date. */
  onFocus: (focus: LogicFocus | null) => void;
  onClose: () => void;
  className?: string;
}

const RULE_KEYS: Record<LogicFinding['rule'], [string, string]> = {
  supports: ['schedule.logic_review.rule_supports', 'Stands on it'],
  penetrates: ['schedule.logic_review.rule_penetrates', 'Passes through it'],
  hosts: ['schedule.logic_review.rule_hosts', 'Is set into it'],
  substrate: ['schedule.logic_review.rule_substrate', 'Is applied onto it'],
};

/** Narrow screens: bottom-16 and top-1/2 leave the 3D view and the 4D scrubber uncovered. */
export const LOGIC_REVIEW_DOCK_CLASS =
  'pointer-events-none absolute inset-x-2 bottom-16 top-1/2 z-20 flex justify-end sm:inset-x-auto sm:end-3 sm:top-3 sm:bottom-32';

/** Element ids the 3D view isolates and highlights for a focus; null clears both. */
export function focusElementIds(focus: LogicFocus | null): string[] | null {
  return focus && focus.elementIds.length > 0 ? focus.elementIds : null;
}

export function LogicReviewPanel({ projectId, modelId, onFocus, onClose, className }: LogicReviewPanelProps) {
  const { t, i18n } = useTranslation();
  const schedulesQuery = useQuery({
    queryKey: ['logic-review-schedules', projectId],
    queryFn: () => scheduleApi.listSchedules(projectId, { limit: 50 }),
    staleTime: 60_000,
  });
  const schedules = useMemo(() => schedulesQuery.data?.items ?? [], [schedulesQuery.data]);
  const [scheduleId, setScheduleId] = useState<string | null>(null);
  useEffect(() => {
    if (!scheduleId && schedules.length > 0) setScheduleId(schedules[0]!.id);
  }, [schedules, scheduleId]);

  const checkQuery = useQuery({
    queryKey: ['logic-check', scheduleId, modelId],
    queryFn: () => fetchLogicCheck(scheduleId!, modelId),
    enabled: !!scheduleId,
    staleTime: 30_000,
  });
  const result = checkQuery.data;
  const qc = useQueryClient();

  const [reviewedRows, setReviewedRows] = useState<ReviewedRoom[] | null>(null);
  useEffect(() => setReviewedRows(null), [scheduleId, modelId]);
  const reviewedList = reviewedRows ?? result?.reviewed ?? [];
  const reviewed = useMemo(() => reviewedRoomIds(result?.rooms ?? [], reviewedList), [result, reviewedList]);
  const actionFailed = t('schedule.logic_review.action_failed', {
    defaultValue: 'The action could not be completed. Try again.',
  });
  const [markError, setMarkError] = useState<string | null>(null);

  const [room, setRoom] = useState<string | null>(null);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [proposals, setProposals] = useState<Record<string, string>>({});
  const [proposing, setProposing] = useState<string | null>(null);
  const [proposeError, setProposeError] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const roomFindings = useMemo(
    () => (result && room != null ? findingsOfRoom(result.findings, room) : []),
    [result, room],
  );

  const focusFinding = useCallback(
    (f: LogicFinding) => {
      setActiveKey(f.key);
      onFocus({ elementIds: findingElementIds(f), timeMs: focusTimeMs(f) });
    },
    [onFocus],
  );

  const openRoom = useCallback(
    (name: string | null) => {
      setRoom(name);
      setActiveKey(null);
      setMarkError(null);
      setProposeError(null);
      onFocus(null);
      requestAnimationFrame(() => listRef.current?.querySelector<HTMLElement>('[data-row]')?.focus());
    },
    [onFocus],
  );

  const [marking, setMarking] = useState(false);
  const markingRef = useRef(false);
  const roomRef = useRef<string | null>(null);
  roomRef.current = room;

  const markReviewed = useCallback(async () => {
    const current = result?.rooms.find((r) => roomKey(r) === room);
    if (!scheduleId || room == null || !current || reviewed.has(room) || markingRef.current) return;
    markingRef.current = true;
    setMarking(true);
    setMarkError(null);
    try {
      const rows = await setRoomReviewed(scheduleId, modelId, { room: current.room, room_id: roomKey(current) }, true);
      setReviewedRows(rows);
      // The user may have moved on while the request was in flight: do not pull them back to another room.
      if (result && roomRef.current === room) openRoom(nextOpenRoom(result.rooms, reviewedRoomIds(result.rooms, rows), room));
    } catch (e) {
      setMarkError(actionFailed);
    } finally {
      markingRef.current = false;
      setMarking(false);
    }
  }, [scheduleId, modelId, room, reviewed, result, openRoom, actionFailed]);

  const propose = useCallback(
    async (f: LogicFinding) => {
      if (!scheduleId || proposals[f.key]) return;
      setProposing(f.key);
      setProposeError(null);
      try {
        const rationale = t('schedule.logic_review.rationale', {
          defaultValue: '{{successor}} depends physically on {{predecessor}} ({{room}}).',
          successor: f.successor_activity_name,
          predecessor: f.predecessor_activity_name,
          room: f.room || '-',
        });
        const res = await proposeLogicLink(scheduleId, f, rationale);
        setProposals((p) => ({ ...p, [f.key]: res.action_id }));
      } catch (e) {
        const code = e instanceof ApiError ? readErrorCode(e.body) : null;
        const known = code ? t(`erp_chat.action.error.${code}`, { defaultValue: '' }) : '';
        setProposeError(known || actionFailed);
      } finally {
        setProposing(null);
      }
    },
    [scheduleId, proposals, t, actionFailed],
  );

  useProposalRefresh(Object.values(proposals), () => {
    void qc.invalidateQueries({ queryKey: ['logic-check', scheduleId] });
  });

  useEffect(() => () => onFocus(null), [onFocus]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const rows = [...(listRef.current?.querySelectorAll<HTMLElement>('[data-row]') ?? [])];
    const idx = rows.indexOf(document.activeElement as HTMLElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next = rows[Math.max(0, Math.min(rows.length - 1, idx + (e.key === 'ArrowDown' ? 1 : -1)))];
      next?.focus();
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      if (room != null) openRoom(null);
      else onClose();
      return;
    }
    const rowTarget = e.target instanceof HTMLElement && e.target.dataset.key ? e.target : null;
    if (rowTarget && (e.key === 'Enter' || e.key === ' ')) {
      const hit = roomFindings.find((f) => f.key === rowTarget.dataset.key);
      if (hit) {
        e.preventDefault();
        focusFinding(hit);
      }
      return;
    }
    if (e.target instanceof HTMLButtonElement && e.key !== 'Enter') return;
    const focused = roomFindings.find((f) => f.key === (document.activeElement as HTMLElement)?.dataset.key);
    // Moving focus only reads; showing a finding in 3D needs an explicit Enter or Space on the row itself.
    if (focused && e.target === document.activeElement && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      focusFinding(focused);
      return;
    }
    if (room != null && isKey(e, 'm')) {
      e.preventDefault();
      void markReviewed();
    } else if (room != null && isKey(e, 'n') && result) {
      e.preventDefault();
      openRoom(nextOpenRoom(result.rooms, reviewed, room));
    } else if (focused && isKey(e, 'p')) {
      e.preventDefault();
      focusFinding(focused);
      void propose(focused);
    }
  };

  const currentRoom = room != null ? result?.rooms.find((r) => roomKey(r) === room) : undefined;
  const mark = currentRoom ? reviewMarkOf(reviewedList, currentRoom) : undefined;

  const totals = useMemo(() => {
    let conflicts = 0;
    let missing = 0;
    for (const r of result?.rooms ?? []) {
      conflicts += r.conflicts;
      missing += r.missing;
    }
    return { conflicts, missing };
  }, [result]);

  const roomLabel = (name: string) =>
    name || t('schedule.logic_review.no_room', { defaultValue: 'Without room or level' });

  let body: React.ReactNode;
  if (schedulesQuery.isLoading || (checkQuery.isLoading && !!scheduleId) || (schedules.length > 0 && !result && !checkQuery.isError)) {
    body = (
      <div className="space-y-3 p-4" aria-busy="true">
        <Skeleton className="h-4 w-2/3" />
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-12 w-full" />
        ))}
      </div>
    );
  } else if (schedulesQuery.isError || checkQuery.isError) {
    body = (
      <ErrorState
        className="m-4"
        title={t('schedule.logic_review.error', { defaultValue: 'The logic check could not run.' })}
        hint={t('schedule.logic_review.error_hint', { defaultValue: 'Check the connection and try again.' })}
        onRetry={() => (schedulesQuery.isError ? schedulesQuery.refetch() : checkQuery.refetch())}
      />
    );
  } else if (schedules.length === 0) {
    body = (
      <EmptyState
        className="m-4"
        title={t('schedule.logic_review.no_schedule', { defaultValue: 'This project has no schedule yet' })}
        description={t('schedule.logic_review.no_schedule_hint', {
          defaultValue: 'Create a schedule and link its activities to the model to check the work sequence.',
        })}
      />
    );
  } else if (result && result.linked_elements === 0) {
    body = (
      <EmptyState
        className="m-4"
        title={t('schedule.logic_review.no_links', { defaultValue: 'No model elements are linked to activities' })}
        description={t('schedule.logic_review.no_links_hint', {
          defaultValue: 'Link elements to activities first; the check compares what the model needs first with the schedule order.',
        })}
      />
    );
  } else if (result && result.total_findings === 0) {
    body = (
      <EmptyState
        className="m-4"
        icon={<Check className="h-6 w-6 text-semantic-success" aria-hidden />}
        title={t('schedule.logic_review.clean', { defaultValue: 'The schedule follows the model' })}
        description={t('schedule.logic_review.clean_hint', {
          defaultValue_one: '{{count}} linked element checked: every dependent element comes after what it needs.',
          defaultValue_other: '{{count}} linked elements checked: every dependent element comes after what it needs.',
          count: result.linked_elements,
        })}
      />
    );
  } else if (result && room == null) {
    body = (
      <div ref={listRef} role="group" aria-label={t('schedule.logic_review.rooms', { defaultValue: 'Rooms' })} className="p-2">
        {result.rooms.map((r) => {
          const done = reviewed.has(roomKey(r));
          return (
            <div key={roomKey(r)} role="listitem">
            <button
              type="button"
              data-row
              onClick={() => openRoom(roomKey(r))}
              className="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            >
              <span
                className={clsx(
                  'flex h-5 w-5 shrink-0 items-center justify-center rounded-full border',
                  done ? 'border-semantic-success bg-semantic-success text-white' : 'border-border-light',
                )}
                {...(done
                  ? { role: 'img', 'aria-label': t('schedule.logic_review.reviewed', { defaultValue: 'Reviewed' }) }
                  : { 'aria-hidden': true })}
              >
                {done && <Check className="h-3 w-3" aria-hidden />}
              </span>
              <span className={clsx('min-w-0 flex-1 truncate text-sm', done ? 'text-content-tertiary' : 'text-content-primary')}>
                {roomLabel(r.room)}
              </span>
              {r.conflicts > 0 && (
                <span
                  role="img"
                  aria-label={`${r.conflicts} ${t('schedule.logic_review.kind_conflict', { defaultValue: 'Wrong order' })}`}
                >
                  <Badge variant="error" size="sm">
                    <span className="sr-only">{t('schedule.logic_review.kind_conflict', { defaultValue: 'Wrong order' })}: </span>
                    {formatCount(r.conflicts)}
                  </Badge>
                </span>
              )}
              {r.missing > 0 && (
                <span
                  role="img"
                  aria-label={`${r.missing} ${t('schedule.logic_review.kind_missing', { defaultValue: 'No link' })}`}
                >
                  <Badge variant="warning" size="sm">
                    <span className="sr-only">{t('schedule.logic_review.kind_missing', { defaultValue: 'No link' })}: </span>
                    {formatCount(r.missing)}
                  </Badge>
                </span>
              )}
              <ChevronRight className="h-4 w-4 shrink-0 text-content-tertiary rtl:rotate-180" aria-hidden />
            </button>
            </div>
          );
        })}
      </div>
    );
  } else if (result) {
    body = (
      <div
        ref={listRef}
        role="list"
        aria-label={t('schedule.logic_review.findings', { defaultValue: 'Findings' })}
        className="space-y-2 p-3"
      >
        {roomFindings.length === 0 && (
          <p role="status" className="px-1 py-6 text-center text-sm text-content-secondary">
            {t('schedule.logic_review.room_empty', { defaultValue: 'No open findings in this room.' })}
          </p>
        )}
        {roomFindings.map((f) => {
          const conflict = f.kind === 'sequence_conflict';
          const inverted = f.kind === 'inverted_logic';
          const active = activeKey === f.key;
          const actionId = proposals[f.key];
          const [ruleKey, ruleDefault] = RULE_KEYS[f.rule];
          return (
            <div key={f.key} role="listitem">
            <div
              role="group"
              aria-label={`${f.predecessor_activity_name} → ${f.successor_activity_name}`}
              aria-current={active || undefined}
              tabIndex={0}
              data-row
              data-key={f.key}
              onClick={() => focusFinding(f)}
              className={clsx(
                'rounded-xl border p-3 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue motion-reduce:transition-none',
                active ? 'border-oe-blue bg-oe-blue-subtle/40' : 'border-border-light bg-surface-primary hover:bg-surface-secondary',
              )}
            >
              <div className="flex items-center gap-2">
                <Badge variant={conflict || inverted ? 'error' : 'warning'} size="sm" dot>
                  {inverted
                    ? t('schedule.logic_review.kind_inverted', { defaultValue: 'Opposite link' })
                    : conflict
                      ? t('schedule.logic_review.kind_conflict', { defaultValue: 'Wrong order' })
                      : t('schedule.logic_review.kind_missing', { defaultValue: 'No link' })}
                </Badge>
                <span className="text-2xs text-content-tertiary">{t(ruleKey, { defaultValue: ruleDefault })}</span>
              </div>
              <ol className="mt-2.5 space-y-1 border-s-2 border-border-light ps-3 text-sm leading-snug">
                <li className="text-content-secondary">
                  <span className="me-1.5 text-2xs uppercase tracking-wide text-content-tertiary">
                    {t('schedule.predecessor', { defaultValue: 'Predecessor' })}
                  </span>
                  {f.predecessor_activity_name}
                </li>
                <li className="font-medium text-content-primary">
                  <span className="me-1.5 text-2xs font-normal uppercase tracking-wide text-content-tertiary">
                    {t('portfolio.successor', { defaultValue: 'Successor' })}
                  </span>
                  {f.successor_activity_name}
                </li>
              </ol>
              <p className="mt-1 text-xs leading-relaxed text-content-secondary">
                {inverted
                  ? t('schedule.logic_review.inverted_detail', {
                      defaultValue: 'The schedule already links these activities the other way round. Fix that link first.',
                    })
                  : conflict
                  ? t('schedule.logic_review.conflict_detail', {
                      defaultValue_one: 'Starts {{days}} day before the work it depends on is finished ({{finish}}).',
                      defaultValue_other: 'Starts {{days}} days before the work it depends on is finished ({{finish}}).',
                      count: f.days_early,
                      days: formatCount(f.days_early),
                      finish: fmtDay(f.predecessor_finish, i18n.language),
                    })
                  : t('schedule.logic_review.missing_detail', {
                      defaultValue: 'The dates are in order today, but no link keeps them so.',
                    })}{' '}
                {t('schedule.logic_review.pairs', {
                  defaultValue_one: '{{count}} element pair.',
                  defaultValue_other: '{{count}} element pairs.',
                  count: f.element_pairs,
                })}
              </p>
              {active && !actionId && !inverted && (
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant={conflict ? 'primary' : 'secondary'}
                    icon={<Link2 className="h-3.5 w-3.5" aria-hidden />}
                    loading={proposing === f.key}
                    onClick={(e) => {
                      e.stopPropagation();
                      void propose(f);
                    }}
                    aria-keyshortcuts="P"
                  >
                    {t('schedule.logic_review.propose', { defaultValue: 'Propose link' })}
                    <kbd aria-hidden className="ms-1.5 rounded border border-border-light px-1 text-2xs text-content-tertiary">P</kbd>
                  </Button>
                </div>
              )}
              {active && proposeError && !actionId && (
                <p role="alert" className="mt-2 text-xs text-semantic-error">
                  {proposeError}
                </p>
              )}
              {actionId && <ProposalSlot actionId={actionId} />}
            </div>
            </div>
          );
        })}
      </div>
    );
  }

  const reviewedCount = result ? result.rooms.filter((r) => reviewed.has(roomKey(r))).length : 0;

  return (
    <aside
      aria-label={t('schedule.logic_review.title', { defaultValue: 'Logic review' })}
      onKeyDown={onKeyDown}
      className={clsx(
        'flex max-h-full w-full flex-col overflow-hidden rounded-2xl border border-border-light bg-surface-elevated shadow-lg sm:w-[360px]',
        className,
      )}
    >
      <header className="flex items-start gap-2 border-b border-border-light px-4 py-3">
        {room != null ? (
          <Button
            variant="ghost"
            size="sm"
            icon={<ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden />}
            aria-label={t('schedule.logic_review.back', { defaultValue: 'All rooms' })}
            onClick={() => openRoom(null)}
          />
        ) : (
          <ScanSearch className="mt-0.5 h-4 w-4 shrink-0 text-oe-blue" aria-hidden />
        )}
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-sm font-semibold text-content-primary">
            {currentRoom ? roomLabel(currentRoom.room) : t('schedule.logic_review.title', { defaultValue: 'Logic review' })}
          </h2>
          {mark && (
            <p className="mt-0.5 flex items-center gap-1 text-2xs text-semantic-success">
              <Check className="h-3 w-3" aria-hidden />
              {t('schedule.logic_review.reviewed_by', {
                defaultValue: 'Reviewed by {{name}} · {{date}}',
                name: mark.reviewed_by_name ?? '-',
                date: fmtDay(mark.reviewed_at, i18n.language),
              })}
            </p>
          )}
          {result && result.total_findings > 0 && (
            <p className="mt-0.5 text-2xs text-content-tertiary">
              {room != null
                ? t('schedule.logic_review.room_summary', {
                    defaultValue: '{{conflicts}} in the wrong order · {{missing}} without a link',
                    conflicts: formatCount(roomFindings.filter((f) => f.kind !== 'missing_logic').length),
                    missing: formatCount(roomFindings.filter((f) => f.kind === 'missing_logic').length),
                  })
                : t('schedule.logic_review.summary', {
                    defaultValue: '{{conflicts}} in the wrong order · {{missing}} without a link · {{reviewed}}/{{rooms}} rooms reviewed',
                    conflicts: formatCount(totals.conflicts),
                    missing: formatCount(totals.missing),
                    reviewed: formatCount(reviewedCount),
                    rooms: formatCount(result.rooms.length),
                  })}
            </p>
          )}
        </div>
        <Button
          variant="ghost"
          size="sm"
          icon={<X className="h-4 w-4" aria-hidden />}
          aria-label={t('common.close', { defaultValue: 'Close' })}
          onClick={onClose}
        />
      </header>
      {schedules.length > 1 && room == null && (
        <label className="flex items-center gap-2 border-b border-border-light px-4 py-2 text-xs text-content-secondary">
          <span>{t('schedule.logic_review.schedule', { defaultValue: 'Schedule' })}</span>
          <select
            className="min-w-0 flex-1 rounded-md border border-border-light bg-surface-primary px-2 py-1 text-xs text-content-primary"
            value={scheduleId ?? ''}
            onChange={(e) => {
              setScheduleId(e.target.value);
              openRoom(null);
            }}
          >
            {schedules.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {result && result.skipped_elements > 0 && (
        <p role="status" className="border-b border-border-light px-4 py-2 text-xs text-semantic-warning">
          {t('schedule.logic_review.skipped_boxes', {
            defaultValue:
              '{{count}} elements with very large or invalid bounding boxes were left out of the check, so their links are not reviewed.',
            count: result.skipped_elements,
          })}
        </p>
      )}
      {result && result.findings.length < result.total_findings && (
        <p role="status" className="border-b border-border-light px-4 py-2 text-xs text-semantic-warning">
          {t('schedule.logic_review.truncated', {
            defaultValue:
              'Only {{shown}} of {{total}} findings are listed. Resolve the listed ones and re-run to see the rest.',
            shown: result.findings.length,
            total: result.total_findings,
          })}
        </p>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
      {markError && (
        <p role="alert" className="border-t border-border-light px-4 py-2 text-xs text-semantic-error">
          {markError}
        </p>
      )}
      {room != null && result && (
        <footer className="flex items-center gap-2 border-t border-border-light px-4 py-3">
          <Button
            size="sm"
            variant="secondary"
            icon={<Check className="h-3.5 w-3.5" aria-hidden />}
            onClick={() => void markReviewed()}
            aria-keyshortcuts="M"
            disabled={reviewed.has(room) || marking}
            loading={marking}
          >
            {t('schedule.logic_review.mark_reviewed', { defaultValue: 'Mark room reviewed' })}
            <kbd aria-hidden className="ms-1.5 rounded border border-border-light px-1 text-2xs text-content-tertiary">M</kbd>
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="ms-auto"
            onClick={() => openRoom(nextOpenRoom(result.rooms, reviewed, room))}
            aria-keyshortcuts="N"
          >
            {t('schedule.logic_review.next_room', { defaultValue: 'Next room' })}
            <kbd aria-hidden className="ms-1.5 rounded border border-border-light px-1 text-2xs text-content-tertiary">N</kbd>
          </Button>
        </footer>
      )}
    </aside>
  );
}

function fmtDay(iso: string | null, locale: string): string {
  if (!iso) return '-';
  const ms = Date.parse(iso.slice(0, 10));
  if (!Number.isFinite(ms)) return iso;
  return new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(ms);
}

function isKey(e: KeyboardEvent, letter: string): boolean {
  // e.code is layout independent, so the shortcut works on non-Latin keyboards too.
  return e.key.toLowerCase() === letter || e.code === `Key${letter.toUpperCase()}`;
}

function ProposalSlot({ actionId }: { actionId: string }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ['chat-action', actionId], queryFn: () => getChatAction(actionId) });
  if (q.isError) {
    return (
      <div role="alert" className="mt-3 flex items-center gap-2 text-xs text-semantic-error" onClick={(e) => e.stopPropagation()}>
        <span>{t('schedule.logic_review.proposal_failed', { defaultValue: 'The proposal could not be loaded.' })}</span>
        <Button size="sm" variant="secondary" onClick={() => void q.refetch()}>
          {t('common.retry', { defaultValue: 'Retry' })}
        </Button>
      </div>
    );
  }
  if (!q.data) return <Skeleton className="mt-3 h-24 w-full" />;
  return (
    <div className="mt-3" onClick={(e) => e.stopPropagation()}>
      <ActionProposalCard action={q.data} />
    </div>
  );
}
