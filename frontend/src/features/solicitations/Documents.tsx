// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Files of the solicitation, or of one bidder's offer: upload, download, delete. */

import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui/Button';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useRoleGate } from '@/shared/lib/useRoleGate';
import { solicitationsApi, type Solicitation, type SolicitationDoc } from './api';
import { DOC_KIND, label } from './labels';

/** The types the server takes (backend app/core/outsider_uploads.py). */
const ACCEPT = '.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.zip,.jpg,.jpeg,.png,.x84,.xml';

export const documentsQueryKey = (solicitationId: string) => ['solicitations', 'documents', solicitationId] as const;

export function useDocuments(solicitationId: string) {
  return useQuery({
    queryKey: documentsQueryKey(solicitationId),
    queryFn: () => solicitationsApi.documents(solicitationId),
  });
}

export const documentName = (doc: SolicitationDoc): string => doc.title || doc.file_name || doc.file_ref || '-';

export function Documents({ row, offerId }: { row: Solicitation; offerId?: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [kind, setKind] = useState(offerId ? 'offer' : 'bid_tab');
  const list = useDocuments(row.id);
  const refresh = () => qc.invalidateQueries({ queryKey: documentsQueryKey(row.id) });
  const upload = useMutation({
    mutationFn: (file: File) => solicitationsApi.uploadDocument(row.id, file, kind, offerId),
    onSuccess: refresh,
  });
  const download = useMutation({ mutationFn: solicitationsApi.downloadDocument });
  const remove = useMutation({ mutationFn: solicitationsApi.deleteDocument, onSuccess: refresh });
  const edit = useRoleGate('editor'); // solicitations.create
  const deleting = useRoleGate('manager'); // solicitations.delete
  const { confirm, ...confirmProps } = useConfirm();
  const title = t('documents.title', { defaultValue: 'Documents' });
  const docs = (list.data?.items ?? []).filter((d) => (d.offer_id ?? undefined) === offerId);

  return (
    <section className="space-y-2" aria-label={title} data-testid={offerId ? `documents-${offerId}` : 'documents'}>
      <h4 className="text-sm font-semibold">{title}</h4>
      {docs.length > 0 && (
        <ul className="space-y-1 text-sm">
          {docs.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2">
              {d.file_name ? (
                <button type="button" className="break-all text-start underline" onClick={() => download.mutate(d)}>
                  {documentName(d)}
                </button>
              ) : (
                <span>{documentName(d)}</span>
              )}
              <span className="text-content-tertiary">{label(t, DOC_KIND, d.kind)}</span>
              <Button
                variant="ghost"
                size="sm"
                disabledReason={deleting.reason}
                disabled={remove.isPending}
                onClick={() =>
                  void confirm({
                    title,
                    message: documentName(d),
                    confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
                  }).then((ok) => ok && remove.mutate(d.id))
                }
              >
                {t('common.delete', { defaultValue: 'Delete' })}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">
          {t('common.type', { defaultValue: 'Type' })}
          <select className="oe-select block" value={kind} onChange={(e) => setKind(e.target.value)}>
            {Object.keys(DOC_KIND).map((k) => (
              <option key={k} value={k}>
                {label(t, DOC_KIND, k)}
              </option>
            ))}
          </select>
        </label>
        <input
          ref={input}
          type="file"
          hidden
          accept={ACCEPT}
          aria-label={t('subcontractors.docs.attach', { defaultValue: 'Attach file' })}
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = '';
            if (file) upload.mutate(file);
          }}
        />
        <Button variant="secondary" disabledReason={edit.reason} loading={upload.isPending} onClick={() => input.current?.click()}>
          {t('subcontractors.docs.attach', { defaultValue: 'Attach file' })}
        </Button>
      </div>
      <ConfirmDialog {...confirmProps} />
    </section>
  );
}
