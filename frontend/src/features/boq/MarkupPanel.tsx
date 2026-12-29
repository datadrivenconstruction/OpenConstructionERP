// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useCallback, useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { RateCardDialog } from './RateCardDialog';
import { canSettle, cardAmount, isFinalPrice, isTaxOnTop, roundMoney } from './finalPrice';
import { moneyStepOf } from './moneyStep';
import { boqApi, type Markup, type CreateMarkupData, type UpdateMarkupData } from './api';
import { fmtWithCurrency } from './boqHelpers';
import { markupRegionLabel, type MarkupRegion } from './markupRegionLabel';
import { toNum } from '@/shared/lib/money';
import { levyAdjusted } from './markupLevy';
import { needsWholeBill, wholeBillAmounts, type MarkupScope } from './scopedMarkups';
import { grossProfit, markupForTargetGp } from './grossProfit';
import { parseDecimalInput } from '@/shared/lib/parseDecimal';
import { useToastStore } from '@/stores/useToastStore';
import clsx from 'clsx';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { ConfirmDialog } from '@/shared/ui';
import {
  ChevronDown,
  Plus,
  Trash2,
  Globe,
  GripVertical,
  Layers,
} from 'lucide-react';

/**
 * Regional templates. `code` must match backend DEFAULT_MARKUP_TEMPLATES keys;
 * the name shown is worked out in the reader's language by markupRegionLabel.
 */
const REGIONS: MarkupRegion[] = [
  // Europe
  { code: 'DACH', flag: '\ud83c\udde9\ud83c\uddea', countries: ['DE', 'AT', 'CH'], standard: 'VOB/HOAI' },
  { code: 'UK', flag: '\ud83c\uddec\ud83c\udde7', countries: ['GB'], standard: 'NRM/RICS' },
  { code: 'FR', flag: '\ud83c\uddeb\ud83c\uddf7', standard: 'Déboursé sec' },
  { code: 'ES', flag: '\ud83c\uddea\ud83c\uddf8', standard: 'CTE' },
  // Italy has two stacks. A regional price list rate already includes general
  // expenses and profit, so the price-list stack adds only safety and VAT; the
  // price-analysis stack (backend key IT) adds them on top.
  {
    code: 'IT_PREZZARIO',
    flag: '\ud83c\uddee\ud83c\uddf9',
    standard: 'Prezzario',
    labelKey: 'boq.markup_region.it_price_list',
    labelDefault: 'Italy, per price list',
    hintKey: 'boq.markup_region.it_price_list_hint',
    hintDefault: 'Price list rates already include general expenses and profit, so only safety costs and VAT are added.',
  },
  {
    code: 'IT',
    flag: '\ud83c\uddee\ud83c\uddf9',
    standard: 'Analisi prezzi',
    labelKey: 'boq.markup_region.it_price_analysis',
    labelDefault: 'Italy, per price analysis',
    hintKey: 'boq.markup_region.it_price_analysis_hint',
    hintDefault: 'For rates built from a price analysis: adds general expenses 15%, profit 10%, safety costs and VAT.',
  },
  { code: 'NL', flag: '\ud83c\uddf3\ud83c\uddf1', standard: 'STABU' },
  { code: 'PL', flag: '\ud83c\uddf5\ud83c\uddf1', standard: 'KNR' },
  { code: 'BE', flag: '\ud83c\udde7\ud83c\uddea', standard: 'BSAB' },
  { code: 'CZ', flag: '\ud83c\udde8\ud83c\uddff', standard: 'TSP' },
  { code: 'HR', flag: '\ud83c\udded\ud83c\uddf7', standard: 'Tro\u0161kovnik' },
  { code: 'RO', flag: '\ud83c\uddf7\ud83c\uddf4', standard: 'DevGen' },
  { code: 'GR', flag: '\ud83c\uddec\ud83c\uddf7', standard: 'ATOE' },
  { code: 'HU', flag: '\ud83c\udded\ud83c\uddfa', standard: 'TERC' },
  { code: 'UA', flag: '\ud83c\uddfa\ud83c\udde6', standard: '\u041a\u041d\u0423' },
  { code: 'PT', flag: '\ud83c\uddf5\ud83c\uddf9', standard: 'ProNIC' },
  { code: 'NORDIC', flag: '\ud83c\uddf8\ud83c\uddea', countries: ['DK', 'FI', 'NO', 'SE'], standard: 'AB 04' },
  // Americas
  { code: 'US', flag: '\ud83c\uddfa\ud83c\uddf8', standard: 'MasterFormat/AIA' },
  { code: 'CA', flag: '\ud83c\udde8\ud83c\udde6', standard: 'CCDC' },
  { code: 'BR', flag: '\ud83c\udde7\ud83c\uddf7', standard: 'TCU/SINAPI' },
  { code: 'AR', flag: '\ud83c\udde6\ud83c\uddf7', standard: 'CAC' },
  { code: 'CL', flag: '\ud83c\udde8\ud83c\uddf1', standard: 'CDT' },
  { code: 'CO', flag: '\ud83c\udde8\ud83c\uddf4', standard: 'NTC' },
  { code: 'PE', flag: '\ud83c\uddf5\ud83c\uddea', standard: 'CAPECO' },
  // Asia-Pacific
  { code: 'CN', flag: '\ud83c\udde8\ud83c\uddf3', standard: 'GB50500' },
  { code: 'IN', flag: '\ud83c\uddee\ud83c\uddf3', standard: 'CPWD' },
  { code: 'JP', flag: '\ud83c\uddef\ud83c\uddf5', standard: 'MLIT' },
  { code: 'KR', flag: '\ud83c\uddf0\ud83c\uddf7', standard: 'KICT' },
  { code: 'AU', flag: '\ud83c\udde6\ud83c\uddfa', standard: 'AIQS' },
  { code: 'NZ', flag: '\ud83c\uddf3\ud83c\uddff', standard: 'NZIQS' },
  { code: 'SG', flag: '\ud83c\uddf8\ud83c\uddec', standard: 'BCA' },
  { code: 'MY', flag: '\ud83c\uddf2\ud83c\uddfe', standard: 'JKR' },
  { code: 'TH', flag: '\ud83c\uddf9\ud83c\udded', standard: 'EIT' },
  { code: 'ID', flag: '\ud83c\uddee\ud83c\udde9', standard: 'SNI' },
  { code: 'PH', flag: '\ud83c\uddf5\ud83c\udded', standard: 'DPWH' },
  { code: 'VN', flag: '\ud83c\uddfb\ud83c\uddf3', standard: 'BXD' },
  // Middle East / Africa
  { code: 'GULF', flag: '\ud83c\udde6\ud83c\uddea', labelKey: 'boq.markup_region.gulf', labelDefault: 'Gulf states', standard: 'FIDIC' },
  // The Gulf lines at Saudi VAT (15 since 2020-07-01) rather than the Gulf 5.
  { code: 'SA', flag: '\ud83c\uddf8\ud83c\udde6', standard: 'FIDIC' },
  { code: 'IL', flag: '\ud83c\uddee\ud83c\uddf1', standard: 'SI' },
  { code: 'TR', flag: '\ud83c\uddf9\ud83c\uddf7', standard: 'BIB' },
  { code: 'NG', flag: '\ud83c\uddf3\ud83c\uddec', standard: 'BQSM' },
  { code: 'ZA', flag: '\ud83c\uddff\ud83c\udde6', standard: 'ASAQS' },
  { code: 'KE', flag: '\ud83c\uddf0\ud83c\uddea', standard: 'IQSK' },
  { code: 'MA', flag: '\ud83c\uddf2\ud83c\udde6', standard: 'BPU' },
  // CIS
  { code: 'RU', flag: '\ud83c\uddf7\ud83c\uddfa', standard: '\u0413\u042d\u0421\u041d' },
  // Generic
  { code: 'DEFAULT', flag: '\ud83c\udf10', labelKey: 'boq.markup_region.generic', labelDefault: 'Generic international', standard: '' },
];

const CATEGORY_COLORS: Record<string, string> = {
  overhead: 'bg-blue-100 text-blue-700 dark:text-blue-300 dark:bg-blue-900/30',
  profit: 'bg-semantic-success-bg text-semantic-success',
  tax: 'bg-semantic-warning-bg text-semantic-warning',
  contingency: 'bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-300',
  insurance: 'bg-purple-100 text-purple-700 dark:bg-purple-900/30 dark:text-purple-300',
  bond: 'bg-pink-100 text-pink-700 dark:bg-pink-900/30 dark:text-pink-300',
  tender_adjustment: 'bg-teal-100 text-teal-700 dark:bg-teal-900/30 dark:text-teal-300',
  other: 'bg-surface-secondary text-content-secondary',
};

/** The category a markup's name implies (profit, overhead, contingency, tax, insurance, bond), or null. */
export function markupCategoryFromName(name: string): (typeof CATEGORIES)[number] | null {
  const n = name.toLowerCase();
  if (/profit|margin|gewinn|wagnis|прибыль|marge/.test(n)) return 'profit';
  if (/contingenc|reserve|risk|unvorhergesehen|непредвид|резерв/.test(n)) return 'contingency';
  if (/\b(tax|vat|gst|hst|sales tax)\b|mwst|ust|ндс|налог/.test(n)) return 'tax';
  if (/insurance|versicherung|страхов/.test(n)) return 'insurance';
  if (/\bbond\b|bürgschaft|гарант/.test(n)) return 'bond';
  if (/overhead|general conditions|gemeinkosten|bgk|agk|накладн/.test(n)) return 'overhead';
  return null;
}

const CATEGORIES = ['overhead', 'profit', 'tax', 'contingency', 'insurance', 'bond', 'tender_adjustment', 'other'] as const;

/**
 * Charge each tranche of `base` at its own band rate and add them up.
 *
 * Mirrors `_banded_amount` in `backend/app/modules/boq/service.py`, which is
 * the authority. Progressive, not flat: a base of 1,500,000 against "first
 * 1,000,000 at 2.5 %, rest at 1 %" pays 25,000 on the first million and 5,000
 * on the remainder. A base sitting exactly on a band edge belongs entirely to
 * the lower band, the way a card that says "up to" reads.
 *
 * The card is user data arriving as JSON, so an entry this cannot read is
 * dropped rather than allowed to make the whole panel render nothing.
 */
export function bandedAmount(base: number, metadata: unknown): number {
  if (!metadata || typeof metadata !== 'object') return 0;
  const raw = (metadata as Record<string, unknown>).bands;
  if (!Array.isArray(raw)) return 0;
  const { rounding_step: step, minimum_amount: minimum } = metadata as Record<string, unknown>;
  if (step || minimum) {
    return cardAmount(base, { markup_type: 'banded', metadata: metadata as Record<string, unknown> });
  }

  // Bands arrive as JSON of unknown shape, so numbers are read defensively
  // rather than through ``toNum``, which is typed for wire money fields.
  const num = (v: unknown): number | null => {
    const n = typeof v === 'number' ? v : Number(String(v));
    return Number.isFinite(n) ? n : null;
  };

  const bands: { ceiling: number | null; rate: number }[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== 'object') continue;
    const row = entry as Record<string, unknown>;
    const rate = num(row.percentage ?? 0);
    if (rate === null) continue;
    const rawCeiling = row.up_to;
    if (rawCeiling === null || rawCeiling === undefined || String(rawCeiling).trim() === '') {
      bands.push({ ceiling: null, rate });
      continue;
    }
    const ceiling = num(rawCeiling);
    if (ceiling === null) continue;
    bands.push({ ceiling, rate });
  }

  // Ceilings ascending, the open-ended band last however it was written.
  bands.sort((a, b) => {
    if (a.ceiling === null) return b.ceiling === null ? 0 : 1;
    if (b.ceiling === null) return -1;
    return a.ceiling - b.ceiling;
  });

  let total = 0;
  let lower = 0;
  for (const { ceiling, rate } of bands) {
    const top = ceiling === null ? base : Math.min(base, ceiling);
    if (top <= lower) continue;
    total += ((top - lower) * rate) / 100;
    lower = top;
    if (lower >= base) break;
  }
  return total;
}

interface SectionEntry {
  id: string;
  ordinal: string;
  description: string;
}

interface MarkupPanelProps {
  boqId: string;
  markups: Markup[];
  directCost: number;
  currencySymbol: string;
  currencyCode: string;
  locale: string;
  fmt: Intl.NumberFormat;
  /**
   * Bumped by the host (the toolbar "Markups / OH&P" jump) to force this
   * panel open. The panel is collapsible and defaults open; bumping the
   * signal re-expands it after a manual collapse so the jump always lands
   * on visible content.
   */
  openSignal?: number;
  /** Available sections for scoping markups to a specific section. */
  sections?: SectionEntry[];
  /** The bill's `metadata.priced_from_published_rates`: its rates already contain overhead and profit. */
  pricedFromPublishedRates?: boolean;
  /** The bill's `metadata.tax_included_in_prices`: unit prices already contain the sales tax or VAT. */
  taxIncludedInPrices?: boolean;
  /** Direct cost already carrying its tax (``metadata.tax_inclusive`` lines); kept out of every tax line's base. */
  taxInclusiveCost?: number;
  /** The bill's positions as the markup cascade sees them; a section-scoped line prices only its section. */
  scope?: MarkupScope;
  readOnly?: boolean;
  /** The project's ISO country; its template is listed first. */
  countryCode?: string | null;
}

/** Regions with the ones that stand for ``country`` first, the rest in their usual order. */
export function regionsForCountry(regions: MarkupRegion[], country: string | null | undefined): MarkupRegion[] {
  const cc = (country ?? '').trim().toUpperCase();
  if (!cc) return regions;
  const own = regions.filter((r) => r.code === cc || (r.countries ?? []).includes(cc));
  return [...own, ...regions.filter((r) => !own.includes(r))];
}

interface EditState {
  markupId: string;
  field: 'name' | 'percentage' | 'category';
  value: string;
}

export function MarkupPanel({ boqId, markups, directCost, currencySymbol, currencyCode, locale, fmt, openSignal, sections, pricedFromPublishedRates = false, taxIncludedInPrices = false, taxInclusiveCost = 0, scope, readOnly = false, countryCode = null }: MarkupPanelProps) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const [isOpen, setIsOpen] = useState(true);
  const [editState, setEditState] = useState<EditState | null>(null);
  const [showRegionMenu, setShowRegionMenu] = useState(false);
  const [targetGp, setTargetGp] = useState('');
  // The dialog adds a line, or replaces the rates of the line it was opened from.
  const [rateCardsFor, setRateCardsFor] = useState<Markup | 'new' | null>(null);
  const { confirm, ...confirmProps } = useConfirm();
  const regions = useMemo(() => regionsForCountry(REGIONS, countryCode), [countryCode]);

  // Re-expand when the host bumps openSignal (toolbar "Markups / OH&P" jump).
  // Ignore the initial 0 so a user who manually collapsed the panel is not
  // re-opened on mount.
  useEffect(() => {
    if (openSignal && openSignal > 0) setIsOpen(true);
  }, [openSignal]);

  const invalidate = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['boq-markups', boqId] });
    queryClient.invalidateQueries({ queryKey: ['boq', boqId] });
    queryClient.invalidateQueries({ queryKey: ['boq-cost-breakdown', boqId] });
  }, [queryClient, boqId]);

  const publishedRatesMutation = useMutation({
    mutationFn: (next: boolean) => boqApi.update(boqId, { metadata: { priced_from_published_rates: next } }),
    onSuccess: invalidate,
  });

  const taxIncludedMutation = useMutation({
    mutationFn: (next: boolean) => boqApi.update(boqId, { metadata: { tax_included_in_prices: next } }),
    onSuccess: invalidate,
  });

  const addMutation = useMutation({
    mutationFn: (data: CreateMarkupData) => boqApi.addMarkup(boqId, data),
    onSuccess: () => {
      invalidate();
      addToast({ type: 'success', title: t('boq.markup_added', { defaultValue: 'Markup added' }) });
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('boq.markup_add_failed', { defaultValue: 'Failed to add markup' }), message: err.message });
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ markupId, data }: { markupId: string; data: UpdateMarkupData }) =>
      boqApi.updateMarkup(boqId, markupId, data),
    onSuccess: () => invalidate(),
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('boq.markup_update_failed', { defaultValue: 'Failed to update markup' }), message: err.message });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (markupId: string) => boqApi.deleteMarkup(boqId, markupId),
    onSuccess: () => {
      invalidate();
      addToast({ type: 'success', title: t('boq.markup_deleted', { defaultValue: 'Markup deleted' }) });
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('boq.markup_delete_failed', { defaultValue: 'Failed to delete markup' }), message: err.message });
    },
  });

  const applyDefaultsMutation = useMutation({
    mutationFn: (region: string) => boqApi.applyDefaults(boqId, region),
    onSuccess: () => {
      invalidate();
      setShowRegionMenu(false);
      addToast({ type: 'success', title: t('boq.template_applied', { defaultValue: 'Regional template applied' }) });
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('boq.apply_defaults_failed', { defaultValue: 'Failed to apply template' }), message: err.message });
    },
  });

  // Cascading calculation, used both for the per-row Amount column and for the
  // toggle flash so the flash matches what a row actually contributes (fixed
  // amounts and cumulative bases included). Memoised so the toggle handler can
  // read a row's real contribution without recomputing. Defensive against
  // malformed server payloads - Apply-Regional-Template used to crash the panel
  // when a markup came back without a numeric percentage.
  //
  // TWO PRODUCERS, NAMED. This cascade is a line-for-line mirror of the
  // authoritative server one, ``_calculate_markup_amounts`` in
  // ``backend/app/modules/boq/service.py`` (running sum, ``cumulative``/
  // ``subtotal`` on direct cost + preceding markups, ``fixed`` taking
  // ``fixed_amount``, inactive rows contributing zero). The SERVER IS
  // AUTHORITATIVE - ``GET /boqs/{id}/cost-breakdown/`` returns exactly
  // ``directCost + Σ(every active markup)`` as ``grand_total``, and that is
  // what the toolbar's Grand-Total card and the Cost Breakdown panel print.
  // It is duplicated here only because the panel needs a per-markup amount
  // keyed by markup id, which the server payload does not carry, and because
  // the toggle flash has to react before the round-trip lands. Change one, and
  // change the other.
  //
  // Two of the four markup types are mirrored with local arithmetic and two
  // are not, and the difference is about what the browser can honestly know.
  // ``percentage`` and ``fixed`` are reproduced outright. ``banded`` is too,
  // because the rate card travels on the row. ``escalation`` is NOT: the
  // factor comes from a cost-index series the browser does not hold, so the
  // server resolves it once and sends it on the row as ``escalation_factor``
  // and this block multiplies. Do not add a period lookup here.
  //
  // The cascade matches; the INPUT need not. ``directCost`` here is the
  // editor's live sum (``resourceAwareTotalInBase``, which trusts a position's
  // stored ``total`` whenever its resources are all base-currency), while the
  // server re-derives direct cost from the resources themselves and so heals a
  // stale stored ``total``. When those two disagree, so will this figure and
  // the server's - the server wins, and the gap is a direct-cost bug upstream
  // of this block, not a markup bug inside it.
  //
  // What this sum is NOT is a *net* total: it runs over every active markup,
  // ``category === 'tax'`` included, so with any of the 13 regional templates
  // applied it is the gross figure. It used to be labelled "Net Total", which
  // put a second, VAT-inclusive "Net Total" on the same screen as the grid
  // footer's real one. Net-of-tax lives in exactly one place now: the grid
  // footer in ``BOQEditorPage`` (``markupTotals`` filters ``category !== 'tax'``).
  const { calcMap, grandTotal, calculated } = useMemo(() => {
    const list = Array.isArray(markups) ? markups : [];
    const step = moneyStepOf(currencyCode);
    if (needsWholeBill(list, scope)) {
      // Section-scoped lines and charges on the final price: priced as the server does.
      const amounts = wholeBillAmounts(list, directCost, scope && { ...scope, moneyStep: step }, taxInclusiveCost);
      const countsAll = list.some(isFinalPrice);
      let total = directCost;
      const scoped = list
        .filter((m) => m && m.is_active !== false)
        .map((m) => {
          const amount = amounts.get(m.id) ?? 0;
          if (countsAll || (m.metadata ?? {}).not_compounded !== true) total += amount;
          return { id: m.id, amount };
        });
      return { calcMap: new Map(scoped.map((c) => [c.id, c.amount])), grandTotal: total, calculated: scoped };
    }
    let running = directCost;
    const calculated = (Array.isArray(markups) ? markups : [])
      .filter((m) => m && m.is_active !== false)
      .map((m) => {
        let amount = 0;
        const pct = typeof m.percentage === 'number' && Number.isFinite(m.percentage) ? m.percentage : 0;
        const exempt = m.category === 'tax' ? taxInclusiveCost : 0;
        const base = (m.apply_to === 'cumulative' || m.apply_to === 'subtotal' ? running : directCost) - exempt;
        if (m.markup_type === 'fixed') {
          // fixed_amount arrives as a Decimal-as-string ("500.00"), so a
          // ``typeof === 'number'`` guard rejected it and rendered every fixed
          // markup as 0. Coerce through the shared money primitive instead.
          amount = toNum(m.fixed_amount);
        } else if (m.markup_type === 'banded') {
          // A bond's rate card, charged tranche by tranche. This one IS mirrored
          // locally because the card is on the row: no server round-trip and no
          // date arithmetic involved, just the same progressive sum.
          amount = bandedAmount(base, m.metadata);
        } else if (m.markup_type === 'escalation') {
          // The factor is resolved server-side from the cost-index series and
          // arrives on the row. The browser must NOT work one out: it holds no
          // series, and a second implementation of the period lookup is exactly
          // what the backend went out of its way not to have. A line with no
          // factor is worth nothing here, which is what the server reports too.
          const factor = toNum(m.escalation_factor ?? 0);
          amount = factor > 0 ? base * (factor - 1) : 0;
        } else if (m.apply_to === 'cumulative' || m.apply_to === 'subtotal') {
          // The backend treats 'subtotal' identically to 'cumulative' (base =
          // direct cost + the markups before it); GAEB import persists tax
          // markups as 'subtotal', so basing it on directCost here would
          // under-state the Amount column and the grand total against the server.
          amount = (running - exempt) * (pct / 100);
        } else {
          amount = (directCost - exempt) * (pct / 100);
        }
        const levy = levyAdjusted(m.metadata, base, amount);
        // Rounded as printed, and the rounded figure is what a later line is charged on.
        amount = roundMoney(levy.amount, step);
        if (levy.compounds) running += amount;
        return { id: m.id, amount };
      });
    return { calcMap: new Map(calculated.map((c) => [c.id, c.amount])), grandTotal: running, calculated };
  }, [markups, directCost, taxInclusiveCost, scope, currencyCode]);

  const hasFinalPrice = markups.some(isFinalPrice);
  const finalPriceSolvable = !hasFinalPrice || canSettle(markups);
  const finalPrice = markups.reduce((rest, m) => (isTaxOnTop(m) ? rest - (calcMap.get(m.id) ?? 0) : rest), grandTotal);

  const gp = useMemo(() => {
    const byId = new Map((Array.isArray(markups) ? markups : []).map((m) => [m.id, m]));
    const nonTax = calculated.reduce((sum, c) => (byId.get(c.id)?.category === 'tax' ? sum : sum + c.amount), 0);
    return grossProfit(directCost, nonTax);
  }, [calculated, markups, directCost]);
  const targetMarkup = markupForTargetGp(parseDecimalInput(targetGp) ?? Number.NaN);

  const handleAddMarkup = useCallback(() => {
    addMutation.mutate({
      name: t('boq.new_markup', { defaultValue: 'New Markup' }),
      percentage: 5,
      category: 'overhead',
      sort_order: markups.length,
    });
  }, [addMutation, markups.length, t]);

  const handleToggleActive = useCallback(
    (markup: Markup) => {
      // Impact for the brief visual flash. Prefer the exact cascade amount the
      // panel already computed for this row (this respects fixed_amount markups
      // and cumulative bases); fall back to a flat estimate only when the row is
      // currently inactive and therefore absent from the cascade map.
      let impact = calcMap.get(markup.id);
      if (impact === undefined) {
        if (markup.markup_type === 'fixed') {
          // Decimal-as-string wire value; coerce instead of a typeof guard.
          impact = toNum(markup.fixed_amount);
        } else if (markup.markup_type === 'banded') {
          impact = bandedAmount(directCost, markup.metadata);
        } else if (markup.markup_type === 'escalation') {
          const factor = toNum(markup.escalation_factor ?? 0);
          impact = factor > 0 ? directCost * (factor - 1) : 0;
        } else {
          const pct = markup.percentage ?? 0;
          impact = directCost * (pct / 100);
        }
      }
      const sign = markup.is_active ? '-' : '+';
      updateMutation.mutate(
        { markupId: markup.id, data: { is_active: !markup.is_active } },
        {
          onSuccess: () => {
            if (impact > 0) {
              const formatted = fmt.format(impact);
              const msg = `${sign}${currencySymbol}${formatted} (${markup.name})`;
              // Brief inline feedback via data attribute (consumed by CSS animation)
              const el = document.querySelector(`[data-markup-id="${markup.id}"]`);
              if (el) {
                el.setAttribute('data-delta', msg);
                setTimeout(() => el.removeAttribute('data-delta'), 3000);
              }
            }
          },
        },
      );
    },
    [updateMutation, directCost, calcMap, fmt, currencySymbol],
  );

  const handleStartEdit = useCallback((markupId: string, field: 'name' | 'percentage' | 'category', value: string) => {
    setEditState({ markupId, field, value });
  }, []);

  const handleCommitEdit = useCallback(() => {
    if (!editState) return;
    const { markupId, field, value } = editState;

    if (field === 'name') {
      // A markup still on the default category takes the one its new name says.
      const current = (Array.isArray(markups) ? markups : []).find((m) => m.id === markupId);
      const inferred = markupCategoryFromName(value);
      const data = inferred && current?.category === 'overhead' && inferred !== 'overhead' ? { name: value, category: inferred } : { name: value };
      updateMutation.mutate({ markupId, data });
    } else if (field === 'percentage') {
      const num = parseDecimalInput(value);
      // A tender premium (+) or rebate (-) on a schedule of rates may be negative.
      const signed = (Array.isArray(markups) ? markups : []).some(
        (m) => m.id === markupId && m.category === 'tender_adjustment',
      );
      if (num === null || num < (signed ? -100 : 0) || num > 100) {
        // Keep the editor open and explain, rather than silently reverting the
        // typed value with no feedback (a number input's min/max does not block
        // out-of-range typing).
        addToast({
          type: 'error',
          title: signed
            ? t('boq.markup_pct_invalid_signed_title', {
                defaultValue: 'Enter a percentage from -100 to 100 (negative = below the schedule of rates)',
              })
            : t('boq.markup_pct_invalid_title', {
                defaultValue: 'Enter a percentage from 0 to 100',
              }),
          message: t('boq.markup_pct_invalid_msg', {
            defaultValue: 'The markup percentage must be a number between 0 and 100.',
          }),
        });
        return; // leave editState intact so the field stays editable
      }
      updateMutation.mutate({ markupId, data: { percentage: num } });
    } else if (field === 'category') {
      updateMutation.mutate({ markupId, data: { category: value } });
    }
    setEditState(null);
  }, [editState, updateMutation, addToast, t, markups]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Enter') handleCommitEdit();
      if (e.key === 'Escape') setEditState(null);
    },
    [handleCommitEdit],
  );

  const categoryLabel = (cat: string) => {
    const key = `boq.markup_${cat}`;
    return t(key, { defaultValue: cat.charAt(0).toUpperCase() + cat.slice(1) });
  };

  /**
   * What goes in the rate column for a line that has no single percentage.
   *
   * An escalation shows what the index actually did, because that is the
   * number an estimator wants to see and it is not one they can type. A banded
   * line shows how many tranches its card has, since no single figure is
   * honest for it. A fixed line has a rate of nothing at all.
   */
  const rateLabel = (markup: Markup): string => {
    if (markup.markup_type === 'escalation') {
      const factor = toNum(markup.escalation_factor ?? 0);
      if (!(factor > 0)) return t('boq.markup_escalation_unresolved', { defaultValue: 'no index' });
      const movement = (factor - 1) * 100;
      return `${movement >= 0 ? '+' : ''}${fmt.format(movement)}%`;
    }
    if (markup.markup_type === 'banded') {
      const bands = Array.isArray((markup.metadata as Record<string, unknown> | undefined)?.bands)
        ? ((markup.metadata as Record<string, unknown>).bands as unknown[]).length
        : 0;
      return t('boq.markup_band_count', { count: bands, defaultValue: '{{count}} bands' });
    }
    return '—';
  };

  /** The tiers of a line's own rate card, one per row, for the hover text. */
  const bandsText = (markup: Markup): string => {
    const bands = (markup.metadata as { bands?: Array<{ up_to?: string | number | null; percentage?: string | number }> })?.bands;
    return (Array.isArray(bands) ? bands : [])
      .map((band) => {
        const limit = band.up_to
          ? `${t('boq.rate_card_up_to', { defaultValue: 'Up to' })} ${fmt.format(toNum(band.up_to))}`
          : t('boq.rate_card_no_limit', { defaultValue: 'No limit' });
        return `${limit}: ${band.percentage ?? 0}%`;
      })
      .join('\n');
  };

  /** What a line is charged on. A tax or a section line cannot be part of the final price. */
  const baseSelect = (markup: Markup) => {
    if (markup.markup_type === 'fixed') return <span className="text-content-tertiary">—</span>;
    const canBeFinal =
      markup.apply_to === 'final_price' ||
      ((markup.markup_type === 'percentage' || markup.markup_type === 'banded') &&
        markup.category !== 'tax' &&
        markup.category !== 'tender_adjustment' &&
        !markup.scope_position_id);
    return (
      <select
        value={markup.apply_to === 'subtotal' ? 'cumulative' : markup.apply_to}
        onChange={(e) => updateMutation.mutate({ markupId: markup.id, data: { apply_to: e.target.value } })}
        disabled={readOnly || updateMutation.isPending}
        aria-label={t('boq.markup_base', { defaultValue: 'Calculated on' })}
        title={canBeFinal ? undefined : finalPriceRule}
        className="oe-select-sm"
        data-testid="markup-base"
      >
        <option value="direct_cost">{t('boq.direct_cost', { defaultValue: 'Direct Cost' })}</option>
        <option value="cumulative">{t('methodology.preview.col_running', { defaultValue: 'Running total' })}</option>
        <option value="final_price" disabled={!canBeFinal}>
          {t('boq.markup_base_final', { defaultValue: 'Final price, itself included' })}
        </option>
      </select>
    );
  };
  const finalPriceRule = t('boq.markup_base_final_rule', {
    defaultValue:
      'Only a percentage or a rate card for the whole bill can be charged on the final price. Taxes are added below it.',
  });

  const rateCardOf = (markup: Markup) => {
    const card = markup.metadata?.rate_card as Record<string, unknown> | undefined;
    if (!card?.name) return null;
    return (
      <span
        className="block text-2xs text-content-tertiary truncate"
        title={[card.issuer, card.source, card.valid_from, card.valid_to].filter(Boolean).join(' · ')}
        data-testid="markup-rate-card"
      >
        {t('boq.rate_card_from', {
          defaultValue: 'Rates from {{name}}, version {{version}}',
          name: String(card.name),
          version: String(card.version ?? ''),
        })}
        {card.source ? ` · ${String(card.source)}` : ''}
      </span>
    );
  };

  return (
    <div id="boq-markups-panel" className="mt-4 rounded-xl border border-border-light bg-surface-elevated shadow-xs scroll-mt-28">
      {/* Header */}
      <button
        onClick={() => setIsOpen(!isOpen)}
        aria-expanded={isOpen}
        aria-label={t('boq.markups_title', { defaultValue: 'Markups & Overheads' })}
        className="flex w-full items-center justify-between px-5 py-3 text-left hover:bg-surface-secondary/50 transition-colors"
      >
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-content-primary">
            {t('boq.markups_title', { defaultValue: 'Markups & Overheads' })}
          </span>
          {markups.length > 0 && (
            <span className="text-2xs text-content-tertiary bg-surface-secondary rounded-full px-2 py-0.5">
              {markups.length}
            </span>
          )}
        </div>
        <ChevronDown
          size={16}
          className={clsx(
            'text-content-tertiary transition-transform duration-150',
            !isOpen && '-rotate-90',
          )}
        />
      </button>

      {isOpen && (
        <div className="border-t border-border-light">
          <label className="flex items-start gap-2 px-5 py-2.5 text-sm text-content-primary border-b border-border-light">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={pricedFromPublishedRates}
              disabled={readOnly || publishedRatesMutation.isPending}
              onChange={(e) => publishedRatesMutation.mutate(e.target.checked)}
              data-testid="priced-from-published-rates"
            />
            <span>
              {t('boq.priced_from_published_rates', { defaultValue: 'Prices are published unit prices' })}
              <span className="block text-xs text-content-tertiary">
                {t('boq.priced_from_published_rates_hint', {
                  defaultValue: 'They already contain overhead and profit. Validation warns if a markup adds them again.',
                })}
              </span>
            </span>
          </label>
          <label className="flex items-start gap-2 px-5 py-2.5 text-sm text-content-primary border-b border-border-light">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={taxIncludedInPrices}
              disabled={readOnly || taxIncludedMutation.isPending}
              onChange={(e) => taxIncludedMutation.mutate(e.target.checked)}
              data-testid="tax-included-in-prices"
            />
            <span>
              {t('boq.tax_included_in_prices', { defaultValue: 'Tax included in prices' })}
              <span className="block text-xs text-content-tertiary">
                {t('boq.tax_included_in_prices_hint', {
                  defaultValue: "Unit prices already contain sales tax or VAT. The printed bill then shows 'included' instead of a 0% tax line.",
                })}
              </span>
            </span>
          </label>
          {/* Toolbar: Regional template + Add */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-2.5 bg-surface-secondary/30">
            {/* Regional template dropdown */}
            <div className="relative">
              <button
                onClick={() => setShowRegionMenu(!showRegionMenu)}
                aria-expanded={showRegionMenu}
                aria-haspopup="true"
                aria-label={t('boq.apply_template', { defaultValue: 'Apply Regional Template' })}
                className="flex items-center gap-1.5 text-xs text-content-secondary hover:text-content-primary transition-colors rounded-md px-2 py-1.5 hover:bg-surface-secondary"
              >
                <Globe size={14} className="shrink-0" />
                <span className="whitespace-nowrap">{t('boq.apply_template', { defaultValue: 'Apply Regional Template' })}</span>
                <ChevronDown size={12} className="shrink-0" />
              </button>
              {showRegionMenu && (
                <div className="absolute top-full left-0 mt-1 z-20 min-w-[280px] max-h-[400px] overflow-y-auto rounded-lg border border-border-light bg-surface-elevated shadow-lg py-1">
                  {regions.map((region) => (
                    <button
                      key={region.code}
                      onClick={async () => {
                        setShowRegionMenu(false);
                        // In-app dialog: a native confirm() the browser suppresses returned false and the click did nothing.
                        if (
                          markups.length > 0 &&
                          !(await confirm({
                            title: t('boq.apply_template', { defaultValue: 'Apply Regional Template' }),
                            message: t('boq.confirm_replace_markups', { defaultValue: 'This will replace existing markups. Continue?' }),
                            confirmLabel: t('boq.replace_markups_action', { defaultValue: 'Replace markups' }),
                          }))
                        ) {
                          return;
                        }
                        applyDefaultsMutation.mutate(region.code);
                      }}
                      disabled={applyDefaultsMutation.isPending}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-surface-secondary transition-colors flex items-center gap-2"
                    >
                      <span className="text-base leading-none">{region.flag}</span>
                      <div className="min-w-0">
                        <div className="text-content-primary font-medium truncate">
                          {markupRegionLabel(region, i18n.language, t)}
                        </div>
                        {region.standard && (
                          <div className="text-2xs text-content-tertiary">{region.standard}</div>
                        )}
                        {region.hintKey && (
                          <div className="text-2xs text-content-tertiary whitespace-normal max-w-[260px]">
                            {t(region.hintKey, { defaultValue: region.hintDefault ?? '' })}
                          </div>
                        )}
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={handleAddMarkup}
                disabled={addMutation.isPending}
                aria-label={t('boq.add_markup', { defaultValue: 'Add Markup' })}
                className="flex items-center gap-1.5 text-xs font-medium text-oe-blue-text hover:text-oe-blue-text transition-colors rounded-md px-2 py-1.5 hover:bg-oe-blue-subtle whitespace-nowrap"
              >
                <Plus size={14} className="shrink-0" />
                <span>{t('boq.add_markup', { defaultValue: 'Add Markup' })}</span>
              </button>
              <button
                onClick={() => setRateCardsFor('new')}
                className="flex items-center gap-1.5 text-xs text-content-secondary hover:text-content-primary transition-colors rounded-md px-2 py-1.5 hover:bg-surface-secondary whitespace-nowrap"
              >
                <Layers size={14} className="shrink-0" />
                <span>{t('boq.rate_cards', { defaultValue: 'Rate cards' })}</span>
              </button>
              {sections && sections.length > 0 && (
                <select
                  onChange={(e) => {
                    if (!e.target.value) return;
                    const sec = sections.find((s) => s.id === e.target.value);
                    addMutation.mutate({
                      name: `${t('boq.new_markup', { defaultValue: 'New Markup' })} (${sec?.ordinal ?? ''})`,
                      percentage: 5,
                      category: 'overhead',
                      sort_order: markups.length,
                      scope_position_id: e.target.value,
                    });
                    e.target.value = '';
                  }}
                  className="h-7 rounded-md border border-border bg-surface-primary px-1.5 text-2xs text-content-tertiary focus:outline-none focus:ring-1 focus:ring-oe-blue"
                  defaultValue=""
                  title={t('boq.add_scoped_markup', { defaultValue: 'Add markup for section' })}
                >
                  <option value="" disabled>{t('boq.scope_to_section', { defaultValue: 'Scope to section...' })}</option>
                  {sections.map((sec) => (
                    <option key={sec.id} value={sec.id}>{sec.ordinal} {sec.description}</option>
                  ))}
                </select>
              )}
            </div>
          </div>

          {/* An imported bill with deductions (detrazioni): a percentage on
              direct cost is taken on the works before deductions. The import
              puts the deductions line first, so subtotal is the net base. */}
          {markups.some((m) => !m.scope_position_id && m.metadata?.role === 'import_deductions') &&
            markups.some(
              (m) => m.is_active && m.markup_type === 'percentage' && m.apply_to === 'direct_cost',
            ) && (
              <div className="px-5 py-2 text-xs text-content-secondary bg-surface-secondary/30 border-t border-border-light">
                {t('boq.markup_deductions_base_hint', {
                  defaultValue:
                    'This bill has deductions. A percentage on direct cost is taken on the works before deductions. To take it on the net amount, place it right after the deductions line with base subtotal.',
                })}
              </div>
            )}

          {hasFinalPrice && (
            <div
              data-testid="final-price-note"
              className={clsx(
                'px-5 py-2 text-xs border-t border-border-light',
                finalPriceSolvable
                  ? 'text-content-secondary bg-surface-secondary/30'
                  : 'text-semantic-error bg-semantic-error-bg',
              )}
            >
              {finalPriceSolvable
                ? t('boq.final_price_note', {
                    defaultValue:
                      'Charges on the final price are part of that price, so they are solved together. Final price: {{amount}}',
                    amount: fmtWithCurrency(finalPrice, locale, currencyCode),
                  })
                : t('boq.final_price_unsolvable', {
                    defaultValue: 'The rates on the final price reach 100% together, so no price can cover them. Lower a rate.',
                  })}
            </div>
          )}

          {/* Markup table */}
          {markups.length > 0 ? (
            <div className="overflow-x-auto">
              <table className="oe-table w-full whitespace-nowrap">
                <thead>
                  <tr>
                    <th className="w-6" />
                    <th>{t('boq.markup_name', { defaultValue: 'Name' })}</th>
                    <th>{t('boq.markup_category', { defaultValue: 'Category' })}</th>
                    <th>{t('boq.markup_base', { defaultValue: 'Calculated on' })}</th>
                    <th className="text-right w-20">{t('boq.markup_percentage', { defaultValue: '%' })}</th>
                    <th className="text-right w-32">{t('boq.markup_amount', { defaultValue: 'Amount' })}</th>
                    <th className="text-center w-16">{t('boq.markup_active', { defaultValue: 'Active' })}</th>
                    <th className="w-10" />
                  </tr>
                </thead>
                <tbody>
                  {markups.map((markup) => {
                    const amount = calcMap.get(markup.id) ?? 0;
                    const isEditing = editState?.markupId === markup.id;

                    return (
                      <tr
                        key={markup.id}
                        data-markup-id={markup.id}
                        className={clsx(
                          'group last:border-b-0',
                          !markup.is_active && 'opacity-50',
                          '',
                        )}
                      >
                        {/* Grip. Rests at `secondary`, the same step the assembly
                            editor settled on: quaternary and tertiary are three
                            hex units apart per channel in both themes, so a grip
                            resting at either one is a grey the user never sees. */}
                        <td
                          data-testid="markup-drag-grip"
                          className="text-content-secondary group-hover:text-content-primary transition-colors"
                        >
                          <GripVertical size={14} className="cursor-grab" />
                        </td>

                        {/* Name */}
                        <td>
                          {isEditing && editState.field === 'name' ? (
                            <input
                              autoFocus
                              value={editState.value}
                              onChange={(e) => setEditState({ ...editState, value: e.target.value })}
                              onBlur={handleCommitEdit}
                              onKeyDown={handleKeyDown}
                              className="oe-input-sm w-full"
                            />
                          ) : (
                            <span className="flex items-center gap-1.5 min-w-0">
                              <span
                                className="cursor-pointer hover:text-oe-blue transition-colors truncate"
                                onClick={() => handleStartEdit(markup.id, 'name', markup.name)}
                              >
                                {markup.name}
                              </span>
                              {/* A scoped line is an exception to the company
                                  standard and has to read as one. Without this
                                  it is just another row, and an estimator
                                  scanning the stack cannot tell which numbers
                                  apply to the whole bill and which to one
                                  section. */}
                              {markup.scope_position_id && (
                                <span
                                  data-testid="markup-scope-badge"
                                  title={
                                    markup.overrides_id
                                      ? t('boq.markup_override_hint', {
                                          defaultValue: 'Replaces a bill-wide line inside one section',
                                        })
                                      : t('boq.markup_section_only_hint', {
                                          defaultValue: 'Applies to one section only',
                                        })
                                  }
                                  className="shrink-0 rounded-full border border-oe-blue/40 bg-oe-blue/10 px-1.5 py-0.5 text-2xs font-medium text-oe-blue"
                                >
                                  {markup.overrides_id
                                    ? t('boq.markup_override', { defaultValue: 'Override' })
                                    : t('boq.markup_section_only', { defaultValue: 'Section only' })}
                                </span>
                              )}
                            </span>
                          )}
                          {rateCardOf(markup)}
                        </td>

                        {/* Category badge */}
                        <td>
                          {isEditing && editState.field === 'category' ? (
                            <select
                              autoFocus
                              value={editState.value}
                              onChange={(e) => {
                                setEditState({ ...editState, value: e.target.value });
                              }}
                              onBlur={handleCommitEdit}
                              className="oe-select-sm"
                            >
                              {CATEGORIES.map((cat) => (
                                <option key={cat} value={cat}>
                                  {categoryLabel(cat)}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span
                              className={clsx(
                                'inline-block rounded-full px-2 py-0.5 text-2xs font-medium cursor-pointer',
                                CATEGORY_COLORS[markup.category] ?? CATEGORY_COLORS.other,
                              )}
                              onClick={() => handleStartEdit(markup.id, 'category', markup.category)}
                            >
                              {categoryLabel(markup.category)}
                            </span>
                          )}
                        </td>

                        <td>{baseSelect(markup)}</td>

                        {/* Percentage. Only a percentage line has one to edit:
                            a fixed line carries an amount, a banded line a rate
                            card, and an escalation line a factor the index
                            decided. Offering an editable percentage on those
                            would take a number the estimator typed and price
                            nothing with it. */}
                        <td className="text-right">
                          {isEditing && editState.field === 'percentage' ? (
                            <input
                              autoFocus
                              type="text"
                              inputMode="decimal"
                              value={editState.value}
                              onChange={(e) => setEditState({ ...editState, value: e.target.value })}
                              onBlur={handleCommitEdit}
                              onKeyDown={handleKeyDown}
                              className="oe-input-sm w-16 text-right"
                            />
                          ) : markup.markup_type === 'percentage' ? (
                            <span
                              className="cursor-pointer hover:text-oe-blue transition-colors tabular-nums"
                              onClick={() => handleStartEdit(markup.id, 'percentage', String(markup.percentage))}
                            >
                              {`${fmt.format(markup.percentage)}%`}
                            </span>
                          ) : markup.markup_type === 'banded' ? (
                            <button
                              type="button"
                              onClick={() => setRateCardsFor(markup)}
                              title={bandsText(markup)}
                              className="tabular-nums text-content-secondary hover:text-oe-blue transition-colors"
                            >
                              {rateLabel(markup)}
                            </button>
                          ) : (
                            <span className="tabular-nums text-content-secondary">{rateLabel(markup)}</span>
                          )}
                        </td>

                        {/* Amount */}
                        <td className="text-right tabular-nums text-content-secondary">
                          {fmtWithCurrency(amount, locale, currencyCode)}
                        </td>

                        {/* Active toggle */}
                        <td className="text-center">
                          <button
                            onClick={() => handleToggleActive(markup)}
                            className={clsx(
                              'relative inline-flex h-5 w-9 items-center rounded-full transition-colors',
                              markup.is_active ? 'bg-oe-blue' : 'bg-border',
                            )}
                            aria-label={t('boq.markup_active', { defaultValue: 'Active' })}
                          >
                            <span
                              className={clsx(
                                'inline-block h-3.5 w-3.5 rounded-full bg-white transition-transform',
                                markup.is_active ? 'translate-x-[18px]' : 'translate-x-[3px]',
                              )}
                            />
                          </button>
                        </td>

                        {/* Delete */}
                        <td className="text-center">
                          <button
                            onClick={() => deleteMutation.mutate(markup.id)}
                            disabled={deleteMutation.isPending}
                            className="text-content-quaternary hover:text-semantic-error transition-colors"
                            aria-label={t('common.delete', { defaultValue: 'Delete' })}
                          >
                            <Trash2 size={14} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="px-5 py-6 text-center text-sm text-content-tertiary">
              {t('boq.no_markups', { defaultValue: 'No markups yet. Add one or apply a regional template.' })}
            </div>
          )}

          {/* Totals summary */}
          {markups.length > 0 && (
            <div className="border-t border-border-light px-5 py-3 bg-surface-secondary/20">
              <div className="flex items-center justify-between gap-4 text-sm">
                <span className="text-content-tertiary whitespace-nowrap">{t('boq.direct_cost', { defaultValue: 'Direct Cost' })}</span>
                <span className="tabular-nums text-content-secondary whitespace-nowrap shrink-0">{fmtWithCurrency(directCost, locale, currencyCode)}</span>
              </div>
              {calculated.map((c) => {
                const m = markups.find((mk) => mk.id === c.id);
                if (!m) return null;
                return (
                  <div key={c.id} className="flex items-center justify-between gap-4 text-sm mt-1">
                    {/* A fixed, banded or escalation line has no single
                        percentage, and printing ``0%`` beside a real amount
                        made the summary contradict the row above it. */}
                    <span className="text-content-tertiary min-w-0 truncate">
                      + {m.name} ({m.markup_type === 'percentage' ? `${fmt.format(m.percentage)}%` : rateLabel(m)})
                    </span>
                    <span className="tabular-nums text-content-secondary whitespace-nowrap shrink-0">{fmtWithCurrency(c.amount, locale, currencyCode)}</span>
                  </div>
                );
              })}
              <div className="flex items-center justify-between gap-4 text-sm font-semibold mt-2 pt-2 border-t border-border-light">
                <span className="text-content-primary whitespace-nowrap">{t('boq.grand_total', { defaultValue: 'Grand Total' })}</span>
                <span className="tabular-nums text-content-primary whitespace-nowrap shrink-0">{fmtWithCurrency(grandTotal, locale, currencyCode)}</span>
              </div>
              <div className="mt-3 pt-2 border-t border-border-light space-y-1 text-sm" data-testid="markup-gross-profit">
                <div className="flex items-center justify-between gap-4">
                  <span className="text-content-tertiary">{t('boq.gp_margin', { defaultValue: 'Margin (sell before tax minus cost)' })}</span>
                  <span className="tabular-nums text-content-secondary whitespace-nowrap shrink-0">{fmtWithCurrency(gp.margin, locale, currencyCode)}</span>
                </div>
                <div className="flex items-center justify-between gap-4">
                  <span className="text-content-tertiary">{t('boq.gp_percent', { defaultValue: 'Gross profit' })}</span>
                  <span className="tabular-nums text-content-secondary whitespace-nowrap shrink-0">
                    {gp.gpPercent === null ? '-' : `${fmt.format(gp.gpPercent)}%`}
                    {gp.markupPercent !== null && (
                      <span className="text-content-tertiary"> ({t('boq.gp_markup_on_cost', { defaultValue: 'markup {{pct}}% on cost', pct: fmt.format(gp.markupPercent) })})</span>
                    )}
                  </span>
                </div>
                <label className="flex items-center justify-between gap-4">
                  <span className="text-content-tertiary">{t('boq.gp_target', { defaultValue: 'Target gross profit %' })}</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    value={targetGp}
                    onChange={(e) => setTargetGp(e.target.value)}
                    className="w-20 rounded border border-border-light bg-surface-primary px-2 py-0.5 text-right tabular-nums"
                    aria-label={t('boq.gp_target', { defaultValue: 'Target gross profit %' })}
                  />
                </label>
                {targetMarkup !== null && (
                  <p className="text-xs text-content-secondary">
                    {t('boq.gp_target_needs', { defaultValue: 'Needs a total markup of {{pct}}% on cost.', pct: fmt.format(targetMarkup) })}
                  </p>
                )}
                <p className="text-xs text-content-tertiary">
                  {t('boq.gp_explain', { defaultValue: 'Markup is a percentage of cost, gross profit a percentage of the selling price: 25% markup gives 20% gross profit.' })}
                </p>
              </div>
            </div>
          )}
        </div>
      )}
      <ConfirmDialog {...confirmProps} />
      {rateCardsFor && (
        <RateCardDialog
          boqId={boqId}
          currency={currencyCode}
          line={rateCardsFor === 'new' ? undefined : rateCardsFor}
          readOnly={readOnly}
          onClose={() => setRateCardsFor(null)}
          onApplied={invalidate}
        />
      )}
    </div>
  );
}
