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
import { formatCurrency } from '@/shared/lib/money';
import { MarkupPresentationField } from './offerParts';
import { previewChange, useRefreshOffer, useReloadOfferTexts, type Offer, type OfferChange, type OfferPatch, type OfferTotals } from './api';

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

interface Pending {
  label: string;
  totals: { current: OfferTotals; changed: OfferTotals };
  apply: () => void;
  cancel?: () => void;
}

/** Shows what a change does to the totals before it is applied. */
function useChangePreview(offer: Offer) {
  const { t } = useTranslation();
  const onError = useFailure();
  const [pending, setPending] = useState<Pending | null>(null);
  const [loading, setLoading] = useState(false);
  const money = (value: string | undefined) => formatCurrency(Number(value ?? 0), offer.currency);
  const ask = async (label: string, change: OfferChange, apply: () => void, cancel?: () => void) => {
    setLoading(true);
    try {
      setPending({ label, totals: await previewChange(offer.id, change), apply, cancel });
    } catch (e) {
      onError(e);
      cancel?.();
    } finally {
      setLoading(false);
    }
  };
  const now = pending?.totals.current;
  const next = pending?.totals.changed;
  const dialog = (
    <ConfirmDialog
      open={!!pending}
      variant="warning"
      title={pending?.label ?? ''}
      message={t('offers.change_preview', {
        net: money(now?.net),
        new_net: money(next?.net),
        tax: money(now?.tax_total),
        new_tax: money(next?.tax_total),
        gross: money(now?.gross),
        new_gross: money(next?.gross),
        defaultValue: 'Net: {{net}} → {{new_net}}. Tax: {{tax}} → {{new_tax}}. Total: {{gross}} → {{new_gross}}.',
      })}
      confirmLabel={t('offers.change_apply', { defaultValue: 'Apply change' })}
      onCancel={() => {
        pending?.cancel?.();
        setPending(null);
      }}
      onConfirm={() => {
        pending?.apply();
        setPending(null);
      }}
    />
  );
  return { ask, dialog, loading };
}

/** The PDF of a draft shows the figures it was last priced with; asks before an outdated one leaves the house. */
export function OutdatedDownload({ open, onCancel, onConfirm }: { open: boolean; onCancel: () => void; onConfirm: () => void }) {
  const { t } = useTranslation();
  const label = t('offers.download_draft', { defaultValue: 'Download draft' });
  return (
    <ConfirmDialog
      open={open}
      variant="warning"
      title={label}
      message={t('offers.download_outdated', { defaultValue: 'The estimate or the project tax changed after this draft was priced. The PDF still shows the old figures.' })}
      confirmLabel={label}
      onCancel={onCancel}
      onConfirm={onConfirm}
    />
  );
}

export function DraftChanges({ offer }: { offer: Offer }) {
  const { t } = useTranslation();
  const refresh = useRefreshOffer(offer.id);
  const onError = useFailure();
  const { ask, dialog, loading } = useChangePreview(offer);
  const busy = refresh.isPending || loading;
  const boqLabel = t('offers.boq_apply', { defaultValue: 'Update prices' });
  const taxLabel = t('offers.tax_apply', { defaultValue: 'Use the project tax' });
  return (
    <>
      {offer.boq_changed && (
        <Notice testId="offer-boq-changed" text={t('offers.boq_changed', { defaultValue: 'The estimate changed after this draft was priced.' })}>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => void ask(boqLabel, {}, () => refresh.mutate({ boq: true }, { onError }))}>
            {boqLabel}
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
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => void ask(taxLabel, { taxes: 'apply' }, () => refresh.mutate({ taxes: 'apply' }, { onError }))}>
            {taxLabel}
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => refresh.mutate({ taxes: 'keep' }, { onError })}>
            {t('offers.tax_keep', { defaultValue: 'Keep this tax' })}
          </Button>
        </Notice>
      )}
      {dialog}
    </>
  );
}

export function OfferTaxes({ offer, readOnly, onSave }: { offer: Offer; readOnly: boolean; onSave: (p: OfferPatch) => void | Promise<boolean> }) {
  const { t } = useTranslation();
  const { ask, dialog } = useChangePreview(offer);
  // A cancelled change puts the saved taxes back into the fields.
  const [round, setRound] = useState(0);
  if (offer.tax_mode !== 'standard') return null;
  const title = t('taxes.title', { defaultValue: 'Taxes' });
  const rates = (list: SalesTax[]) => list.map((tax) => Number(tax.rate)).join('|');
  const commit = (tax_components: SalesTax[]): void | Promise<boolean> => {
    if (rates(tax_components) === rates(taxesOf(offer))) return onSave({ tax_components });
    return new Promise<boolean>((done) => {
      const drop = () => {
        setRound((n) => n + 1);
        done(false);
      };
      void ask(title, { tax_components }, () => void Promise.resolve(onSave({ tax_components })).then((ok) => done(ok !== false)), drop);
    });
  };
  // A second tax is offered only where the market charges several; elsewhere it is one rate.
  const several = [offer.tax_components, offer.project_taxes, offer.market_taxes].some((list) => (list?.length ?? 0) > 1);
  return (
    <div className="text-sm sm:col-span-2" role="group" aria-label={title}>
      <span className="mb-1 block">{title}</span>
      <SalesTaxesEditor
        key={round}
        taxes={taxesOf(offer)}
        suggested={(offer.market_taxes?.length ?? 0) > 1 ? offer.market_taxes : []}
        disabled={readOnly}
        canAdd={several}
        onCommit={commit}
      />
      {dialog}
    </div>
  );
}

/** Another presentation rebuilds the lines from the estimate, so a draft that fell behind shows the totals first. */
export function OfferMarkups({ offer, readOnly, onSave }: { offer: Offer; readOnly: boolean; onSave: (p: OfferPatch) => void | Promise<boolean> }) {
  const { t } = useTranslation();
  const { ask, dialog } = useChangePreview(offer);
  const change = (markup_presentation: Offer['markup_presentation']) => {
    const save = () => void onSave({ markup_presentation });
    if (!offer.boq_changed || markup_presentation === offer.markup_presentation) return save();
    void ask(t('offers.boq_apply', { defaultValue: 'Update prices' }), { markup_presentation }, save);
  };
  return (
    <>
      <MarkupPresentationField value={offer.markup_presentation} readOnly={readOnly} onChange={change} />
      {dialog}
    </>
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
