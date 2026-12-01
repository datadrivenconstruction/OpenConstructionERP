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
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { Button, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import {
  createAnchoredIssue,
  createIssueFromMarkup,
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

  useEffect(() => {
    if (!open) return;
    setKind(kinds[0] ?? 'rfi');
    setTitle(defaultTitle ?? '');
    setDescription('');
    setPriority('medium');
    // Reset only when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const mutation = useMutation({
    mutationFn: async (): Promise<AnchoredRecord> => {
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
    () => !mutation.isPending && (markupId ? true : title.trim().length > 0 && !!anchor),
    [mutation.isPending, markupId, title, anchor],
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
            {t('issue_anchors.raise_submit', { defaultValue: 'Raise issue' })}
          </Button>
        </>
      }
    >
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
    </WideModal>
  );
}
