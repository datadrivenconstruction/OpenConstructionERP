// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// From the resource summary to the market: pick resources of this bill and
// raise a request for quotation or a tender package over exactly those. The
// server recomputes the quantities from the bill, so nothing is typed twice.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import { Button, WideModal } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { BoqResourcePicker } from '@/features/rfq-bidding/BoqResourcePicker';
import { createRFQ } from '@/features/rfq-bidding/api';
import { boqApi } from './api';

export type RequestKind = 'rfq' | 'tender_package';

export interface ResourceRequestDialogProps {
  projectId: string;
  boqId: string;
  currency?: string;
  /** What the signed-in role may raise; at least one. */
  kinds: readonly RequestKind[];
  onClose: () => void;
}

export function ResourceRequestDialog({ projectId, boqId, currency, kinds, onClose }: ResourceRequestDialogProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<RequestKind>(kinds[0] ?? 'rfq');
  const [name, setName] = useState('');
  const [deadline, setDeadline] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const create = useMutation({
    mutationFn: async (): Promise<string> => {
      if (kind === 'rfq') {
        const rfq = await createRFQ({
          project_id: projectId,
          title: name.trim(),
          submission_deadline: deadline || undefined,
          currency_code: currency || undefined,
          boq_id: boqId,
          boq_resource_keys: [...selected],
        });
        return `/rfq-bidding?rfq=${encodeURIComponent(rfq.id)}`;
      }
      const pkg = await boqApi.createTenderFromBoq({
        project_id: projectId,
        boq_id: boqId,
        section_ids: [],
        resource_keys: [...selected],
        package_name: name.trim(),
        deadline: deadline || null,
      });
      return `/tendering?package=${encodeURIComponent(pkg.id)}`;
    },
    onSuccess: (to) => {
      queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });
      queryClient.invalidateQueries({ queryKey: ['tendering-packages'] });
      navigate(to);
    },
  });

  const kindLabel = (k: RequestKind) =>
    k === 'rfq'
      ? t('commitment.link.rfq', { defaultValue: 'Request for quotation' })
      : t('commitment.link.tender_package', { defaultValue: 'Tender package' });
  const ready = !!name.trim() && selected.size > 0;

  return (
    <WideModal
      open
      onClose={onClose}
      size="lg"
      busy={create.isPending}
      title={t('boq.rs_request', { defaultValue: 'Request prices' })}
      footer={
        <>
          <Button variant="ghost" type="button" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" type="submit" form="rs-request-form" disabled={!ready} loading={create.isPending}>
            {t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <form
        id="rs-request-form"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready && !create.isPending) create.mutate();
        }}
      >
        <Link
          className="text-sm text-oe-blue-text hover:underline"
          to={`/projects/${encodeURIComponent(projectId)}/tenders/workspace?boq=${encodeURIComponent(boqId)}`}
        >
          {t('rfq_workspace.title', { defaultValue: 'Requests from the BOQ' })}
        </Link>
        <div className="flex flex-wrap gap-4 text-sm text-content-primary">
          {kinds.map((k) => (
            <label key={k} className="flex items-center gap-1.5">
              <input type="radio" name="rs-request-kind" checked={kind === k} onChange={() => setKind(k)} />
              {kindLabel(k)}
            </label>
          ))}
        </div>
        <div className="grid gap-3 sm:grid-cols-[1fr_auto]">
          <div>
            <label className="oe-label" htmlFor="rs-request-name">
              {t('rfq_bidding.field_title', { defaultValue: 'Title' })}
              <span className="text-semantic-error"> *</span>
            </label>
            <input
              id="rs-request-name"
              className="oe-input"
              value={name}
              maxLength={255}
              autoFocus
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div>
            <label className="oe-label" htmlFor="rs-request-deadline">
              {t('rfq_bidding.field_due_date', { defaultValue: 'Due Date' })}
            </label>
            <input
              id="rs-request-deadline"
              type="date"
              className="oe-input"
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
            />
          </div>
        </div>
        <BoqResourcePicker
          projectId={projectId}
          boqId={boqId}
          fixedBoq
          onBoqChange={() => undefined}
          selected={selected}
          onSelectedChange={setSelected}
          t={t}
        />
        {create.isError && (
          <p role="alert" className="text-sm text-semantic-error">
            {getErrorMessage(create.error)}
          </p>
        )}
      </form>
    </WideModal>
  );
}
