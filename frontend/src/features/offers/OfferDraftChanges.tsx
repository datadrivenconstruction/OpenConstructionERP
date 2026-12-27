/** What a draft offer can take over again: the changed estimate, the project's taxes, the default texts. */
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/shared/ui';
import { Button } from '@/shared/ui/Button';
import { SalesTaxesEditor } from '@/shared/ui/SalesTaxesEditor';
import { getErrorMessage } from '@/shared/lib/api';
import { documentLocaleName } from '@/shared/lib/documentExport';
import { taxesText, type SalesTax } from '@/shared/lib/salesTaxes';
import { useToastStore } from '@/stores/useToastStore';
import { useRefreshOffer, useReloadOfferTexts, type Offer, type OfferPatch } from './api';

/** The taxes an offer charges, a single rate included. */
export function taxesOf(offer: Pick<Offer, 'tax_components' | 'tax_label' | 'tax_rate'>): SalesTax[] {
  return offer.tax_components?.length > 1 ? offer.tax_components : [{ code: '', label: offer.tax_label, rate: offer.tax_rate }];
}

function useFailure() {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  return (e: unknown) =>
    addToast({ type: 'error', title: t('offers.page_title', { defaultValue: 'Customer offer' }), message: getErrorMessage(e) });
}

function Notice({ testId, text, children }: { testId: string; text: string; children: ReactNode }) {
  return (
    <div role="status" data-testid={testId} className="rounded-lg border border-border-light bg-semantic-warning-bg px-3 py-2 text-sm text-semantic-warning">
      {text}
      <div className="mt-2 flex flex-wrap gap-2">{children}</div>
    </div>
  );
}

export function DraftChanges({ offer }: { offer: Offer }) {
  const { t } = useTranslation();
  const refresh = useRefreshOffer(offer.id);
  const onError = useFailure();
  return (
    <>
      {offer.boq_changed && (
        <Notice testId="offer-boq-changed" text={t('offers.boq_changed', { defaultValue: 'The estimate changed after this draft was priced.' })}>
          <Button size="sm" variant="secondary" disabled={refresh.isPending} onClick={() => refresh.mutate({ boq: true }, { onError })}>
            {t('offers.boq_apply', { defaultValue: 'Update prices' })}
          </Button>
        </Notice>
      )}
      {offer.tax_changed && (
        <Notice
          testId="offer-tax-changed"
          text={t('offers.tax_changed', {
            now: taxesText(offer.project_taxes),
            own: taxesText(taxesOf(offer)),
            defaultValue: 'The project now charges {{now}}. This draft still charges {{own}}.',
          })}
        >
          <Button size="sm" variant="secondary" disabled={refresh.isPending} onClick={() => refresh.mutate({ taxes: 'apply' }, { onError })}>
            {t('offers.tax_apply', { defaultValue: 'Use the project tax' })}
          </Button>
          <Button size="sm" variant="ghost" disabled={refresh.isPending} onClick={() => refresh.mutate({ taxes: 'keep' }, { onError })}>
            {t('offers.tax_keep', { defaultValue: 'Keep this tax' })}
          </Button>
        </Notice>
      )}
    </>
  );
}

export function OfferTaxes({ offer, readOnly, onSave }: { offer: Offer; readOnly: boolean; onSave: (p: OfferPatch) => void | Promise<boolean> }) {
  const { t } = useTranslation();
  if (offer.tax_mode !== 'standard') return null;
  // A second tax is offered only where the market charges several; elsewhere it is one rate.
  const several = [offer.tax_components, offer.project_taxes, offer.market_taxes].some((list) => (list?.length ?? 0) > 1);
  return (
    <div className="text-sm sm:col-span-2" role="group" aria-label={t('taxes.title', { defaultValue: 'Taxes' })}>
      <span className="mb-1 block">{t('taxes.title', { defaultValue: 'Taxes' })}</span>
      <SalesTaxesEditor
        taxes={taxesOf(offer)}
        suggested={(offer.market_taxes?.length ?? 0) > 1 ? offer.market_taxes : []}
        disabled={readOnly}
        canAdd={several}
        onCommit={(tax_components) => onSave({ tax_components })}
      />
    </div>
  );
}

export function ReloadTexts({ offer }: { offer: Offer }) {
  const { t } = useTranslation();
  const [asking, setAsking] = useState(false);
  const reload = useReloadOfferTexts(offer.id);
  const onError = useFailure();
  const label = t('offers.texts.reload', { defaultValue: 'Reload defaults for this language' });
  return (
    <div className="mb-3">
      <Button size="sm" variant="secondary" disabled={reload.isPending} onClick={() => setAsking(true)}>
        {label}
      </Button>
      <ConfirmDialog
        open={asking}
        variant="warning"
        loading={reload.isPending}
        title={label}
        message={t('offers.texts.reload_confirm', {
          language: documentLocaleName(offer.locale),
          defaultValue: 'The title and all texts of this draft go back to the defaults in {{language}}. Wording you changed on this draft is lost.',
        })}
        confirmLabel={label}
        onCancel={() => setAsking(false)}
        onConfirm={() => reload.mutate(undefined, { onError, onSettled: () => setAsking(false) })}
      />
    </div>
  );
}
