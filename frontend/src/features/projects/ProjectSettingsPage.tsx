// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Coins,
  Pencil,
  Percent,
  Plus,
  Ruler,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react';
import {
  Badge,
  Breadcrumb,
  Button,
  Card,
  CardHeader,
  EmptyState,
  Input,
  Skeleton,
} from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { DismissibleInfo } from '@/shared/ui/DismissibleInfo';
import { useToastStore } from '@/stores/useToastStore';
import { useFxRatesStore, getFxRate } from '@/stores/useFxRatesStore';
import { getErrorMessage } from '@/shared/lib/api';
import { projectsApi, type Project, type ProjectFxRate } from './api';
import { CURRENCY_GROUPS, CreateProjectModal } from './CreateProjectPage';
import { currencyOptionLabel, groupLabel } from './optionLabels';
import { ProjectWorksField } from './ProjectWorksField';
import { ProjectColorField } from './ProjectColorField';
import { getVatPercent } from '../boq/boqHelpers';
import { TranslationSettingsTab } from '../translation';
import { MethodologyActiveCard } from '../methodology/MethodologyActiveCard';
import { ProjectSubdivisionCard } from './ProjectSubdivisionCard';
import { ProjectFolderLinkCard } from './ProjectFolderLinkCard';
import { ProjectComponentTaxCard } from './ProjectComponentTaxCard';
import { ProjectUnitSystemCard } from './ProjectUnitSystemCard';
import { ProjectWeatherUnitsCard } from './ProjectWeatherUnitsCard';
import { NormPricingCard } from '../norm-pricing/NormPricingCard';
import { ProjectCompanyCard } from '../legal-entities/ProjectCompanyCard';
import { CDEOrganisationsCard } from '../cde/CDEOrganisationsCard';
import { ruleSetLabel } from '../validation/ruleSetLabels';
import {
  listComplianceRulePacks,
  type ComplianceRulePack,
} from '../contracts/api';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { parseDecimalInput, toDecimalPayloadString } from '@/shared/lib/parseDecimal';
import { useDismiss } from '@/shared/hooks/useDismiss';
import { isValidCurrencyCode } from './currencyGroups';

// ─────────────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────────────

/** Decimal-string validator. Accepts "1.5", "1200.50", "0.01" and the same
 *  amounts written the way most of the countries we ship a language for write
 *  them - "1,5" and "1.200,50". Rejects empty, zero, negative, non-numeric.
 *  The dot-only regexp this replaced turned a German or Brazilian rate into
 *  "FX rate must be a positive number" on input that was perfectly correct.
 *  We keep the stored shape as a string to preserve precision (matches
 *  RFC 37 §3.1). */
function isPositiveDecimalString(value: string): boolean {
  const n = parseDecimalInput(value);
  return n !== null && n > 0;
}

/** Build a flat list `{value, label}` from the grouped CURRENCY_GROUPS so we
 *  can render a single <select>. Drops the synthetic `__custom__` option — for
 *  FX rate rows the user picks a real ISO code (or types a 3-letter custom). */
function flattenCurrencies(): { value: string; label: string }[] {
  const out: { value: string; label: string }[] = [];
  for (const group of CURRENCY_GROUPS) {
    for (const opt of group.options) {
      if (opt.value === '__custom__') continue;
      out.push(opt);
    }
  }
  return out;
}

// ─────────────────────────────────────────────────────────────────────────────
// FX Rate Modal — add / edit one currency row
// ─────────────────────────────────────────────────────────────────────────────

interface FxRateModalProps {
  open: boolean;
  baseCurrency: string;
  initial: ProjectFxRate | null; // null = create, else edit
  takenCodes: string[]; // codes already in fx_rates (excluding initial.code on edit)
  onCancel: () => void;
  onSave: (row: ProjectFxRate) => void;
}

function FxRateModal({
  open,
  baseCurrency,
  initial,
  takenCodes,
  onCancel,
  onSave,
}: FxRateModalProps) {
  const { t, i18n } = useTranslation();
  const isEdit = !!initial;

  const [code, setCode] = useState('');
  const [label, setLabel] = useState('');
  const [rate, setRate] = useState('');
  const [customCode, setCustomCode] = useState('');

  const flat = useMemo(flattenCurrencies, []);
  // Approximate market rates (seeded, per-device) used only as a sanity
  // reference for the inversion guard below - never to convert money.
  const ratesVsUsd = useFxRatesStore((s) => s.ratesVsUsd);

  useEffect(() => {
    if (!open) return;
    if (initial) {
      setCode(initial.code);
      setLabel(initial.label ?? '');
      setRate(initial.rate);
      setCustomCode('');
    } else {
      setCode('');
      setLabel('');
      setRate('');
      setCustomCode('');
    }
  }, [open, initial]);

  const dismiss = useDismiss({ onClose: onCancel, enabled: open });
  if (!open) return null;

  const effectiveCode = code === '__custom__' ? customCode.trim().toUpperCase() : code;
  // The server stores only a 3-letter code; a longer one passed here and came back as a 422.
  const codeLooksValid = isValidCurrencyCode(effectiveCode);
  const codeIsTaken =
    !!effectiveCode &&
    takenCodes.includes(effectiveCode) &&
    (!isEdit || initial?.code !== effectiveCode);
  const rateLooksValid = isPositiveDecimalString(rate);
  const isSameAsBase = effectiveCode === baseCurrency;

  const canSave = codeLooksValid && rateLooksValid && !codeIsTaken && !isSameAsBase;

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    // Auto-fill label from picker option if user left it blank
    let resolvedLabel = label.trim();
    if (!resolvedLabel) {
      const opt = flat.find((o) => o.value === effectiveCode);
      // Picker labels look like "USD ($) — US Dollar" — strip the prefix.
      if (opt) {
        const dash = opt.label.indexOf('\u2014');
        resolvedLabel = dash >= 0 ? opt.label.slice(dash + 1).trim() : opt.label;
      }
    }
    onSave({
      code: effectiveCode,
      rate: toDecimalPayloadString(rate),
      label: resolvedLabel || null,
    });
  };

  return (
    <div {...dismiss} className="fixed inset-0 z-modal flex items-center justify-center">
      <div
        className="absolute inset-0 bg-black/70 backdrop-blur-lg animate-fade-in"
        onClick={onCancel}
      />
      <div className="relative w-full max-w-md mx-4 rounded-xl bg-surface-elevated border border-border-light shadow-2xl animate-fade-in">
        <div className="flex items-center justify-between px-6 pt-6 pb-2">
          <h3 className="oe-section-title">
            {isEdit
              ? t('project.settings.fx.edit_title', { defaultValue: 'Edit currency' })
              : t('project.settings.fx.add_title', { defaultValue: 'Add currency' })}
          </h3>
          <button
            onClick={onCancel}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary hover:text-content-primary hover:bg-surface-secondary transition-colors"
            aria-label={t('common.close', { defaultValue: 'Close' })}
          >
            <X size={20} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="px-6 pb-6 pt-2 space-y-4">
          {/* Currency picker */}
          <div className="flex flex-col gap-1.5">
            <label className="oe-label">
              {t('project.settings.fx.currency', { defaultValue: 'Currency' })}
            </label>
            <select
              value={code}
              onChange={(e) => setCode(e.target.value)}
              disabled={isEdit}
              className="oe-select oe-input-lg"
            >
              <option value="" disabled>
                {t('project.settings.fx.select_currency', {
                  defaultValue: '-- Select currency --',
                })}
              </option>
              {CURRENCY_GROUPS.map((g) => (
                <optgroup key={g.group} label={groupLabel(t, g.group)}>
                  {g.options.map((o) =>
                    o.value === '__custom__' ? (
                      <option key={o.value} value={o.value}>
                        {t('project.settings.fx.custom_code', {
                          defaultValue: 'Custom code...',
                        })}
                      </option>
                    ) : (
                      <option key={o.value} value={o.value}>
                        {currencyOptionLabel(o, i18n.language)}
                      </option>
                    ),
                  )}
                </optgroup>
              ))}
            </select>
            {code === '__custom__' && (
              <input
                type="text"
                value={customCode}
                onChange={(e) => setCustomCode(e.target.value.toUpperCase())}
                placeholder={t('project.settings.fx.custom_code_placeholder', {
                  defaultValue: 'e.g. XAF',
                })}
                maxLength={3}
                className="oe-input oe-input-lg uppercase"
              />
            )}
            {isSameAsBase && (
              <p className="text-xs text-semantic-error">
                {t('project.settings.fx.cannot_be_base', {
                  defaultValue: 'Additional currencies must differ from the base currency.',
                })}
              </p>
            )}
            {codeIsTaken && (
              <p className="text-xs text-semantic-error">
                {t('project.settings.fx.code_taken', {
                  defaultValue: 'This currency is already in the list.',
                })}
              </p>
            )}
          </div>

          {/* Optional label */}
          <Input
            label={t('project.settings.fx.label', { defaultValue: 'Label (optional)' })}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder={t('project.settings.fx.label_placeholder', {
              defaultValue: 'e.g. US Dollar',
            })}
          />

          {/* Rate */}
          <div className="flex flex-col gap-1.5">
            <Input
              label={t('project.settings.fx.rate_label', {
                defaultValue: 'Rate (1 unit of this currency = X {{base}})',
                base: baseCurrency || '-',
              })}
              type="text"
              inputMode="decimal"
              value={rate}
              onChange={(e) => setRate(e.target.value)}
              placeholder="1200.50"
              error={
                rate && !rateLooksValid
                  ? t('project.settings.fx.rate_invalid', {
                      defaultValue: 'Enter a positive decimal (e.g. 1200.50).',
                    })
                  : undefined
              }
            />
            {/* Issue #111 — live preview of both conversion directions.
             * Pre-2.9.34 users had no visual confirmation of what their
             * rate meant; e.g. someone entering 1415 thinking "1 USD =
             * 1415 ARS" would silently get 1 ARS = 1415 USD. Showing
             * both directions catches the inversion before save. */}
            {rateLooksValid && effectiveCode && baseCurrency && !isSameAsBase && (() => {
              const rateNum = parseDecimalInput(rate);
              if (rateNum === null || rateNum <= 0) return null;
              const inverseRate = 1 / rateNum;
              const fmt = (n: number) =>
                n >= 1000 || n < 0.001
                  ? n.toLocaleString(getNumberLocale(), { maximumSignificantDigits: 6 })
                  : n.toLocaleString(getNumberLocale(), { maximumFractionDigits: 6 });
              return (
                <div className="rounded-lg bg-surface-tertiary px-3 py-2 text-xs text-content-secondary space-y-0.5">
                  <div>
                    {t('project.settings.fx.preview_forward', {
                      defaultValue: '1 {{code}} = {{value}} {{base}}',
                      code: effectiveCode,
                      value: fmt(rateNum),
                      base: baseCurrency,
                    })}
                  </div>
                  <div className="text-content-tertiary">
                    {t('project.settings.fx.preview_inverse', {
                      defaultValue: '1 {{base}} = {{value}} {{code}}',
                      base: baseCurrency,
                      value: fmt(inverseRate),
                      code: effectiveCode,
                    })}
                  </div>
                </div>
              );
            })()}
            {/* Issue #111 - inversion / implausibility guard. The seeded
             * market rates give a rough "typical" value for known currency
             * pairs. If the entered rate sits close to the inverse of that
             * typical value (and far from it), the user almost certainly
             * typed the rate upside down; if it is just wildly far off, flag
             * it as unusual. Soft, non-blocking: exotic or fast-moving rates
             * stay valid, and unknown currencies skip the check entirely. */}
            {rateLooksValid && effectiveCode && baseCurrency && !isSameAsBase && (() => {
              const rateNum = parseDecimalInput(rate);
              if (rateNum === null || rateNum <= 0) return null;
              const expected = getFxRate(effectiveCode, baseCurrency, ratesVsUsd);
              if (!expected || !Number.isFinite(expected) || expected <= 0) return null;
              const offBy = Math.max(rateNum / expected, expected / rateNum);
              const inverse = 1 / expected;
              const offByInverse = Math.max(rateNum / inverse, inverse / rateNum);
              const looksInverted = offByInverse < 3 && offBy > 9;
              const looksUnusual = !looksInverted && offBy > 25;
              if (!looksInverted && !looksUnusual) return null;
              const fmt = (n: number) =>
                n >= 1000 || n < 0.001
                  ? n.toLocaleString(getNumberLocale(), { maximumSignificantDigits: 6 })
                  : n.toLocaleString(getNumberLocale(), { maximumFractionDigits: 6 });
              return (
                <div
                  role="status"
                  className="flex gap-2 rounded-lg border border-semantic-warning/40 bg-semantic-warning/10 px-3 py-2 text-xs text-content-secondary"
                >
                  <AlertTriangle
                    size={14}
                    className="mt-0.5 shrink-0 text-semantic-warning"
                    aria-hidden
                  />
                  <span>
                    {looksInverted
                      ? t('project.settings.fx.guard_inverted', {
                          defaultValue:
                            'This looks inverted. A typical rate is about 1 {{code}} = {{value}} {{base}}. If you meant "{{base}} per {{code}}", enter the value the other way around.',
                          code: effectiveCode,
                          base: baseCurrency,
                          value: fmt(expected),
                        })
                      : t('project.settings.fx.guard_unusual', {
                          defaultValue:
                            'This rate is far from the typical 1 {{code}} = {{value}} {{base}}. Double-check it before saving.',
                          code: effectiveCode,
                          base: baseCurrency,
                          value: fmt(expected),
                        })}
                  </span>
                </div>
              );
            })()}
            <p className="text-xs text-content-tertiary">
              {t('project.settings.fx.rate_hint', {
                defaultValue:
                  'Used to convert per-resource currency amounts back to the base currency for rollup totals.',
              })}
            </p>
          </div>

          <div className="flex justify-end gap-3 pt-2">
            <Button variant="secondary" type="button" onClick={onCancel}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
            <Button variant="primary" type="submit" disabled={!canSave}>
              {isEdit
                ? t('common.save', { defaultValue: 'Save' })
                : t('common.add', { defaultValue: 'Add' })}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Compliance rule packs (Item #27)
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Lets the project owner choose which jurisdiction compliance rule packs the
 * contract-signature gate enforces. Toggling a pack and hitting Save calls the
 * dedicated PATCH /{id}/compliance-rule-packs endpoint (validated server-side
 * against the pack catalogue).
 */
function ComplianceRulePacksCard({ project }: { project: Project }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const packsQ = useQuery<ComplianceRulePack[]>({
    queryKey: ['compliance-rule-packs'],
    queryFn: listComplianceRulePacks,
    staleTime: 60 * 60 * 1000,
  });

  const [selected, setSelected] = useState<string[]>(
    project.compliance_rule_packs ?? ['universal'],
  );

  useEffect(() => {
    setSelected(project.compliance_rule_packs ?? ['universal']);
  }, [project.compliance_rule_packs]);

  const saveMut = useMutation({
    mutationFn: (ids: string[]) =>
      projectsApi.setComplianceRulePacks(project.id, ids),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ['project', project.id] });
      setSelected(updated.compliance_rule_packs ?? ['universal']);
      addToast({
        type: 'success',
        title: t('project.settings.compliance.saved', {
          defaultValue: 'Compliance rule packs saved',
        }),
      });
    },
    onError: (err) =>
      addToast({ type: 'error', title: getErrorMessage(err) }),
  });

  const toggle = (id: string) => {
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id],
    );
  };

  const current = project.compliance_rule_packs ?? ['universal'];
  const dirty =
    selected.length !== current.length ||
    selected.some((p) => !current.includes(p));

  return (
    <Card padding="lg" id="compliance-rule-packs">
      <CardHeader
        title={t('project.settings.compliance.title', {
          defaultValue: 'Compliance rule packs',
        })}
        subtitle={t('project.settings.compliance.subtitle', {
          defaultValue:
            'Jurisdiction rule bundles enforced when a contract is signed (draft → active). A contract cannot be signed while a selected pack reports a blocking error.',
        })}
      />
      <div className="mt-3 space-y-3">
        {packsQ.isLoading ? (
          <Skeleton className="h-20 w-full" />
        ) : (packsQ.data ?? []).length === 0 ? (
          <p className="text-sm text-content-tertiary italic">
            {t('project.settings.compliance.empty', {
              defaultValue: 'No compliance rule packs are available.',
            })}
          </p>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2">
            {(packsQ.data ?? []).map((pack) => {
              const on = selected.includes(pack.id);
              return (
                <button
                  key={pack.id}
                  type="button"
                  onClick={() => toggle(pack.id)}
                  aria-pressed={on}
                  className={
                    'flex items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors ' +
                    (on
                      ? 'border-oe-blue bg-oe-blue/5 ring-1 ring-inset ring-oe-blue/30'
                      : 'border-border-light hover:bg-surface-secondary')
                  }
                >
                  <ShieldCheck
                    size={16}
                    className={
                      'mt-0.5 shrink-0 ' +
                      (on ? 'text-oe-blue' : 'text-content-tertiary')
                    }
                  />
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-content-primary">
                        {pack.name}
                      </span>
                      {pack.jurisdiction && (
                        <Badge variant="neutral">{pack.jurisdiction}</Badge>
                      )}
                    </div>
                    {pack.description && (
                      <p className="mt-0.5 text-xs text-content-secondary">
                        {pack.description}
                      </p>
                    )}
                    {pack.rule_sets.length > 0 && (
                      // The pack lists which rule sets it brings. It used to
                      // print the engine identifiers, so a pack advertised
                      // itself as `boq_quality · din276` to someone choosing
                      // between packs.
                      <p className="mt-1 text-2xs text-content-tertiary">
                        {pack.rule_sets.map((rs) => ruleSetLabel(rs, t)).join(' · ')}
                      </p>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        )}

        <div className="flex items-center justify-end">
          <Button
            variant="primary"
            size="sm"
            icon={<Save size={14} />}
            disabled={!dirty}
            loading={saveMut.isPending}
            onClick={() => saveMut.mutate(selected)}
          >
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
        </div>
      </div>
    </Card>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Project Settings Page
// ─────────────────────────────────────────────────────────────────────────────

export function ProjectSettingsPage() {
  const { t, i18n } = useTranslation();
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  const { data: project, isLoading } = useQuery<Project>({
    queryKey: ['project', projectId],
    queryFn: () => projectsApi.get(projectId!),
    enabled: !!projectId,
  });

  // ── Local edit state per section ───────────────────────────────────────
  const [fxRates, setFxRates] = useState<ProjectFxRate[]>([]);
  // Base currency draft - '__custom__' switches to the free-text code input.
  const [baseCurrencyDraft, setBaseCurrencyDraft] = useState<string>('');
  const [baseCurrencyCustom, setBaseCurrencyCustom] = useState<string>('');
  const [vatInput, setVatInput] = useState<string>('');
  // Opt-in: also move the project's draft orders and invoices to the new rate
  // (issue #515). Off by default, so saving a rate never edits a document.
  const [vatApplyToDrafts, setVatApplyToDrafts] = useState(false);
  const [unitInput, setUnitInput] = useState<string>('');
  const [customUnits, setCustomUnits] = useState<string[]>([]);
  const [fxModal, setFxModal] = useState<{
    open: boolean;
    initial: ProjectFxRate | null;
  }>({ open: false, initial: null });
  // Slice 4 — re-open the setup wizard for this project in EDIT mode.
  const [editSetupOpen, setEditSetupOpen] = useState(false);

  // Sync local state with server state once (and when projectId changes)
  useEffect(() => {
    if (!project) return;
    setFxRates(project.fx_rates ?? []);
    setBaseCurrencyDraft(project.currency ?? '');
    setBaseCurrencyCustom('');
    setVatInput(project.default_vat_rate ?? '');
    setCustomUnits(project.custom_units ?? []);
  }, [project]);

  // Issue #105 — when navigated here with a hash (e.g. /settings#fx-rates),
  // scroll the matching Card into view and pulse it briefly so the user
  // immediately sees where the FX-rate setup lives. Uses requestAnimationFrame
  // to wait for the page layout to settle (the project query may still be
  // resolving, in which case the target Card hasn't rendered yet).
  const location = useLocation();
  useEffect(() => {
    if (!location.hash) return;
    if (!project) return;
    const id = location.hash.replace(/^#/, '');
    if (!id) return;
    if (id === 'site-location') {
      setEditSetupOpen(true);
      return;
    }
    requestAnimationFrame(() => {
      const el = document.getElementById(id);
      if (!el) return;
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      el.classList.add('ring-2', 'ring-oe-blue', 'ring-offset-2', 'transition-all');
      window.setTimeout(() => {
        el.classList.remove('ring-2', 'ring-oe-blue', 'ring-offset-2');
      }, 2200);
    });
  }, [location.hash, project]);

  const updateMutation = useMutation({
    mutationFn: (payload: Partial<Project>) => projectsApi.update(projectId!, payload),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ['project', projectId] });
      queryClient.invalidateQueries({ queryKey: ['projects'] });
      // Re-sync local state from server response (authoritative)
      setFxRates(updated.fx_rates ?? []);
      setBaseCurrencyDraft(updated.currency ?? '');
      setBaseCurrencyCustom('');
      setVatInput(updated.default_vat_rate ?? '');
      setCustomUnits(updated.custom_units ?? []);
      addToast({
        type: 'success',
        title: t('project.settings.saved', { defaultValue: 'Project settings saved' }),
      });
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('project.settings.save_failed', { defaultValue: 'Failed to save settings' }),
        message: err.message,
      });
    },
  });

  const applyVatMutation = useMutation({
    mutationFn: (previousRate: string | null) => projectsApi.applyDefaultVatToDrafts(projectId!, previousRate),
    onSuccess: (res) => {
      setVatApplyToDrafts(false);
      queryClient.invalidateQueries({ queryKey: ['procurement-po', projectId] });
      queryClient.invalidateQueries({ queryKey: ['finance'] });
      addToast({
        type: 'success',
        title: t('project.settings.vat.applied_title', { defaultValue: 'VAT rate applied to drafts' }),
        message: t('project.settings.vat.applied', {
          defaultValue: 'Updated {{orders}} draft purchase orders and {{invoices}} draft invoices.',
          orders: res.purchase_orders_updated,
          invoices: res.invoices_updated,
        }),
      });
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('project.settings.vat.apply_failed', {
          defaultValue: 'The rate was saved, but the drafts could not be updated',
        }),
        message: err.message,
      });
    },
  });

  // ── Loading / not-found states ────────────────────────────────────────
  if (isLoading) {
    return (
      <div className="space-y-5 animate-fade-in">
        <Skeleton height={20} width={140} />
        <Skeleton height={48} className="w-full" />
        <Skeleton height={200} className="w-full" />
        <Skeleton height={200} className="w-full" />
      </div>
    );
  }

  if (!project) {
    return (
      <div className="w-full">
        <EmptyState
          title={t('project.settings.not_found', { defaultValue: 'Project not found' })}
          description={t('project.settings.not_found_desc', {
            defaultValue: 'This project may have been archived or deleted.',
          })}
          action={
            <Button variant="primary" onClick={() => navigate('/projects')}>
              {t('common.back', { defaultValue: 'Back' })}
            </Button>
          }
        />
      </div>
    );
  }

  const baseCurrency = project.currency || '';
  const regionalVatPct = getVatPercent(project.region); // e.g. 19, 20, 13.5

  // ── Base currency edit (#editable base currency) ──────────────────────
  // The base currency is changeable after creation. Saving it RELABELS
  // existing amounts (quantities and rates keep their numeric values) -
  // it never converts them, so the warning below the field is explicit.
  const effectiveBaseDraft =
    baseCurrencyDraft === '__custom__'
      ? baseCurrencyCustom.trim().toUpperCase()
      : baseCurrencyDraft;
  const baseDraftValid = isValidCurrencyCode(effectiveBaseDraft);
  const baseDraftConflict = fxRates.some((r) => r.code === effectiveBaseDraft);
  const canSaveBaseCurrency =
    baseDraftValid &&
    !baseDraftConflict &&
    effectiveBaseDraft !== baseCurrency &&
    !updateMutation.isPending;
  // Keep a not-in-list current value selectable (custom codes saved earlier).
  // Plain computation (cheap, static list) - this sits below the early
  // returns above, so a hook here would break the rules of hooks.
  const knownCurrencyCodes = new Set(flattenCurrencies().map((o) => o.value));

  const handleBaseCurrencySave = () => {
    if (!canSaveBaseCurrency) return;
    // The backend rejects a currency change with 409 once BOQ positions
    // exist unless the patch acknowledges the impact via
    // metadata.allow_currency_change. The warning under this field IS that
    // acknowledgment (relabel, not convert), so pass the flag - merged
    // into the existing metadata because the PATCH replaces the whole
    // metadata object (a bare flag would wipe demo/flagship tags).
    updateMutation.mutate({
      currency: effectiveBaseDraft,
      metadata: { ...(project.metadata ?? {}), allow_currency_change: true },
    } as Partial<Project>);
  };

  // ── Save handlers ─────────────────────────────────────────────────────

  const saveFxRates = (next: ProjectFxRate[]) => {
    setFxRates(next);
    updateMutation.mutate({ fx_rates: next } as Partial<Project>);
  };

  const handleFxModalSave = (row: ProjectFxRate) => {
    let next: ProjectFxRate[];
    if (fxModal.initial) {
      // Edit — preserve order
      next = fxRates.map((r) => (r.code === fxModal.initial!.code ? row : r));
    } else {
      next = [...fxRates, row];
    }
    setFxModal({ open: false, initial: null });
    saveFxRates(next);
  };

  const handleFxDelete = (code: string) => {
    saveFxRates(fxRates.filter((r) => r.code !== code));
  };

  const handleVatSave = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = vatInput.trim();
    if (trimmed === '') {
      // Empty → clear override (use regional default)
      updateMutation.mutate({ default_vat_rate: null } as Partial<Project>);
      return;
    }
    // A dot-only regexp rejected "19,5" - the spelling a German, French,
    // Spanish, Italian or Brazilian user types for a perfectly valid rate.
    const parsed = parseDecimalInput(trimmed);
    if (parsed === null || parsed < 0) {
      addToast({
        type: 'error',
        title: t('project.settings.vat.invalid', {
          defaultValue: 'VAT must be a non-negative number (e.g. 21).',
        }),
      });
      return;
    }
    if (parsed > 100) {
      addToast({
        type: 'error',
        title: t('project.settings.vat.out_of_range', {
          defaultValue: 'VAT must be between 0 and 100.',
        }),
      });
      return;
    }
    // The rate the drafts were written under: the project's own, else the
    // regional one a line would have started with.
    const previousRate = (project?.default_vat_rate ?? '').toString().trim() || String(regionalVatPct);
    const applyToDrafts = vatApplyToDrafts;
    updateMutation.mutate(
      {
        default_vat_rate: toDecimalPayloadString(trimmed),
      } as Partial<Project>,
      {
        onSuccess: () => {
          if (applyToDrafts) applyVatMutation.mutate(previousRate);
        },
      },
    );
  };

  const handleAddUnit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = unitInput.trim();
    if (!trimmed) return;
    if (customUnits.includes(trimmed)) {
      setUnitInput('');
      return;
    }
    const next = [...customUnits, trimmed];
    setCustomUnits(next);
    setUnitInput('');
    updateMutation.mutate({ custom_units: next } as Partial<Project>);
  };

  const handleRemoveUnit = (unit: string) => {
    const next = customUnits.filter((u) => u !== unit);
    setCustomUnits(next);
    updateMutation.mutate({ custom_units: next } as Partial<Project>);
  };

  const overrideActive = (project.default_vat_rate ?? '').toString().trim() !== '';
  const effectiveVat = overrideActive
    ? `${project.default_vat_rate}%`
    : `${regionalVatPct}% (${t('project.settings.vat.regional', {
        defaultValue: 'regional default',
      })})`;

  // ── Render ────────────────────────────────────────────────────────────
  return (
    <div className="space-y-5 animate-fade-in">
      <Breadcrumb
        items={[
          { label: t('projects.title', { defaultValue: 'Projects' }), to: '/projects' },
          {
            label: project.name,
            to: `/projects/${project.id}`,
          },
          { label: t('project.settings.title', { defaultValue: 'Settings' }) },
        ]}
      />

      <PageHeader
        srTitle={t('project.settings.title', { defaultValue: 'Project Settings' })}
        subtitle={t('project.settings.subtitle', {
          defaultValue:
            'Currencies, VAT, and custom units that apply to this project only.',
        })}
        actions={
          <Button
            variant="ghost"
            size="sm"
            icon={<ArrowLeft size={14} className="rtl:rotate-180" />}
            onClick={() => navigate(`/projects/${project.id}`)}
          >
            {t('common.back_to_project', { defaultValue: 'Back to project' })}
          </Button>
        }
      />

      <DismissibleInfo
        storageKey="project-settings"
        title={t('projects.settings_intro_title', {
          defaultValue: 'Project rules, set in one place',
        })}
        links={[
          {
            label: t('nav.validation', { defaultValue: 'Validation' }),
            onClick: () => navigate('/validation'),
          },
          {
            label: t('nav.boq', { defaultValue: 'BOQ' }),
            onClick: () => navigate(`/projects/${project.id}/boq`),
          },
        ]}
      >
        {t('projects.settings_intro_body', {
          defaultValue:
            'Set the project currency, VAT, units, classification standard and compliance rule sets here, and re-run the setup wizard to change which modules are active. These choices are the source of truth that BOQ pricing, validation and reports read from, so fixing them once keeps every downstream number consistent. Compliance rule sets chosen here are enforced in Validation.',
        })}
      </DismissibleInfo>

      {/* ── Project setup (Slice 4 — re-wizard entry) ───────────────────── */}
      <Card padding="lg">
        <CardHeader
          title={t('project.settings.setup.title', {
            defaultValue: 'Project setup',
          })}
          subtitle={t('project.settings.setup.subtitle', {
            defaultValue:
              'Re-run the guided wizard to change the preset, scope and which modules are emphasised in the sidebar.',
          })}
          action={
            <Button
              variant="primary"
              size="sm"
              icon={<SlidersHorizontal size={14} />}
              onClick={() => setEditSetupOpen(true)}
            >
              {t('project.settings.setup.edit', {
                defaultValue: 'Edit project setup',
              })}
            </Button>
          }
        />
      </Card>
      <CreateProjectModal
        open={editSetupOpen}
        onClose={() => setEditSetupOpen(false)}
        editProjectId={project.id}
        initialStep={location.hash === '#site-location' ? 5 : undefined}
      />

      {/* Company (own or from contacts) and, with two own companies, the site. */}
      <ProjectCompanyCard projectId={project.id} canEdit />
      <CDEOrganisationsCard projectId={project.id} />

      {/* ── Client: public buyer or private (retention law follows it) ─── */}
      <Card padding="lg">
        <div className="max-w-md">
          <ProjectWorksField
            id="project-works-select"
            value={project.works}
            disabled={updateMutation.isPending}
            onChange={(next) => updateMutation.mutate({ works: next } as Partial<Project>)}
          />
        </div>
      </Card>

      {/* ── Project colour: stripe in the header, dot in project lists ─── */}
      <Card padding="lg">
        <ProjectColorField
          projectId={project.id}
          value={project.color}
          disabled={updateMutation.isPending}
          onChange={(next) => updateMutation.mutate({ color: next })}
        />
      </Card>

      {/* ── Currencies — base + additional rates merged (#88, #105) ──────── */}
      {/* The id="fx-rates" anchor is the deep-link target for the BOQ
          editor's "set FX" warning badge (Issue #105). Removing it would
          break that quick-access flow. */}
      <Card padding="lg" id="fx-rates">
        <CardHeader
          title={t('project.settings.currency.title', { defaultValue: 'Currencies' })}
          subtitle={t('project.settings.currency.subtitle_editable', {
            defaultValue:
              'Set the base currency for this project, and add additional currencies to use on individual resources - rates convert back to the base for rollup totals.',
          })}
          action={
            <Button
              variant="primary"
              size="sm"
              icon={<Plus size={14} />}
              onClick={() => setFxModal({ open: true, initial: null })}
              disabled={!baseCurrency}
            >
              {t('project.settings.fx.add', { defaultValue: 'Add currency' })}
            </Button>
          }
        />

        {/* ── Base currency (editable) ──────────────────────────────────── */}
        <div className="mt-4 rounded-lg border border-border-light bg-surface-secondary/20 px-4 py-3">
          <label
            htmlFor="base-currency-select"
            className="oe-label"
          >
            {t('project.settings.base_currency.field', { defaultValue: 'Base currency' })}
          </label>
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            <select
              id="base-currency-select"
              value={baseCurrencyDraft}
              onChange={(e) => setBaseCurrencyDraft(e.target.value)}
              className="oe-select min-w-[16rem]"
            >
              <option value="" disabled>
                {t('project.settings.fx.select_currency', {
                  defaultValue: '-- Select currency --',
                })}
              </option>
              {baseCurrency && !knownCurrencyCodes.has(baseCurrency) && (
                <option value={baseCurrency}>{baseCurrency}</option>
              )}
              {CURRENCY_GROUPS.map((g) => (
                <optgroup key={g.group} label={groupLabel(t, g.group)}>
                  {g.options.map((o) =>
                    o.value === '__custom__' ? (
                      <option key={o.value} value={o.value}>
                        {t('project.settings.fx.custom_code', {
                          defaultValue: 'Custom code...',
                        })}
                      </option>
                    ) : (
                      <option key={o.value} value={o.value}>
                        {currencyOptionLabel(o, i18n.language)}
                      </option>
                    ),
                  )}
                </optgroup>
              ))}
            </select>
            {baseCurrencyDraft === '__custom__' && (
              <Input
                value={baseCurrencyCustom}
                onChange={(e) => setBaseCurrencyCustom(e.target.value)}
                placeholder={t('project.settings.base_currency.custom_placeholder', {
                  defaultValue: 'e.g. CHF',
                })}
                maxLength={3}
                className="w-28"
                aria-label={t('project.settings.fx.custom_code', {
                  defaultValue: 'Custom code...',
                })}
              />
            )}
            <Button
              size="sm"
              icon={<Save size={14} />}
              disabled={!canSaveBaseCurrency}
              loading={updateMutation.isPending}
              onClick={handleBaseCurrencySave}
            >
              {t('common.save', { defaultValue: 'Save' })}
            </Button>
          </div>
          {baseDraftConflict && (
            <p className="mt-1.5 text-xs text-semantic-error">
              {t('project.settings.base_currency.conflict', {
                defaultValue:
                  '{{code}} is already listed as an additional currency. Remove it from the list below before making it the base.',
                code: effectiveBaseDraft,
              })}
            </p>
          )}
          <p className="mt-1.5 text-xs text-content-tertiary">
            {t('project.settings.base_currency.warning', {
              defaultValue:
                'Changing the base currency relabels existing amounts - it does not convert them. Rates and totals keep their numeric values under the new currency.',
            })}
          </p>
        </div>

        <div className="mt-4 overflow-hidden rounded-lg border border-border-light">
          <table className="oe-table min-w-full">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-content-tertiary">
                <th>
                  {t('project.settings.fx.col_code', { defaultValue: 'Code' })}
                </th>
                <th>
                  {t('project.settings.fx.col_label', { defaultValue: 'Label' })}
                </th>
                <th className="text-right">
                  {t('project.settings.fx.col_rate', {
                    defaultValue: 'Rate to {{base}}',
                    base: baseCurrency || '-',
                  })}
                </th>
                <th className="w-24" />
              </tr>
            </thead>
            <tbody>
              {/* Base currency row — locked, displayed first, shows rate 1.0000 */}
              <tr className="bg-surface-secondary/30">
                <td className="tabular-nums">
                  <span className="inline-flex items-center gap-2">
                    <Coins size={14} className="text-oe-blue" />
                    {baseCurrency || (
                      <span className="text-content-tertiary italic">
                        {t('project.settings.base_currency.unset', { defaultValue: 'Not set' })}
                      </span>
                    )}
                  </span>
                </td>
                <td className="text-content-secondary">
                  <Badge variant="blue" size="sm">
                    {t('project.settings.base_currency.label', { defaultValue: 'Base' })}
                  </Badge>
                </td>
                <td className="text-right tabular-nums text-content-tertiary">
                  1.0000
                </td>
                <td />
              </tr>
              {fxRates.length === 0 ? (
                <tr>
                  <td colSpan={4} className="text-center text-content-tertiary">
                    {t('project.settings.fx.empty', {
                      defaultValue: 'No additional currencies. Click "Add currency" to set one up.',
                    })}
                  </td>
                </tr>
              ) : (
                fxRates.map((row) => (
                  <tr key={row.code}>
                    <td className="tabular-nums">
                      {row.code}
                    </td>
                    <td className="text-content-secondary">
                      {row.label || (
                        <span className="text-content-tertiary italic">
                          {t('project.settings.fx.no_label', { defaultValue: '-' })}
                        </span>
                      )}
                    </td>
                    <td className="text-right tabular-nums">
                      {row.rate}
                    </td>
                    <td>
                      <div className="flex justify-end gap-1">
                        <button
                          type="button"
                          onClick={() => setFxModal({ open: true, initial: row })}
                          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-content-tertiary hover:text-content-primary hover:bg-surface-secondary transition-colors"
                          aria-label={t('common.edit', { defaultValue: 'Edit' })}
                        >
                          <Pencil size={14} />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleFxDelete(row.code)}
                          className="inline-flex h-7 w-7 items-center justify-center rounded-md text-content-tertiary hover:text-semantic-error hover:bg-semantic-error/10 transition-colors"
                          aria-label={t('common.delete', { defaultValue: 'Delete' })}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>

      {/* ── Default VAT rate (#89) ──────────────────────────────────────── */}
      <Card padding="lg">
        <CardHeader
          title={t('project.settings.vat.title', { defaultValue: 'Default VAT rate' })}
          subtitle={t('project.settings.vat.subtitle', {
            defaultValue: 'Used when seeding markups for new BOQs in this project.',
          })}
          action={
            <Badge variant={overrideActive ? 'blue' : 'neutral'} size="sm">
              {t('project.settings.vat.effective', {
                defaultValue: 'Effective: {{value}}',
                value: effectiveVat,
              })}
            </Badge>
          }
        />
        <form onSubmit={handleVatSave} className="mt-4 flex flex-col gap-3 md:flex-row md:flex-wrap md:items-end">
          <div className="flex flex-col gap-1.5">
            <label className="oe-label">
              {t('project.settings.vat.input_label', { defaultValue: 'VAT %' })}
            </label>
            <div className="relative">
              <input
                type="text"
                inputMode="decimal"
                value={vatInput}
                onChange={(e) => setVatInput(e.target.value)}
                placeholder={String(regionalVatPct)}
                className="oe-input w-32 pr-7 tabular-nums"
              />
              <Percent
                size={14}
                className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-content-tertiary"
              />
            </div>
          </div>
          <Button
            variant="primary"
            size="sm"
            type="submit"
            icon={<Save size={14} />}
            loading={updateMutation.isPending || applyVatMutation.isPending}
          >
            {t('common.save', { defaultValue: 'Save' })}
          </Button>
          <label className="flex items-start gap-2 text-sm text-content-primary cursor-pointer md:basis-full md:max-w-md">
            <input
              type="checkbox"
              checked={vatApplyToDrafts}
              disabled={vatInput.trim() === ''}
              onChange={(e) => setVatApplyToDrafts(e.target.checked)}
              className="h-4 w-4 mt-0.5 rounded border-border accent-oe-blue"
            />
            <span>
              {t('project.settings.vat.apply_to_drafts', {
                defaultValue: 'Also apply this rate to existing draft purchase orders and invoices',
              })}
            </span>
          </label>
          <p className="text-xs text-content-tertiary md:basis-full md:max-w-md md:mt-0 mt-1">
            {t('project.settings.vat.helper', {
              defaultValue:
                'Used when seeding markups for new BOQs. Leave blank to use the regional default ({{regional}}%).',
              regional: regionalVatPct,
            })}
          </p>
          <p className="text-xs text-content-tertiary md:basis-full md:max-w-md">
            {t('project.settings.vat.documents_note', {
              defaultValue:
                'New purchase orders and invoices start with this rate. Saving never changes existing documents unless you tick the box above, and then only drafts.',
            })}
          </p>
        </form>
      </Card>

      {/* ── State or province, for rules set below the country ─────────── */}
      <ProjectSubdivisionCard project={project} />
      <ProjectFolderLinkCard project={project} />

      {/* ── Optional input tax on assembly components ──────────────────── */}
      <ProjectComponentTaxCard project={project} />

      {/* ── Norm-based pricing, only where the country pack supplies it ── */}
      <NormPricingCard projectId={project.id} />

      {/* ── Estimating methodology (active switcher) ────────────────────── */}
      {/* The id="methodology" anchor is the deep-link target from the
          methodologies hub ("set which one a project uses in Settings"). */}
      <MethodologyActiveCard projectId={project.id} />

      <ProjectUnitSystemCard project={project} />
      <ProjectWeatherUnitsCard project={project} />

      {/* ── Custom units (#93 item 3) ───────────────────────────────────── */}
      <Card padding="lg">
        <CardHeader
          title={t('project.settings.units.title', { defaultValue: 'Custom units' })}
          subtitle={t('project.settings.units.subtitle', {
            defaultValue:
              'Project-scoped units (in addition to standard m, m², m³, kg, pcs, lsum). Synced across browsers.',
          })}
        />
        <div className="mt-3 space-y-3">
          {customUnits.length === 0 ? (
            <p className="text-sm text-content-tertiary italic">
              {t('project.settings.units.empty', {
                defaultValue: 'No custom units yet - add one below.',
              })}
            </p>
          ) : (
            <div className="flex flex-wrap gap-2">
              {customUnits.map((unit) => (
                <span
                  key={unit}
                  className="inline-flex items-center gap-1.5 rounded-full border border-border-light bg-surface-secondary/40 ps-3 pe-1 py-1 text-sm text-content-primary"
                >
                  <Ruler size={12} className="text-content-tertiary" />
                  <span className="tabular-nums">{unit}</span>
                  <button
                    type="button"
                    onClick={() => handleRemoveUnit(unit)}
                    className="inline-flex h-5 w-5 items-center justify-center rounded-full text-content-tertiary hover:text-semantic-error hover:bg-semantic-error/10 transition-colors"
                    aria-label={t('common.remove', { defaultValue: 'Remove' })}
                  >
                    <X size={12} />
                  </button>
                </span>
              ))}
            </div>
          )}

          <form onSubmit={handleAddUnit} className="flex items-end gap-2">
            <div className="flex-1 max-w-xs">
              <Input
                label={t('project.settings.units.add_label', { defaultValue: 'Add unit' })}
                value={unitInput}
                onChange={(e) => setUnitInput(e.target.value)}
                placeholder={t('project.settings.units.placeholder', {
                  defaultValue: 'e.g. ton, set, lf',
                })}
                maxLength={32}
              />
            </div>
            <Button
              variant="secondary"
              size="sm"
              type="submit"
              icon={<Plus size={14} />}
              disabled={!unitInput.trim()}
            >
              {t('common.add', { defaultValue: 'Add' })}
            </Button>
          </form>
        </div>
      </Card>

      {/* ── Compliance rule packs (Item #27) ───────────────────────────── */}
      <ComplianceRulePacksCard project={project} />

      {/* ── Translation (#translation deep-link) ─────────────────────────
          Mounted as a Card section so the existing hash-pulse effect in
          this page (originally introduced for #fx-rates) auto-scrolls and
          highlights it on /projects/:id/settings#translation.  Linked
          from the MatchSuggestionsPanel fallback hint. */}
      <TranslationSettingsTab projectId={project.id} />

      {/* ── FX Modal ────────────────────────────────────────────────────── */}
      <FxRateModal
        open={fxModal.open}
        baseCurrency={baseCurrency}
        initial={fxModal.initial}
        takenCodes={fxRates.map((r) => r.code)}
        onCancel={() => setFxModal({ open: false, initial: null })}
        onSave={handleFxModalSave}
      />
    </div>
  );
}
