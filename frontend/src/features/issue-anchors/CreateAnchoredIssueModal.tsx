// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Raise an issue at a place: a sheet point, a markup or a model selection.
 *
 * One dialog for every anchored kind. The caller hands over the anchor (or a
 * markup id); the dialog collects the kind, title, description and priority,
 * posts to the issue anchors API and reports the created record back.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, Search } from 'lucide-react';
import { Button, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import {
  createAnchoredIssue,
  createIssueFromMarkup,
  searchRecords,
  setRecordAnchor,
  type AnchoredRecord,
  type AnchorKind,
  type LocationAnchor,
  type SheetAnchor,
} from './api';
import { KIND_META } from './issueKinds';

export interface CreateAnchoredIssueModalProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  /** Kinds offered, first one preselected. */
  kinds: AnchorKind[];
  /** Where the issue is. Ignored when `markupId` is set (the markup decides). */
  anchor?: LocationAnchor | null;
  /** Raise from this markup; `markupSheet` is the pin the viewer computed for it. */
  markupId?: string | null;
  markupSheet?: SheetAnchor | null;
  defaultTitle?: string;
  /** Short line under the title saying where the issue goes. */
  placeLabel?: string;
  onCreated?: (record: AnchoredRecord) => void;
}

const PRIORITIES = ['low', 'medium', 'high', 'critical'] as const;

export function CreateAnchoredIssueModal({
  open,
  onClose,
  projectId,
  kinds,
  anchor,
  markupId,
  markupSheet,
  defaultTitle,
  placeLabel,
  onCreated,
}: CreateAnchoredIssueModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [kind, setKind] = useState<AnchorKind>(kinds[0] ?? 'rfi');
  const [title, setTitle] = useState(defaultTitle ?? '');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState<string>('medium');
  // "existing": pin a record that already exists instead of raising a new one.
  const [mode, setMode] = useState<'new' | 'existing'>('new');
  const [search, setSearch] = useState('');
  const [debounced, setDebounced] = useState('');
  const [picked, setPicked] = useState<{ kind: AnchorKind; id: string } | null>(null);
  const canAttach = !markupId && !!anchor;

  useEffect(() => {
    const h = window.setTimeout(() => setDebounced(search), 250);
    return () => window.clearTimeout(h);
  }, [search]);

  const candidates = useQuery({
    queryKey: ['issue-anchors', 'candidates', projectId, debounced],
    queryFn: () => searchRecords(projectId, { kinds: kinds.filter((k) => k !== 'bcf'), q: debounced }),
    enabled: open && mode === 'existing' && !!projectId,
  });

  useEffect(() => {
    if (!open) return;
    setKind(kinds[0] ?? 'rfi');
    setTitle(defaultTitle ?? '');
    setDescription('');
    setPriority('medium');
    setMode('new');
    setSearch('');
    setPicked(null);
    // Reset only when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const mutation = useMutation({
    mutationFn: async (): Promise<AnchoredRecord> => {
      if (mode === 'existing') {
        if (!picked || !anchor) throw new Error('No record');
        return setRecordAnchor(picked.kind, picked.id, anchor);
      }
      if (markupId) {
        return createIssueFromMarkup(markupId, {
          kind,
          title: title.trim() || null,
          description: description.trim() || null,
          priority,
          sheet: markupSheet ?? null,
        });
      }
      if (!anchor) throw new Error('No anchor');
      return createAnchoredIssue(projectId, {
        kind,
        title: title.trim(),
        description: description.trim(),
        priority,
        anchor,
      });
    },
    onSuccess: (record) => {
      queryClient.invalidateQueries({ queryKey: ['plan-room'] });
      queryClient.invalidateQueries({ queryKey: ['issue-anchors'] });
      queryClient.invalidateQueries({ queryKey: ['markups'] });
      addToast({
        type: 'success',
        title: t('issue_anchors.created', {
          defaultValue: '{{kind}} raised at this place',
          kind: t(KIND_META[record.kind].labelKey, { defaultValue: KIND_META[record.kind].defaultLabel }),
        }),
      });
      onCreated?.(record);
      onClose();
    },
    onError: (err: unknown) => {
      addToast({
        type: 'error',
        title: t('issue_anchors.create_failed', { defaultValue: 'The issue could not be raised' }),
        message: err instanceof Error ? err.message : String(err),
      });
    },
  });

  const canSubmit = useMemo(
    () =>
      !mutation.isPending &&
      (mode === 'existing' ? !!picked : markupId ? true : title.trim().length > 0 && !!anchor),
    [mutation.isPending, mode, picked, markupId, title, anchor],
  );

  return (
    <WideModal
      open={open}
      onClose={onClose}
      size="md"
      busy={mutation.isPending}
      title={t('issue_anchors.raise_title', { defaultValue: 'Raise an issue here' })}
      subtitle={placeLabel}
      testId="create-anchored-issue"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            onClick={() => mutation.mutate()}
            disabled={!canSubmit}
            icon={mutation.isPending ? <Loader2 size={14} className="animate-spin" /> : undefined}
          >
            {mode === 'existing'
              ? t('issue_anchors.attach_submit', { defaultValue: 'Pin here' })
              : t('issue_anchors.raise_submit', { defaultValue: 'Raise issue' })}
          </Button>
        </>
      }
    >
      {canAttach && (
        <div className="mb-4 inline-flex rounded-lg border border-border-light p-0.5" role="tablist">
          {(['new', 'existing'] as const).map((m) => (
            <button
              key={m}
              type="button"
              role="tab"
              aria-selected={mode === m}
              onClick={() => setMode(m)}
              className={
                mode === m
                  ? 'rounded-md bg-oe-blue/10 px-3 py-1 text-xs font-medium text-oe-blue'
                  : 'rounded-md px-3 py-1 text-xs text-content-secondary hover:bg-surface-secondary'
              }
            >
              {m === 'new'
                ? t('issue_anchors.mode_new', { defaultValue: 'New issue' })
                : t('issue_anchors.mode_existing', { defaultValue: 'Attach existing issue' })}
            </button>
          ))}
        </div>
      )}
      {mode === 'existing' ? (
        <WideModalSection columns={1}>
          <WideModalField label={t('issue_anchors.search_label', { defaultValue: 'Find an issue' })}>
            <div className="relative">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-content-tertiary" />
              <input
                className="oe-input w-full pl-8"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={t('issue_anchors.search_placeholder', { defaultValue: 'Search by title...' })}
                autoFocus
              />
            </div>
          </WideModalField>
          <ul
            className="max-h-72 divide-y divide-border-light overflow-auto rounded-lg border border-border-light"
            role="listbox"
          >
            {candidates.isLoading && (
              <li className="flex justify-center py-4">
                <Loader2 size={16} className="animate-spin text-oe-blue" />
              </li>
            )}
            {candidates.isSuccess && candidates.data.length === 0 && (
              <li className="px-3 py-4 text-center text-xs text-content-tertiary">
                {t('issue_anchors.no_matches', { defaultValue: 'No matching issues.' })}
              </li>
            )}
            {candidates.data?.map((c) => {
              const active = picked?.kind === c.kind && picked.id === c.id;
              return (
                <li key={`${c.kind}:${c.id}`}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={active}
                    onClick={() => setPicked({ kind: c.kind, id: c.id })}
                    className={
                      'flex w-full items-center gap-2 px-3 py-2 text-left text-sm ' +
                      (active ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary')
                    }
                  >
                    <span className="shrink-0 text-2xs font-semibold uppercase text-content-tertiary">
                      {t(KIND_META[c.kind].labelKey, { defaultValue: KIND_META[c.kind].defaultLabel })}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-content-primary">
                      {[c.number, c.title].filter(Boolean).join(' ')}
                    </span>
                    {c.anchored && (
                      <span className="shrink-0 text-2xs text-content-tertiary">
                        {t('issue_anchors.already_pinned', { defaultValue: 'Pinned elsewhere, will move' })}
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        </WideModalSection>
      ) : (
      <WideModalSection columns={1}>
        <WideModalField label={t('issue_anchors.kind', { defaultValue: 'Type' })} required>
          <div className="flex flex-wrap gap-1.5" role="radiogroup">
            {kinds.map((k) => (
              <button
                key={k}
                type="button"
                role="radio"
                aria-checked={kind === k}
                onClick={() => setKind(k)}
                className={
                  kind === k
                    ? 'rounded-full border border-oe-blue bg-oe-blue/10 px-3 py-1 text-xs font-medium text-oe-blue'
                    : 'rounded-full border border-border-light px-3 py-1 text-xs text-content-secondary hover:bg-surface-secondary'
                }
              >
                {t(KIND_META[k].labelKey, { defaultValue: KIND_META[k].defaultLabel })}
              </button>
            ))}
          </div>
        </WideModalField>
        <WideModalField
          label={t('issue_anchors.title_label', { defaultValue: 'Title' })}
          required={!markupId}
          hint={
            markupId
              ? t('issue_anchors.title_from_markup', { defaultValue: 'Leave empty to use the markup label.' })
              : undefined
          }
        >
          <input
            className="oe-input w-full"
            value={title}
            maxLength={255}
            onChange={(e) => setTitle(e.target.value)}
            autoFocus
          />
        </WideModalField>
        <WideModalField label={t('issue_anchors.description_label', { defaultValue: 'Description' })}>
          <textarea
            className="oe-textarea w-full"
            rows={3}
            value={description}
            maxLength={5000}
            onChange={(e) => setDescription(e.target.value)}
          />
        </WideModalField>
        <WideModalField label={t('issue_anchors.priority_label', { defaultValue: 'Priority' })}>
          <select className="oe-select w-full" value={priority} onChange={(e) => setPriority(e.target.value)}>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {t(`issue_anchors.priority_${p}`, { defaultValue: p.charAt(0).toUpperCase() + p.slice(1) })}
              </option>
            ))}
          </select>
        </WideModalField>
      </WideModalSection>
      )}
    </WideModal>
  );
}
