// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';

import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';

/** What was applied for, under a figure that certification reduced; nothing when it was not reduced. */
export function SubmittedFigure({
  amount,
  currency,
}: {
  amount: number | string | null | undefined;
  currency: string | null | undefined;
}) {
  const { t } = useTranslation();
  if (amount === null || amount === undefined) return null;
  return (
    <span className="block text-xs font-normal text-content-tertiary">
      {t('valuation_grid.stage_submitted', { defaultValue: 'Submitted' })}:{' '}
      <MoneyDisplay amount={Number(amount)} currency={currency || undefined} />
    </span>
  );
}
