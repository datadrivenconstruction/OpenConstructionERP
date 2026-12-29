// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Shows the stored line next to the user's own entry after a refused save (409).
 *  Escape and a click outside do nothing: either would drop one of the two texts unasked. */
import { useTranslation } from 'react-i18next';
import { WideModal } from '@/shared/ui/WideModal';
import { Button } from '@/shared/ui';
import { conflictRows, type PositionConflict } from './positionConflict';

export interface PositionConflictDialogProps {
  conflict: PositionConflict;
  onResolve: (choice: 'mine' | 'stored') => void;
}

export function PositionConflictDialog({ conflict, onResolve }: PositionConflictDialogProps) {
  const { t } = useTranslation();
  const labels: Record<string, string> = {
    ordinal: t('boq.ordinal', { defaultValue: 'Pos.' }),
    description: t('boq.description', { defaultValue: 'Description' }),
    classification: t('boq.classification', { defaultValue: 'Code' }),
    unit: t('boq.unit', { defaultValue: 'Unit' }),
    net_quantity: t('boq.net_quantity', { defaultValue: 'Net qty' }),
    quantity_factor: t('boq.quantity_factor', { defaultValue: 'Factor' }),
    quantity: t('boq.quantity', { defaultValue: 'Qty' }),
    unit_rate: t('boq.unit_rate', { defaultValue: 'Unit Rate' }),
    long_text: t('boq.gaeb_long_text', { defaultValue: 'Langtext' }),
    resources: t('resources.tab_resources', { defaultValue: 'Resources' }),
  };
  const cell = 'whitespace-pre-wrap break-words border-t border-border-light py-2 pe-3 align-top';
  return (
    <WideModal
      open
      busy
      hideCloseButton
      onClose={() => undefined}
      size="md"
      title={t('takeoff_viewer.conflict_title', { defaultValue: 'Changed by someone else' })}
      subtitle={`${conflict.stored.ordinal} ${conflict.stored.description}`.trim()}
      footer={
        <>
          <Button variant="ghost" onClick={() => onResolve('stored')} data-testid="position-conflict-keep-stored">
            {t('takeoff_viewer.conflict_keep_stored', { defaultValue: 'Keep the stored one' })}
          </Button>
          <Button variant="primary" onClick={() => onResolve('mine')} data-testid="position-conflict-keep-mine">
            {t('takeoff_viewer.conflict_keep_mine', { defaultValue: 'Keep mine' })}
          </Button>
        </>
      }
    >
      <table className="w-full table-fixed text-sm" data-testid="position-conflict-dialog">
        <thead>
          <tr className="text-start">
            <th className="w-1/5" />
            <th className="oe-overline pb-1 text-start">
              {t('takeoff_viewer.conflict_stored', { defaultValue: 'Stored' })}
            </th>
            <th className="oe-overline pb-1 text-start">{t('takeoff_viewer.conflict_mine', { defaultValue: 'Mine' })}</th>
          </tr>
        </thead>
        <tbody>
          {conflictRows(conflict).map((row) => (
            <tr key={`${row.custom ? 'custom' : 'column'}:${row.field}`} data-testid={`conflict-row-${row.field}`}>
              <th className={`${cell} text-start font-normal text-content-secondary`}>
                {row.custom ? row.field : labels[row.field]}
              </th>
              <td className={cell}>{row.stored}</td>
              <td className={cell}>{row.mine}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </WideModal>
  );
}
