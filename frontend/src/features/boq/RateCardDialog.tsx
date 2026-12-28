// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The company's rate cards: tiered rates such as a surety's bond rates, entered
 * once, reviewed, and used on any bill. Opened from the Markup panel, either to
 * add a line or to replace the rates of the line it was opened from.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { Badge, Button, DateDisplay, WideModal, WideModalField, WideModalSection } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { formatCurrency } from '@/shared/lib/money';
import { parseDecimalInput, toDecimalPayloadString } from '@/shared/lib/parseDecimal';
import { boqApi, type Markup, type RateCard, type RateCardBody } from './api';

interface Props {
  boqId: string;
  /** The bill's currency; tier limits are money, so only its cards can be used. */
  currency: string;
  /** Replace the rates of this line. Left out, the card becomes a new line. */
  line?: Markup;
  readOnly?: boolean;
  onClose: () => void;
  onApplied: () => void;
}

interface Tier {
  up_to: string;
  percentage: string;
}

interface Draft extends Omit<RateCardBody, 'bands' | 'rounding_step' | 'minimum_amount'> {
  id: string | null;
  bands: Tier[];
  rounding_step: string;
  minimum_amount: string;
}

const CARD_CATEGORIES = ['bond', 'insurance', 'overhead', 'other'] as const;

const today = () => new Date().toISOString().slice(0, 10);

const blankCard = (currency: string): Draft => ({
  id: null,
  name: '',
  issuer: '',
  source: '',
  category: 'bond',
  currency,
  valid_from: today(),
  valid_to: null,
  bands: [{ up_to: '', percentage: '' }],
  rounding_step: '',
  minimum_amount: '',
  notes: '',
});

const draftOf = (card: RateCard): Draft => ({
  ...card,
  bands: card.bands.map((b) => ({ up_to: b.up_to ?? '', percentage: b.percentage })),
  rounding_step: card.rounding_step ?? '',
  minimum_amount: card.minimum_amount ?? '',
});

/** Rising limits with only the last tier open, and a rate below 100 % in each. */
export function tiersAreValid(tiers: Tier[]): boolean {
  let last = 0;
  return (
    tiers.length > 0 &&
    tiers.every((tier, i) => {
      const rate = parseDecimalInput(tier.percentage);
      if (rate === null || rate < 0 || rate >= 100) return false;
      if (!tier.up_to.trim()) return i === tiers.length - 1;
      const limit = parseDecimalInput(tier.up_to);
      if (limit === null || limit <= last) return false;
      last = limit;
      return true;
    })
  );
}

const amountOrNull = (raw: string) => (raw.trim() ? toDecimalPayloadString(raw) : null);
const isAmount = (raw: string) => !raw.trim() || (parseDecimalInput(raw) ?? 0) > 0;

function bodyOf(draft: Draft): RateCardBody {
  return {
    name: draft.name.trim(),
    issuer: draft.issuer.trim(),
    source: draft.source.trim(),
    category: draft.category,
    currency: draft.currency.trim().toUpperCase(),
    valid_from: draft.valid_from,
    valid_to: draft.valid_to || null,
    bands: draft.bands.map((b) => ({ up_to: amountOrNull(b.up_to), percentage: toDecimalPayloadString(b.percentage) })),
    rounding_step: amountOrNull(draft.rounding_step),
    minimum_amount: amountOrNull(draft.minimum_amount),
    notes: draft.notes,
  };
}

export function RateCardDialog({ boqId, currency, line, readOnly = false, onClose, onApplied }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);

  const cards = useQuery({ queryKey: ['boq-rate-cards'], queryFn: boqApi.getRateCards });
  const run = useMutation({
    mutationFn: (step: () => Promise<unknown>) => step(),
    onMutate: () => setError(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['boq-rate-cards'] }),
    onError: (err) => setError(getErrorMessage(err)),
  });
  const act = (step: () => Promise<unknown>, done?: () => void) => run.mutate(step, { onSuccess: done });

  const valid =
    draft !== null &&
    draft.name.trim() !== '' &&
    /^[A-Za-z]{3}$/.test(draft.currency.trim()) &&
    draft.valid_from !== '' &&
    (!draft.valid_to || draft.valid_to >= draft.valid_from) &&
    tiersAreValid(draft.bands) &&
    isAmount(draft.rounding_step) &&
    isAmount(draft.minimum_amount);

  const save = () => {
    if (!draft || !valid) return;
    const body = bodyOf(draft);
    act(
      () => (draft.id ? boqApi.updateRateCard(draft.id, body) : boqApi.createRateCard(body)),
      () => setDraft(null),
    );
  };

  const setTier = (index: number, patch: Partial<Tier>) =>
    setDraft((d) => d && { ...d, bands: d.bands.map((b, i) => (i === index ? { ...b, ...patch } : b)) });

  const upTo = t('boq.rate_card_up_to', { defaultValue: 'Up to' });
  const noLimit = t('boq.rate_card_no_limit', { defaultValue: 'No limit' });
  const statusLabel: Record<RateCard['status'], string> = {
    draft: t('boq.status_draft', { defaultValue: 'Draft' }),
    reviewed: t('boq.changes_filter_reviewed', { defaultValue: 'Reviewed' }),
    withdrawn: t('files.approvals.status.withdrawn', { defaultValue: 'Withdrawn' }),
  };

  const editor = draft && (
    <div className="space-y-5">
      <WideModalSection columns={2}>
        <WideModalField label={t('common.name', { defaultValue: 'Name' })} required>
          <input className="oe-input w-full" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('temporary_works.field_issued_by', { defaultValue: 'Issued by' })}>
          <input className="oe-input w-full" value={draft.issuer} onChange={(e) => setDraft({ ...draft, issuer: e.target.value })} />
        </WideModalField>
        <WideModalField
          label={t('boq.rate_card_source', { defaultValue: 'Source (letter or tariff)' })}
          hint={t('boq.rate_card_source_hint', { defaultValue: 'Needed before the card can be reviewed.' })}
        >
          <input className="oe-input w-full" value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value })} />
        </WideModalField>
        <WideModalField label={t('boq.markup_category', { defaultValue: 'Category' })}>
          <select
            className="oe-select w-full"
            value={draft.category}
            onChange={(e) => setDraft({ ...draft, category: e.target.value })}
          >
            {CARD_CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {t(`boq.markup_${c}`, { defaultValue: c })}
              </option>
            ))}
          </select>
        </WideModalField>
        <WideModalField label={t('common.currency', { defaultValue: 'Currency' })} required>
          <input
            className="oe-input w-full"
            maxLength={3}
            value={draft.currency}
            onChange={(e) => setDraft({ ...draft, currency: e.target.value })}
          />
        </WideModalField>
        <WideModalField label={t('supplier_catalogs.f_valid_from', { defaultValue: 'Valid from' })} required>
          <input
            type="date"
            className="oe-input w-full"
            value={draft.valid_from}
            onChange={(e) => setDraft({ ...draft, valid_from: e.target.value })}
          />
        </WideModalField>
        <WideModalField label={t('supplier_catalogs.f_valid_to', { defaultValue: 'Valid to' })}>
          <input
            type="date"
            className="oe-input w-full"
            value={draft.valid_to ?? ''}
            onChange={(e) => setDraft({ ...draft, valid_to: e.target.value || null })}
          />
        </WideModalField>
        <WideModalField label={t('boq.rate_card_rounding', { defaultValue: 'Round the charge to' })}>
          <input
            inputMode="decimal"
            className="oe-input w-full"
            placeholder="0.01"
            value={draft.rounding_step}
            onChange={(e) => setDraft({ ...draft, rounding_step: e.target.value })}
          />
        </WideModalField>
        <WideModalField label={t('boq.rate_card_minimum', { defaultValue: 'Minimum charge' })}>
          <input
            inputMode="decimal"
            className="oe-input w-full"
            value={draft.minimum_amount}
            onChange={(e) => setDraft({ ...draft, minimum_amount: e.target.value })}
          />
        </WideModalField>
      </WideModalSection>

      <div>
        <p className="mb-2 text-xs text-content-tertiary">
          {t('boq.rate_card_tier_hint', { defaultValue: 'Each part of the amount is charged at the rate of its own tier.' })}
        </p>
        <table className="oe-table w-full max-w-md">
          <thead>
            <tr>
              <th>{upTo}</th>
              <th>{t('methodology.cascade.steps.rate', { defaultValue: 'Rate %' })}</th>
              <th className="w-10" />
            </tr>
          </thead>
          <tbody>
            {draft.bands.map((tier, i) => (
              <tr key={i}>
                <td>
                  <input
                    inputMode="decimal"
                    className="oe-input-sm w-full text-right"
                    placeholder={i === draft.bands.length - 1 ? noLimit : undefined}
                    aria-label={`${upTo} ${i + 1}`}
                    value={tier.up_to}
                    onChange={(e) => setTier(i, { up_to: e.target.value })}
                  />
                </td>
                <td>
                  <input
                    inputMode="decimal"
                    className="oe-input-sm w-full text-right"
                    aria-label={`% ${i + 1}`}
                    value={tier.percentage}
                    onChange={(e) => setTier(i, { percentage: e.target.value })}
                  />
                </td>
                <td>
                  <button
                    type="button"
                    disabled={draft.bands.length === 1}
                    onClick={() => setDraft({ ...draft, bands: draft.bands.filter((_, j) => j !== i) })}
                    className="text-content-tertiary hover:text-semantic-error disabled:opacity-40"
                    aria-label={t('common.delete', { defaultValue: 'Delete' })}
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setDraft({ ...draft, bands: [...draft.bands, { up_to: '', percentage: '' }] })}
        >
          <Plus size={14} /> {t('boq.rate_card_add_tier', { defaultValue: 'Add tier' })}
        </Button>
        {!valid && (
          <p className="mt-2 text-xs text-content-secondary">
            {t('boq.rate_card_incomplete', {
              defaultValue: 'Enter a name, a start date and rising tiers. Only the last tier may have no limit.',
            })}
          </p>
        )}
      </div>
    </div>
  );

  const cardRow = (card: RateCard) => (
    <li key={card.id} className="rounded-lg border border-border-light px-4 py-3" data-testid="rate-card">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-content-primary">{card.name}</span>
        <span className="text-xs text-content-tertiary">
          {t('packs.version', { defaultValue: 'Version' })} {card.version}
        </span>
        <Badge variant={card.status === 'reviewed' ? 'success' : 'neutral'}>{statusLabel[card.status]}</Badge>
        {card.in_force && <Badge variant="blue">{t('boq.rate_card_in_force', { defaultValue: 'In use today' })}</Badge>}
      </div>
      <p className="mt-1 text-xs text-content-tertiary">
        {[card.issuer, card.source].filter(Boolean).join(' · ')}
        {(card.issuer || card.source) && ' · '}
        <DateDisplay value={card.valid_from} /> – {card.valid_to ? <DateDisplay value={card.valid_to} /> : '…'}
      </p>
      <p className="mt-1 text-xs tabular-nums text-content-secondary">
        {card.bands
          .map((b) => `${b.up_to ? `${upTo} ${formatCurrency(b.up_to, card.currency)}` : noLimit}: ${b.percentage}%`)
          .join(' · ')}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        {card.in_force && !readOnly && card.currency === currency.toUpperCase() && (
          <Button
            type="button"
            size="sm"
            disabled={run.isPending}
            onClick={() =>
              act(
                () => boqApi.applyRateCard(boqId, card.id, line),
                () => {
                  onApplied();
                  onClose();
                },
              )
            }
          >
            {t('boq.rate_card_apply', { defaultValue: 'Use on this bill' })}
          </Button>
        )}
        {card.status === 'draft' && cards.data?.can_review && (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={run.isPending || !card.source}
            onClick={() => act(() => boqApi.reviewRateCard(card.id))}
          >
            {t('boq.changes_mark_reviewed', { defaultValue: 'Mark reviewed' })}
          </Button>
        )}
        {card.status === 'draft' && cards.data?.can_edit && (
          <>
            <Button type="button" size="sm" variant="ghost" onClick={() => setDraft(draftOf(card))}>
              {t('common.edit', { defaultValue: 'Edit' })}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={run.isPending}
              onClick={() => act(() => boqApi.deleteRateCard(card.id))}
            >
              {t('common.delete', { defaultValue: 'Delete' })}
            </Button>
          </>
        )}
        {card.status !== 'draft' && cards.data?.can_edit && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={run.isPending}
            onClick={() => act(async () => setDraft(draftOf(await boqApi.newRateCardVersion(card.id, today()))))}
          >
            {t('boq.rate_card_new_version', { defaultValue: 'New version' })}
          </Button>
        )}
        {card.status === 'reviewed' && cards.data?.can_review && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={run.isPending}
            onClick={() => act(() => boqApi.withdrawRateCard(card.id))}
          >
            {t('files.approvals.withdraw', { defaultValue: 'Withdraw' })}
          </Button>
        )}
      </div>
    </li>
  );

  return (
    <WideModal
      open
      onClose={onClose}
      busy={run.isPending}
      size="lg"
      testId="rate-card-dialog"
      title={t('boq.rate_cards', { defaultValue: 'Rate cards' })}
      subtitle={t('boq.rate_cards_intro', {
        defaultValue:
          "Your company's tiered rates, for example a surety's bond rates. Once reviewed, a card can be used on any bill while it is valid.",
      })}
      footer={
        draft ? (
          <>
            <Button type="button" variant="ghost" onClick={() => setDraft(null)}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
            <Button type="button" onClick={save} disabled={!valid || run.isPending}>
              {t('common.save', { defaultValue: 'Save' })}
            </Button>
          </>
        ) : (
          <Button type="button" variant="ghost" onClick={onClose}>
            {t('common.close', { defaultValue: 'Close' })}
          </Button>
        )
      }
    >
      {(error || cards.isError) && (
        <p role="alert" className="mb-3 text-sm text-semantic-error">
          {error ?? getErrorMessage(cards.error)}
        </p>
      )}
      {editor ?? (
        <div className="space-y-3">
          {cards.data?.can_edit && (
            <Button type="button" variant="secondary" size="sm" onClick={() => setDraft(blankCard(currency))}>
              <Plus size={14} /> {t('boq.rate_card_new', { defaultValue: 'New rate card' })}
            </Button>
          )}
          {cards.isLoading && <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading…' })}</p>}
          {cards.data?.items.length === 0 && (
            <p className="py-6 text-center text-sm text-content-tertiary">
              {t('boq.rate_cards_empty', { defaultValue: 'No rate cards yet. Enter the rates from your surety or insurer.' })}
            </p>
          )}
          <ul className="space-y-2">{cards.data?.items.map(cardRow)}</ul>
        </div>
      )}
    </WideModal>
  );
}
