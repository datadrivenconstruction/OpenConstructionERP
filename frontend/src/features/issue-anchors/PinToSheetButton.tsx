// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Pin to sheet" / "Show on sheet" for an existing record.
 *
 * Reads the record's anchor: when it is pinned, the button opens the sheet at
 * the pin (and a second one opens the model); otherwise it opens the Plan Room
 * in attach mode, where the next click on a sheet pins this record there.
 */

import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Box, MapPin } from 'lucide-react';
import { Button } from '@/shared/ui';
import { fetchRecordAnchor, type AnchorKind } from './api';

/** Plan Room route that pins ``kind:id`` on the next sheet click. */
export function attachLink(kind: AnchorKind, id: string, documentId?: string | null): string {
  const params = new URLSearchParams({ attach: `${kind}:${id}` });
  if (documentId) params.set('doc', documentId);
  return `/plan-room?${params.toString()}`;
}

export function PinToSheetButton({ kind, id, canWrite }: { kind: AnchorKind; id: string; canWrite: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { data } = useQuery({
    queryKey: ['issue-anchors', 'record', kind, id],
    queryFn: () => fetchRecordAnchor(kind, id),
    enabled: !!id,
    retry: false,
  });

  return (
    <>
      {data?.sheet_link ? (
        <Button variant="ghost" size="sm" icon={<MapPin size={14} />} onClick={() => navigate(data.sheet_link!)}>
          {t('issue_anchors.show_on_sheet', { defaultValue: 'Show on sheet' })}
        </Button>
      ) : (
        canWrite && (
          <Button variant="ghost" size="sm" icon={<MapPin size={14} />} onClick={() => navigate(attachLink(kind, id))}>
            {t('issue_anchors.pin_to_sheet', { defaultValue: 'Pin to sheet' })}
          </Button>
        )
      )}
      {data?.model_link && (
        <Button variant="ghost" size="sm" icon={<Box size={14} />} onClick={() => navigate(data.model_link!)}>
          {t('issue_anchors.show_in_model', { defaultValue: 'Show in model' })}
        </Button>
      )}
    </>
  );
}
