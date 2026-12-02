// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Draft instruction" from site photos or site-walk panoramas. The server
 * proposes a defect description, remark lines, the location and norm clauses,
 * each with a confidence; the engineer accepts, edits or rejects each one and
 * the draft opens in the site notices register.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ClipboardPen } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { WideModal } from '@/shared/ui/WideModal';
import { useToastStore } from '@/stores/useToastStore';
import {
  NOTICE_KINDS,
  buildDecisions,
  confirmPhotoDraft,
  suggestFromPhotos,
  type NoticeKind,
  type PhotoDraftAction,
  type PhotoDraftField,
  type PhotoDraftProposal,
  type PhotoDraftSuggestion,
} from './api';
import { KIND_LABELS } from './IssueNoticeButton';

interface Props {
  projectId: string;
  photoIds?: string[];
  walkPointIds?: string[];
  size?: 'sm' | 'md';
  variant?: 'primary' | 'secondary' | 'ghost';
}

/** Items below this confidence start unticked, so a guess is never applied by default. */
export const ACCEPT_THRESHOLD = 0.5;

const FIELD_LABELS: Record<PhotoDraftField, { key: string; def: string }> = {
  description: { key: 'site_notices.photo_draft.field.description', def: 'Defect description' },
  remark: { key: 'site_notices.photo_draft.field.remark', def: 'Remark' },
  location: { key: 'site_notices.photo_draft.field.location', def: 'Location' },
  norm: { key: 'site_notices.photo_draft.field.norm', def: 'Norm clause' },
};

/** Text fields a person may change per suggestion kind. */
const EDITABLE: Record<PhotoDraftField, string[]> = {
  description: ['text'],
  location: ['text'],
  remark: ['description', 'required_action'],
  norm: [],
};

type ItemState = Record<string, { action: PhotoDraftAction; value: Record<string, string> }>;

export function initialState(items: PhotoDraftSuggestion[]): ItemState {
  const out: ItemState = {};
  for (const item of items) {
    const value: Record<string, string> = {};
    for (const k of EDITABLE[item.field] ?? []) value[k] = String(item.value[k] ?? '');
    out[item.id] = { action: item.confidence >= ACCEPT_THRESHOLD ? 'accept' : 'reject', value };
  }
  return out;
}

export function DraftInstructionButton({ projectId, photoIds, walkPointIds, size = 'sm', variant = 'secondary' }: Props) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const empty = !(photoIds?.length || walkPointIds?.length);
  return (
    <>
      <Button
        variant={variant}
        size={size}
        icon={<ClipboardPen size={14} />}
        onClick={() => setOpen(true)}
        disabled={!projectId || empty}
        data-testid="photo-draft-button"
        aria-haspopup="dialog"
      >
        {t('site_notices.photo_draft.button', { defaultValue: 'Draft instruction' })}
      </Button>
      {open && (
        <PhotoDraftDialog
          projectId={projectId}
          photoIds={photoIds ?? []}
          walkPointIds={walkPointIds ?? []}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

export function PhotoDraftDialog({
  projectId,
  photoIds,
  walkPointIds,
  onClose,
}: {
  projectId: string;
  photoIds: string[];
  walkPointIds: string[];
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [proposal, setProposal] = useState<PhotoDraftProposal | null>(null);
  const [state, setState] = useState<ItemState>({});
  const [kind, setKind] = useState<NoticeKind>('site_instruction');
  const [subject, setSubject] = useState('');
  const [recipient, setRecipient] = useState('');
  const fail = (e: Error) => addToast({ type: 'error', title: e.message });

  const suggest = useMutation({
    mutationFn: () => suggestFromPhotos({ project_id: projectId, photo_ids: photoIds, walk_point_ids: walkPointIds }),
    onSuccess: (p) => {
      setProposal(p);
      setState(initialState(p.items));
    },
    onError: fail,
  });
  useEffect(() => {
    suggest.mutate();
    // Run once per opening; the ids do not change while the dialog is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const confirm = useMutation({
    mutationFn: () =>
      confirmPhotoDraft({
        project_id: projectId,
        batch: proposal!.batch,
        decisions: buildDecisions(proposal!.items, state),
        kind,
        subject: subject.trim() || undefined,
        recipient_name: recipient.trim() || undefined,
      }),
    onSuccess: (n) => {
      qc.invalidateQueries({ queryKey: ['site-notices'] });
      addToast({
        type: 'success',
        title: t('site_notices.photo_draft.created', { defaultValue: 'Draft notice created from the photos' }),
      });
      onClose();
      navigate(`/site-notices/${n.id}`);
    },
    onError: fail,
  });

  const set = (id: string, patch: Partial<ItemState[string]>) =>
    setState((prev) => ({ ...prev, [id]: { ...prev[id]!, ...patch } }));
  const accepted = Object.values(state).filter((s) => s.action !== 'reject').length;
  const fields: PhotoDraftField[] = ['description', 'remark', 'location', 'norm'];

  return (
    <WideModal
      open
      onClose={onClose}
      busy={suggest.isPending || confirm.isPending}
      title={t('site_notices.photo_draft.title', { defaultValue: 'Draft instruction from photos' })}
      subtitle={t('site_notices.photo_draft.subtitle', {
        defaultValue: 'Check each suggestion: accept, edit or reject it. Nothing is created until you confirm.',
      })}
      testId="photo-draft-dialog"
      footer={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={() => confirm.mutate()}
            disabled={!proposal || accepted === 0 || confirm.isPending}
            data-testid="photo-draft-confirm"
          >
            {t('site_notices.photo_draft.confirm', { defaultValue: 'Create draft' })}
          </Button>
        </div>
      }
    >
      {suggest.isPending && (
        <p className="text-sm text-content-secondary">
          {t('site_notices.photo_draft.loading', { defaultValue: 'Reading the photos...' })}
        </p>
      )}
      {proposal && (
        <div className="space-y-4">
          <p className="text-xs text-content-tertiary" data-testid="photo-draft-source">
            {proposal.source === 'ai'
              ? t('site_notices.photo_draft.source_ai', {
                  defaultValue: 'Suggested by AI from {{count}} photo(s). Check every item.',
                  count: proposal.photo_ids.length,
                })
              : t('site_notices.photo_draft.source_rules', {
                  defaultValue:
                    'Suggested from the photo tags, captions and the country template ({{preset}}); no AI was used.',
                  preset: proposal.preset,
                })}
          </p>
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-sm">
              <span className="mb-1 block text-xs text-content-secondary">
                {t('site_notices.photo_draft.kind', { defaultValue: 'Notice' })}
              </span>
              <select
                className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5"
                value={kind}
                onChange={(e) => setKind(e.target.value as NoticeKind)}
              >
                {NOTICE_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {t(KIND_LABELS[k].key, { defaultValue: KIND_LABELS[k].def })}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-xs text-content-secondary">
                {t('site_notices.photo_draft.subject', { defaultValue: 'Subject' })}
              </span>
              <input
                className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5"
                value={subject}
                placeholder={t('site_notices.photo_draft.subject_auto', { defaultValue: 'From the description' })}
                onChange={(e) => setSubject(e.target.value)}
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-xs text-content-secondary">
                {t('site_notices.photo_draft.recipient', { defaultValue: 'Recipient' })}
              </span>
              <input
                className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1.5"
                value={recipient}
                onChange={(e) => setRecipient(e.target.value)}
              />
            </label>
          </div>
          {fields.map((field) => {
            const rows = proposal.items.filter((i) => i.field === field);
            if (!rows.length) return null;
            return (
              <section key={field}>
                <h3 className="mb-1 text-xs font-semibold uppercase text-content-secondary">
                  {t(FIELD_LABELS[field].key, { defaultValue: FIELD_LABELS[field].def })}
                </h3>
                <ul className="space-y-2">
                  {rows.map((item) => (
                    <SuggestionRow
                      key={item.id}
                      item={item}
                      state={state[item.id]!}
                      onAction={(action) => set(item.id, { action })}
                      onValue={(k, v) =>
                        set(item.id, { action: 'edit', value: { ...state[item.id]!.value, [k]: v } })
                      }
                    />
                  ))}
                </ul>
              </section>
            );
          })}
        </div>
      )}
    </WideModal>
  );
}

function SuggestionRow({
  item,
  state,
  onAction,
  onValue,
}: {
  item: PhotoDraftSuggestion;
  state: ItemState[string];
  onAction: (a: PhotoDraftAction) => void;
  onValue: (key: string, value: string) => void;
}) {
  const { t } = useTranslation();
  const pct = Math.round(item.confidence * 100);
  const tone = pct >= 70 ? 'text-semantic-success' : pct >= 50 ? 'text-semantic-warning' : 'text-content-tertiary';
  const editable = EDITABLE[item.field];
  const actions: { a: PhotoDraftAction; key: string; def: string }[] = [
    { a: 'accept', key: 'site_notices.photo_draft.accept', def: 'Accept' },
    ...(editable.length ? [{ a: 'edit' as const, key: 'site_notices.photo_draft.edit', def: 'Edit' }] : []),
    { a: 'reject', key: 'site_notices.photo_draft.reject', def: 'Reject' },
  ];
  return (
    <li
      className={`rounded-md border p-2 text-sm ${state.action === 'reject' ? 'border-border-light opacity-60' : 'border-oe-blue/40'}`}
      data-testid={`photo-draft-item-${item.id}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          {item.field === 'norm' ? (
            <>
              <div className="font-medium">{item.value.citation}</div>
              {item.value.title && <div className="text-xs text-content-tertiary">{item.value.title}</div>}
            </>
          ) : state.action === 'edit' ? (
            <div className="space-y-1">
              {editable.map((k) => (
                <textarea
                  key={k}
                  aria-label={k}
                  className="w-full rounded-md border border-border-light bg-surface-primary px-2 py-1"
                  rows={k === 'text' || k === 'description' ? 2 : 1}
                  value={state.value[k] ?? ''}
                  onChange={(e) => onValue(k, e.target.value)}
                />
              ))}
            </div>
          ) : (
            <>
              <div>{state.value.text ?? state.value.description}</div>
              {state.value.required_action && (
                <div className="text-xs text-content-secondary">{state.value.required_action}</div>
              )}
            </>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <span className={`text-xs font-medium ${tone}`} title={item.source ?? ''}>
            {t('site_notices.photo_draft.confidence', { defaultValue: '{{pct}}% sure', pct })}
          </span>
          <div className="inline-flex overflow-hidden rounded-md border border-border-light" role="group">
            {actions.map(({ a, key, def }) => (
              <button
                key={a}
                type="button"
                aria-pressed={state.action === a}
                onClick={() => onAction(a)}
                className={`px-2 py-0.5 text-xs ${state.action === a ? 'bg-oe-blue text-white' : 'hover:bg-surface-secondary'}`}
              >
                {t(key, { defaultValue: def })}
              </button>
            ))}
          </div>
        </div>
      </div>
    </li>
  );
}
