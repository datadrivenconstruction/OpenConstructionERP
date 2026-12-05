// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** "Unlink" in a line's BIM popover: confirms, then removes the line's model links (issue #602). */
import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import { Unlink } from 'lucide-react';
import { ConfirmDialog } from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useToastStore } from '@/stores/useToastStore';
import { getErrorMessage } from '@/shared/lib/api';
import { deleteLink, listLinks } from '@/features/bim/api';
import { boqApi } from '../api';
import { unlinkPositionFromModel } from './positionBimUnlink';

/** Marks the confirm portal so the popover's outside-click handler leaves it alone. */
export const KEEP_POPOVER_ATTR = 'data-keep-popover';

interface Props {
  positionId: string;
  boqId?: string | null;
  elementCount: number;
  onDone: () => void;
}

export function PositionBimUnlinkButton({ positionId, boqId, elementCount, onDone }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { confirm, ...confirmProps } = useConfirm();
  const [busy, setBusy] = useState(false);

  async function run(e: React.MouseEvent) {
    e.stopPropagation();
    const ok = await confirm({
      title: t('boq.bim_unlink', { defaultValue: 'Unlink' }),
      message: t('boq.bim_unlink_confirm', {
        defaultValue:
          'Unlink the {{count}} element(s) of this line? Its model links go too; the current quantity stays.',
        count: elementCount,
      }),
      confirmLabel: t('boq.bim_unlink', { defaultValue: 'Unlink' }),
      variant: 'warning',
    });
    if (!ok) return;
    setBusy(true);
    try {
      const res = await unlinkPositionFromModel(positionId, {
        listLinks,
        deleteLink,
        getQuantityLinks: boqApi.getQuantityLinks,
        deleteQuantityLink: boqApi.deleteQuantityLink,
        getCadElementIds: async (id) => (await boqApi.getPosition(id)).cad_element_ids ?? [],
        clearCadElementIds: (id) => boqApi.updatePosition(id, { cad_element_ids: [] }),
      });
      if (res.status === 'forbidden') {
        addToast({
          type: 'error',
          title: t('boq.bim_unlink_forbidden', {
            defaultValue: 'Your role cannot remove BIM links. Ask a project manager.',
          }),
        });
        return;
      }
      addToast({
        type: 'success',
        title: t('boq.bim_unlink_done', { defaultValue: 'The line is unlinked from the model' }),
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: boqId ? ['boq', boqId] : ['boq'] }),
        queryClient.invalidateQueries({ queryKey: ['boq-quantity-links'] }),
        queryClient.invalidateQueries({ queryKey: ['bim-model-boq-links'] }),
      ]);
      onDone();
    } catch (err) {
      addToast({
        type: 'error',
        title: t('boq.bim_unlink_failed', { defaultValue: 'Could not unlink the line' }),
        message: getErrorMessage(err),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={run}
        disabled={busy}
        data-testid="bim-unlink-button"
        title={t('boq.bim_unlink_title', { defaultValue: 'Remove all BIM element links of this line' })}
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold
                   text-semantic-error hover:bg-semantic-error/10 transition-colors disabled:opacity-50"
      >
        <Unlink size={12} />
        {t('boq.bim_unlink', { defaultValue: 'Unlink' })}
      </button>
      {confirmProps.open &&
        createPortal(
          <div {...{ [KEEP_POPOVER_ATTR]: '' }}>
            <ConfirmDialog {...confirmProps} />
          </div>,
          document.body,
        )}
    </>
  );
}
