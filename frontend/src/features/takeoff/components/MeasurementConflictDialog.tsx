// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Shows the stored measurement next to the user's own after a stale save (409) and lets them pick. */
import { useTranslation } from 'react-i18next';
import { WideModal } from '@/shared/ui/WideModal';
import { Button } from '@/shared/ui';
import { formatMaxDigits } from '../lib/measurement-format';
import type { Measurement } from '../lib/takeoff-types';

export interface MeasurementConflictDialogProps {
  mine: Measurement;
  stored: Measurement;
  onResolve: (choice: 'mine' | 'stored') => void;
}

function Side({ title, m, testId }: { title: string; m: Measurement; testId: string }) {
  return (
    <div className="rounded-lg border border-border-light p-3" data-testid={testId}>
      <p className="oe-overline mb-1">{title}</p>
      <p className="text-lg font-semibold tabular-nums text-content-primary">
        {formatMaxDigits(m.value, 3)} {m.unit}
      </p>
      <p className="text-2xs text-content-tertiary">{m.annotation || m.label}</p>
    </div>
  );
}

export function MeasurementConflictDialog({ mine, stored, onResolve }: MeasurementConflictDialogProps) {
  const { t } = useTranslation();
  return (
    <WideModal
      open
      onClose={() => onResolve('stored')}
      size="sm"
      title={t('takeoff_viewer.conflict_title', { defaultValue: 'Changed by someone else' })}
      subtitle={t('takeoff_viewer.conflict_pick', {
        defaultValue: 'This measurement was changed elsewhere while you edited it. Choose which version to keep.',
      })}
      footer={
        <>
          <Button variant="ghost" onClick={() => onResolve('stored')} data-testid="conflict-keep-stored">
            {t('takeoff_viewer.conflict_keep_stored', { defaultValue: 'Keep the stored one' })}
          </Button>
          <Button variant="primary" onClick={() => onResolve('mine')} data-testid="conflict-keep-mine">
            {t('takeoff_viewer.conflict_keep_mine', { defaultValue: 'Keep mine' })}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3" data-testid="conflict-dialog">
        <Side title={t('takeoff_viewer.conflict_stored', { defaultValue: 'Stored' })} m={stored} testId="conflict-stored" />
        <Side title={t('takeoff_viewer.conflict_mine', { defaultValue: 'Mine' })} m={mine} testId="conflict-mine" />
      </div>
    </WideModal>
  );
}

export default MeasurementConflictDialog;
