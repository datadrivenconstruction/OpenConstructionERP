// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// From the resource summary to the market: pick resources of this bill and
// raise a request for quotation or a tender package over exactly those, or add
// them to one that exists. The
// server recomputes the quantities from the bill, so nothing is typed twice.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import { Button, WideModal } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { BoqResourcePicker } from '@/features/rfq-bidding/BoqResourcePicker';
import { createRFQ, fetchBoqResources } from '@/features/rfq-bidding/api';
import { CreatedRequests } from '@/features/rfq-bidding/workspace/CreatedRequests';
import { RequestTargetSelect } from '@/features/rfq-bidding/workspace/RequestDraftCard';
import {
  fetchTargets,
  saveRefusal,
  saveWorkspace,
  targetsQueryKey,
  type CreatedRequest,
} from '@/features/rfq-bidding/workspace/api';
import { fmtList } from '@/shared/lib/formatters';
import { useHasPermission } from '@/shared/lib/permissionGates';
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

  const [targetId, setTargetId] = useState('');
  const [accepted, setAccepted] = useState(false);
  const [added, setAdded] = useState<CreatedRequest[]>([]);
  const mayExtend = { rfq: useHasPermission('rfq.update'), tender_package: useHasPermission('tendering.update') };

  const targets = useQuery({ queryKey: targetsQueryKey(boqId), queryFn: () => fetchTargets(boqId) });
  const offered = (targets.data ?? []).filter((x) => mayExtend[x.kind]);
  const target = offered.find((x) => x.id === targetId && x.kind === kind);
  // The picker's own query: this only reads what it has loaded.
  const resources = useQuery({
    queryKey: ['rfq-bidding', 'boq-resources', boqId],
    queryFn: () => fetchBoqResources(boqId),
    staleTime: 30_000,
  });
  const alreadyOut = (resources.data ?? []).filter((r) => selected.has(r.key) && r.used_in?.length);

  const refresh = () => {
    for (const queryKey of [['rfq-bidding'], ['tendering-packages'], ['tendering'], ['request-workspace', boqId], ['tenders']]) {
      void queryClient.invalidateQueries({ queryKey });
    }
  };
  const extend = useMutation({
    mutationFn: async (): Promise<CreatedRequest[]> => {
      if (!target) return [];
      const saved = await saveWorkspace(
        boqId,
        [
          {
            client_id: target.id,
            kind,
            title: target.title,
            target_id: target.id,
            lines: [...selected].map((resource_key) => ({ resource_key, portions: [] })),
          },
        ],
        accepted,
      );
      return saved.created;
    },
    onSuccess: (done) => {
      setAdded(done);
      setSelected(new Set());
      setAccepted(false);
      refresh();
    },
    onError: refresh,
  });
  const refusedTwice = saveRefusal(extend.error) === 'requested_twice';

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
      refresh();
      navigate(to);
    },
  });

  const kindLabel = (k: RequestKind) =>
    k === 'rfq'
      ? t('commitment.link.rfq', { defaultValue: 'Request for quotation' })
      : t('commitment.link.tender_package', { defaultValue: 'Tender package' });
  const ready = (!!target || !!name.trim()) && selected.size > 0 && !(target && refusedTwice && !accepted);
  const busy = create.isPending || extend.isPending;
  const failure = target ? extend.error : create.error;

  return (
    <WideModal
      open
      onClose={onClose}
      size="lg"
      busy={busy}
      title={t('boq.rs_request', { defaultValue: 'Request prices' })}
      footer={
        <>
          <Button variant="ghost" type="button" onClick={onClose}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" type="submit" form="rs-request-form" disabled={!ready} loading={busy}>
            {target ? t('common.add', { defaultValue: 'Add' }) : t('common.create', { defaultValue: 'Create' })}
          </Button>
        </>
      }
    >
      <form
        id="rs-request-form"
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (!ready || busy) return;
          if (target) extend.mutate();
          else create.mutate();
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
        <RequestTargetSelect
          kind={kind}
          targets={offered}
          value={targetId}
          onChange={(next) => {
            setTargetId(next?.id ?? '');
            extend.reset();
            setAdded([]);
          }}
        />
        {!target && (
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
        )}
        <BoqResourcePicker
          projectId={projectId}
          boqId={boqId}
          fixedBoq
          onBoqChange={() => undefined}
          selected={selected}
          onSelectedChange={(next) => {
            setSelected(next);
            // An accepted warning covers what was chosen then, not what is added later.
            setAccepted(false);
            setAdded([]);
            extend.reset();
          }}
          t={t}
        />
        {alreadyOut.length > 0 && (
          <p role="status" className="text-sm text-semantic-warning">
            {t('rfq_workspace.already_out', { defaultValue: 'Already requested elsewhere: {{names}}', names: fmtList(alreadyOut.map((r) => r.name)) })}
          </p>
        )}
        {failure != null && (
          <p role="alert" className="text-sm text-semantic-error">
            {target && refusedTwice
              ? t('rfq_workspace.requested_twice', { defaultValue: 'Requested twice' })
              : getErrorMessage(failure)}
          </p>
        )}
        {target && refusedTwice && (
          <label className="flex items-start gap-2 text-sm text-semantic-warning">
            <input type="checkbox" className="mt-1" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
            {t('rfq_workspace.accept_excess', {
              defaultValue: 'More is requested than the BOQ contains. Request it anyway; this is recorded.',
            })}
          </label>
        )}
        <CreatedRequests created={added} />
      </form>
    </WideModal>
  );
}
