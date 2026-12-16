// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Quick setup: country and language, what the company does, a few yes/no
// questions, then Menu Studio. About a minute, and the result is a company
// menu of around 25-30 rows. Nothing is switched off: every other module
// stays under More modules and Ctrl+K.
//
// It reuses the proven pieces of the Advanced wizard rather than copying
// them: the presets endpoint and profile order, the installed-pack list and
// country offer rules, the background pack install with its live banner, the
// completion helper. The Advanced wizard is untouched and one click away;
// both read and write the same draft, so no answer is lost when switching.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import i18next from 'i18next';
import clsx from 'clsx';
import {
  ArrowLeft,
  ArrowRight,
  Box,
  Check,
  ChevronDown,
  Clock,
  Globe,
  HardHat,
  Home,
  Info,
  Leaf,
  LayoutGrid,
  Search,
  ShieldCheck,
  Sparkles,
  Truck,
  WifiOff,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import { apiGet, apiPost } from '@/shared/lib/api';
import { Button, CountryFlag, Skeleton } from '@/shared/ui';
import { changeLanguage } from '@/app/i18n';
import { useAuthStore } from '@/stores/useAuthStore';
import { useModuleStore } from '@/stores/useModuleStore';
import { useToastStore } from '@/stores/useToastStore';
import { normalizeRole } from '@/shared/lib/roles';
import { getPresetIcon, type CompanyPresetAPI } from '@/features/modules/companyProfiles';
import { ALL_MODULES, CORE_MODULE_KEYS } from '@/features/onboarding/modules';
import { SetupSummary } from '@/features/onboarding/SetupSummary';
import { COMPANY_PROFILE_ORDER } from '@/features/onboarding/profileGroups';
import { fetchInstalledPacks, packCountryCode, type InstalledPartnerPack } from '@/features/onboarding/partnerPacksApi';
import { isCountrysOwnPack, packVariantOf } from '@/features/onboarding/countryOffer';
import { saveWizardProgress } from '@/features/onboarding/wizardProgress';
import { useMeOnboardingQueryKey } from '@/app/layout/meOnboardingQuery';
import { NAV_ITEM_BY_ROUTE } from '@/app/layout/workspaces';
import { COMPANY_TYPE_STORAGE_KEY, type MeOnboarding } from '@/app/layout/useCompanyWorkspace';
import {
  CWICR_DATABASES,
  markOnboardingCompleted,
  startBackgroundReadyPackInstall,
} from '@/features/onboarding/OnboardingWizard';
import { CORE_ROUTES, quickRoutes } from './composeMenu';
import { COUNTRY_LANGUAGES, QUICK_COUNTRIES, allLanguages, countryName, languageNames, languagesFor } from './countryLanguages';
import { docFromDraft, draftFromRoutes, type MenuDraft } from './menuDraft';
import { ChangeSummary, MenuPreview } from './MenuPreview';
import { MenuStudioEditor } from './MenuStudioEditor';
import { useCompanyMenu, usePackMenuData, usePublishMenu } from './menuStudioApi';
import { applyAnswers, defaultAnswer, questionModules, visibleQuestions, type Answer } from './quickQuestions';
import { routesForModules } from './routesForModules';
import { StepHeading, StudioShell } from './StudioShell';
import { fmtList } from '@/shared/lib/formatters';

const DRAFT_KEY = 'oe_quick_onboarding_v1';
export const ONBOARDING_MODE_KEY = 'oe_onboarding_mode';
const STEPS = ['country', 'company', 'questions', 'costs', 'menu'] as const;
const LAST_STEP = STEPS.length;
const Q_ICONS: Record<string, LucideIcon> = { Box, Truck, HardHat, Sparkles, Leaf, Home };

export interface QuickDraft {
  step: number;
  country: string | null;
  packSlug: string | null;
  lang: string | null;
  presets: string[];
  /** Cost regions of the chosen pack to load; null = all of them. */
  costRegions: string[] | null;
  answers: Record<string, Answer>;
  menu: MenuDraft | null;
}

const EMPTY: QuickDraft = { step: 0, country: null, packSlug: null, lang: null, presets: [], costRegions: null, answers: {}, menu: null };

export function loadQuickDraft(): QuickDraft {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw) as Partial<QuickDraft>;
    return { ...EMPTY, ...parsed, step: Math.min(LAST_STEP, Math.max(0, Number(parsed.step) || 0)) };
  } catch {
    return EMPTY;
  }
}

function saveQuickDraft(d: QuickDraft) {
  try {
    localStorage.setItem(DRAFT_KEY, JSON.stringify(d));
  } catch {
    /* storage unavailable: the draft lives for this visit */
  }
}

export function clearQuickDraft() {
  try {
    localStorage.removeItem(DRAFT_KEY);
  } catch {
    /* ignore */
  }
}

interface DoneSummary {
  presetLabel: string | null;
  enabledCount: number;
  language: string;
  packInstalled: boolean;
  menuRows: number;
  costRegions: string[];
}

/** Names of the cost regions that will load: the pick, or all the pack declares. */
function costRegionNames(pack: InstalledPartnerPack | null, selected: string[] | null): string[] {
  if (!pack) return [];
  const ids = selected ?? pack.cwicr_regions;
  return ids.map((id) => CWICR_DATABASES.find((d) => d.id === id)?.name ?? id);
}

function useOnline(): boolean {
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine));
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  return online;
}

/** The browser's country, when the locale names one. */
function browserCountry(): string | null {
  const tag = typeof navigator !== 'undefined' ? navigator.language : '';
  const region = tag.split('-')[1]?.toLowerCase();
  return region && COUNTRY_LANGUAGES[region] ? region : null;
}

export function QuickOnboarding({ onAdvanced }: { onAdvanced: () => void }) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const onboardingKey = useMeOnboardingQueryKey();
  const syncFromServer = useModuleStore((s) => s.syncFromServer);
  const addToast = useToastStore((s) => s.addToast);
  const roleIsAdmin = normalizeRole(useAuthStore((s) => s.userRole)) === 'admin';
  // The server decides who may publish; the local role only covers the first paint.
  const { data: companyMenu } = useCompanyMenu();
  const isAdmin = companyMenu?.can_publish ?? roleIsAdmin;
  const online = useOnline();
  const [draft, setDraft] = useState<QuickDraft>(() => {
    const d = loadQuickDraft();
    return d.country ? d : { ...d, country: browserCountry() };
  });
  const [previous, setPrevious] = useState<string[] | undefined>(undefined);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [summary, setSummary] = useState<DoneSummary | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => saveQuickDraft(draft), [draft]);
  const update = useCallback((patch: Partial<QuickDraft>) => setDraft((d) => ({ ...d, ...patch })), []);

  // Focus moves to the step heading on every step change.
  useEffect(() => {
    const id = requestAnimationFrame(() =>
      bodyRef.current?.querySelector<HTMLElement>('[data-step-heading]')?.focus({ preventScroll: true }),
    );
    return () => cancelAnimationFrame(id);
  }, [draft.step]);

  const presetsQuery = useQuery({
    queryKey: ['onboarding-presets'],
    queryFn: () => apiGet<CompanyPresetAPI[]>('/v1/users/onboarding-presets/'),
    staleTime: 5 * 60_000,
  });
  const presets = useMemo(() => presetsQuery.data ?? [], [presetsQuery.data]);
  const packsQuery = useQuery({
    queryKey: ['partner-pack', 'installed'],
    queryFn: fetchInstalledPacks,
    staleTime: 5 * 60_000,
    retry: false,
  });
  const packs = useMemo(() => packsQuery.data?.installed ?? [], [packsQuery.data]);
  const { data: packMenu } = usePackMenuData(draft.packSlug);
  const publish = usePublishMenu();

  const chosen = useMemo(() => new Set(draft.presets), [draft.presets]);
  const baseModules = useMemo(() => {
    const out = new Set<string>();
    for (const key of draft.presets) for (const m of presets.find((p) => p.key === key)?.enabled_modules ?? []) out.add(m);
    return out;
  }, [draft.presets, presets]);
  const recommendedModules = useMemo(
    () => new Set((packMenu?.menu_recommendations ?? []).map((r) => r.module)),
    [packMenu],
  );
  const answers = useMemo(() => {
    const out: Record<string, Answer> = {};
    for (const q of visibleQuestions(chosen)) {
      const a = draft.answers[q.id] ?? defaultAnswer(q, chosen, presets);
      if (a) out[q.id] = a;
    }
    return out;
  }, [chosen, draft.answers, presets]);
  const modules = useMemo(
    () => applyAnswers(new Set([...baseModules, ...recommendedModules]), answers, presets, chosen, CORE_MODULE_KEYS, recommendedModules),
    [baseModules, recommendedModules, answers, presets, chosen],
  );
  // The menu the answers so far build: core rows, essentials of the chosen
  // modules, and one row per pack recommendation (pre-ticked, removable later).
  const computedRoutes = useMemo(() => {
    const recRows = [...recommendedModules].flatMap((m) => routesForModules(new Set([m]), 'advanced').slice(0, 1));
    return [...new Set([...quickRoutes(modules), ...recRows])];
  }, [modules, recommendedModules]);
  const menu = draft.menu ?? draftFromRoutes(computedRoutes);
  const liveRoutes = draft.step >= LAST_STEP ? menu.routes : draftFromRoutes(computedRoutes).routes;

  // Highlight what the last answer added.
  const lastRoutes = useRef<string[]>(liveRoutes);
  useEffect(() => {
    if (lastRoutes.current.join() !== liveRoutes.join()) {
      setPrevious(lastRoutes.current);
      lastRoutes.current = liveRoutes;
    }
  }, [liveRoutes]);

  const country = draft.country;
  const locale = i18n.language || 'en';
  const cName = country ? countryName(country, locale) : null;
  const countryPacks = useMemo(
    () => packs.filter((p) => country && packCountryCode(p) === country && p.type !== 'industry'),
    [packs, country],
  );
  const ownPack = countryPacks.find(isCountrysOwnPack) ?? null;

  const goto = (step: number) => {
    if (step === LAST_STEP && !draft.menu) update({ step, menu: draftFromRoutes(computedRoutes) });
    else update({ step });
  };
  const canContinue =
    draft.step === 0 || (draft.step === 1 && !!country) || (draft.step === 2 && draft.presets.length > 0) || draft.step >= 3;

  const switchToAdvanced = () => {
    try {
      localStorage.setItem(ONBOARDING_MODE_KEY, 'advanced');
    } catch {
      /* ignore */
    }
    // The Advanced wizard opens on the same answers: profile and modules.
    saveWizardProgress({
      step: draft.presets.length ? 2 : 0,
      visited: draft.presets.length ? [0, 1, 2] : [0],
      companyType: draft.presets[0] ?? null,
      enabledModules: [...modules],
    });
    onAdvanced();
  };

  const finishLater = () => {
    queryClient.setQueryData<MeOnboarding | undefined>(onboardingKey, (old) => (old ? { ...old, completed: true } : old));
    void markOnboardingCompleted().then((saved) => saved && queryClient.setQueryData(onboardingKey, saved));
    navigate('/dashboard');
  };

  const apply = async () => {
    setSaving(true);
    setError(null);
    const lang = draft.lang ?? languagesFor(country)[0] ?? 'en';
    try {
      if (isAdmin) await publish.mutateAsync({ payload: docFromDraft(menu, []), note: 'Quick setup' });
      // Nothing is switched off: the menu shapes the sidebar, every module stays enabled.
      const saved = await apiPost<MeOnboarding>('/v1/users/me/onboarding/', {
        company_type: draft.presets[0] ?? null,
        enabled_modules: ALL_MODULES.filter((m) => !m.core).map((m) => m.key),
        completed: true,
      });
      queryClient.setQueryData(onboardingKey, saved);
      try {
        if (draft.presets[0]) localStorage.setItem(COMPANY_TYPE_STORAGE_KEY, draft.presets[0]);
        localStorage.setItem('oe_lang_explicit', '1');
      } catch {
        /* the server copy is the one that counts */
      }
      await syncFromServer();
      await changeLanguage(lang);
      void markOnboardingCompleted();
      const slug = draft.packSlug;
      if (isAdmin && slug && country) {
        // Same streamed install as the Advanced wizard: the banner shows live progress.
        void startBackgroundReadyPackInstall(slug, country, {
          onLanguageReady: () => void changeLanguage(lang),
          ...(draft.costRegions ? { costRegions: draft.costRegions } : {}),
        });
      }
      clearQuickDraft();
      // i18next itself, not this render's `t`: the language changed a moment ago.
      addToast({
        type: 'success',
        title: i18next.t('onboarding.quick_done', { defaultValue: 'Your menu is ready' }),
        message: i18next.t('onboarding.quick_done_body', {
          defaultValue: 'Every other module is under More modules and Ctrl+K. Change the menu any time in Customize menu.',
        }),
      });
      setSummary({
        presetLabel: presets.find((p) => p.key === draft.presets[0])?.label ?? null,
        enabledCount: modules.size,
        language: lang,
        packInstalled: !!(isAdmin && slug && country),
        menuRows: menu.routes.length,
        costRegions: costRegionNames(countryPacks.find((p) => p.slug === slug) ?? null, draft.costRegions),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const stepper = draft.step > 0 && (
    <ol className="flex items-center gap-2 text-xs" aria-label={t('onboarding.quick_steps', { defaultValue: 'Steps' })}>
      {STEPS.map((s, i) => {
        const n = i + 1;
        const done = draft.step > n;
        const current = draft.step === n;
        const labels: Record<string, string> = {
          country: t('onboarding.quick_step_country', { defaultValue: 'Country' }),
          company: t('onboarding.quick_step_company', { defaultValue: 'Company' }),
          questions: t('onboarding.quick_step_questions', { defaultValue: 'Questions' }),
          costs: t('onboarding.quick_step_costs', { defaultValue: 'Cost base' }),
          menu: t('onboarding.quick_step_menu', { defaultValue: 'Menu' }),
        };
        return (
          <li key={s} className="flex items-center gap-2">
            {i > 0 && <span className="h-px w-5 bg-border-light" aria-hidden />}
            <button
              type="button"
              disabled={n > draft.step && !canContinue}
              onClick={() => n <= draft.step + 1 && canContinue && goto(n)}
              aria-current={current ? 'step' : undefined}
              className={clsx('flex items-center gap-1.5 rounded-full px-1 py-0.5', current ? 'font-semibold text-content-primary' : 'text-content-tertiary')}
            >
              <span
                className={clsx(
                  'flex h-5 w-5 items-center justify-center rounded-full text-2xs font-semibold',
                  done ? 'text-semantic-success' : current ? 'bg-oe-blue text-white' : 'border border-border-light',
                )}
              >
                {done ? <Check size={13} aria-hidden /> : n}
              </span>
              {labels[s]}
            </button>
          </li>
        );
      })}
    </ol>
  );

  const modeSwitch = (
    <div className="flex h-8 rounded-lg border border-border-light p-0.5" role="group" aria-label={t('onboarding.quick_mode', { defaultValue: 'Setup mode' })}>
      <button type="button" data-oe-segment aria-pressed className="rounded-sm bg-surface-secondary px-2.5 text-xs font-medium text-content-primary">
        {t('onboarding.quick', { defaultValue: 'Quick' })}
      </button>
      <button type="button" data-oe-segment data-testid="quick-to-advanced" aria-pressed={false} onClick={switchToAdvanced} className="rounded-sm px-2.5 text-xs font-medium text-content-tertiary hover:text-content-primary">
        {t('onboarding.advanced', { defaultValue: 'Advanced' })}
      </button>
    </div>
  );

  const overline = (n: number) => t('onboarding.quick_step_of', { defaultValue: 'Step {{n}} of {{total}}', n, total: LAST_STEP });
  const preview = (
    <div className="hidden min-h-0 w-[260px] shrink-0 flex-col gap-2 lg:flex">
      <MenuPreview className="min-h-0 flex-1" routes={liveRoutes} previous={previous} />
      <ChangeSummary before={previous ?? liveRoutes} after={liveRoutes} />
    </div>
  );

  const footer = (
    <>
      {draft.step === 0 ? (
        <Button variant="secondary" onClick={finishLater}>
          {t('onboarding.quick_finish_later', { defaultValue: 'Finish later' })}
        </Button>
      ) : (
        <Button variant="secondary" icon={<ArrowLeft size={14} />} onClick={() => goto(draft.step - 1)}>
          {t('common.back', { defaultValue: 'Back' })}
        </Button>
      )}
      {draft.step >= 2 && (
        <span className="hidden items-center gap-1.5 rounded-full bg-surface-secondary px-2.5 py-1 text-xs text-content-secondary sm:flex">
          <LayoutGrid size={12} aria-hidden />
          {t('onboarding.quick_menu_size', { defaultValue: 'Rows in your menu: {{n}}', n: liveRoutes.length })}
        </span>
      )}
      <div className="ms-auto flex items-center gap-3">
        {!online && (
          <span className="flex items-center gap-1 text-xs text-semantic-warning">
            <WifiOff size={13} aria-hidden />
            {t('menu_studio.offline', { defaultValue: 'Offline: your draft is kept on this device' })}
          </span>
        )}
        {draft.step === 2 && (
          <span className="text-xs text-content-tertiary">
            {t('onboarding.quick_selected', { defaultValue: 'Selected: {{n}}', n: draft.presets.length })}
          </span>
        )}
        {draft.step < LAST_STEP ? (
          <Button
            variant="primary"
            data-testid="quick-next"
            disabled={!canContinue}
            onClick={() => goto(draft.step + 1)}
            icon={<ArrowRight size={14} />}
            iconPosition="right"
          >
            {draft.step === 0
              ? t('onboarding.quick_start_setup', { defaultValue: 'Start Quick setup' })
              : draft.step === LAST_STEP - 1
                ? t('onboarding.quick_review_menu', { defaultValue: 'Review menu' })
                : t('common.continue', { defaultValue: 'Continue' })}
          </Button>
        ) : (
          <Button variant="primary" data-testid="quick-apply" loading={saving} disabled={!online || saving} onClick={apply} icon={<Check size={14} />}
            title={!online ? t('menu_studio.offline_publish', { defaultValue: 'Publishing needs a connection' }) : undefined}>
            {t('onboarding.quick_apply', { defaultValue: 'Apply menu' })}
          </Button>
        )}
      </div>
    </>
  );

  if (summary) {
    return (
      <StudioShell
        testId="quick-summary"
        title={t('onboarding.quick_title', { defaultValue: 'Set up your company' })}
        subtitle={t('onboarding.quick_summary_subtitle', { defaultValue: 'Done. This is what is set up.' })}
        footer={
          <Button className="ms-auto" variant="primary" data-testid="quick-open-app" icon={<ArrowRight size={14} />} iconPosition="right" onClick={() => navigate('/dashboard')}>
            {t('onboarding.quick_open_app', { defaultValue: 'Open my dashboard' })}
          </Button>
        }
      >
        <div className="mx-auto w-full max-w-2xl" data-testid="quick-summary-body">
          <SetupSummary
            packInstalled={summary.packInstalled}
            presetLabel={summary.presetLabel}
            enabledCount={summary.enabledCount}
            language={summary.language}
            onEdit={() => navigate('/settings')}
            onLeave={() => undefined}
          />
          <ul className="mt-3 grid gap-2 text-sm text-content-secondary sm:grid-cols-2">
            <li className="rounded-lg bg-surface-secondary px-3 py-2" data-testid="quick-summary-menu">
              {t('onboarding.quick_summary_menu', { defaultValue: 'Rows in your menu: {{n}}', n: summary.menuRows })}
            </li>
            <li className="rounded-lg bg-surface-secondary px-3 py-2" data-testid="quick-summary-costs">
              {summary.costRegions.length
                ? t('onboarding.quick_summary_costs', { defaultValue: 'Cost databases loading: {{list}}', list: fmtList(summary.costRegions) })
                : t('onboarding.quick_summary_no_costs', { defaultValue: 'No cost database yet. Load one any time in Costs.' })}
            </li>
          </ul>
        </div>
      </StudioShell>
    );
  }

  return (
    <StudioShell
      testId="quick-onboarding"
      title={t('onboarding.quick_title', { defaultValue: 'Set up your company' })}
      subtitle={t('onboarding.quick_subtitle', { defaultValue: 'Quick setup, about a minute' })}
      center={stepper}
      actions={modeSwitch}
      onClose={finishLater}
      footer={footer}
    >
      <div ref={bodyRef} className="flex min-h-0 flex-1 flex-col">
        {error && (
          <div role="alert" className="mb-3 flex items-center gap-2 rounded-lg border border-semantic-error/30 bg-semantic-error-bg px-3 py-2 text-sm text-semantic-error">
            <span className="min-w-0 flex-1">
              {t('menu_studio.save_failed', { defaultValue: 'The menu could not be saved. Your draft is kept.' })} {error}
            </span>
            <Button size="sm" variant="secondary" onClick={apply}>
              {t('common.retry', { defaultValue: 'Retry' })}
            </Button>
          </div>
        )}
        {draft.step === 0 && <StepWelcome onQuick={() => goto(1)} onAdvanced={switchToAdvanced} />}
        {draft.step === 1 && (
          <StepCountry
            overline={overline(1)}
            country={country}
            packs={packs}
            packsLoading={packsQuery.isLoading}
            packSlug={draft.packSlug}
            lang={draft.lang}
            onCountry={(c) => {
              const own = packs.find((p) => packCountryCode(p) === c && isCountrysOwnPack(p));
              update({ country: c, packSlug: own?.slug ?? null, lang: null, menu: null });
            }}
            onPack={(slug) => update({ packSlug: slug, menu: null })}
            onLang={(l) => update({ lang: l })}
            ownPack={ownPack}
            countryPacks={countryPacks}
          />
        )}
        {draft.step === 2 && (
          <div className="flex min-h-0 flex-1 flex-col">
            <StepHeading
              overline={overline(2)}
              title={t('onboarding.quick_company_title', { defaultValue: 'What does your company do?' })}
              lead={t('onboarding.quick_company_lead', { defaultValue: 'Pick every kind of work you do. The menu on the left grows as you pick.' })}
            />
            <div className="flex min-h-0 flex-1 gap-4">
              {preview}
              <StepCompany
                presets={presets}
                loading={presetsQuery.isLoading}
                failed={presetsQuery.isError}
                onRetry={() => void presetsQuery.refetch()}
                chosen={chosen}
                onToggle={(key) =>
                  update({
                    presets: chosen.has(key) ? draft.presets.filter((k) => k !== key) : [...draft.presets, key],
                    menu: null,
                    answers: {},
                  })
                }
                packName={ownPack ? cName : null}
                recommendations={packMenu?.menu_recommendations ?? []}
                onChangeCountry={() => goto(1)}
              />
            </div>
          </div>
        )}
        {draft.step === 3 && (
          <div className="flex min-h-0 flex-1 flex-col">
            <StepHeading
              overline={overline(3)}
              title={t('onboarding.quick_questions_title', { defaultValue: 'A few questions' })}
              lead={t('onboarding.quick_questions_lead', {
                defaultValue: 'Yes adds the screens listed under each question. No leaves them out. Watch the menu on the left.',
              })}
            />
            <div className="flex min-h-0 flex-1 gap-4">
              {preview}
              <StepQuestions
                chosen={chosen}
                presets={presets}
                answers={answers}
                touched={draft.answers}
                onAnswer={(id, a) => update({ answers: { ...draft.answers, [id]: a }, menu: null })}
              />
            </div>
          </div>
        )}
        {draft.step === 4 && (
          <StepCosts
            overline={overline(4)}
            pack={countryPacks.find((p) => p.slug === draft.packSlug) ?? null}
            selected={draft.costRegions}
            onChange={(costRegions) => update({ costRegions })}
          />
        )}
        {draft.step === 5 && (
          <div className="flex min-h-0 flex-1 flex-col">
            <StepHeading
              overline={overline(5)}
              title={t('menu_studio.title', { defaultValue: 'Menu Studio' })}
              lead={t('menu_studio.lead', {
                defaultValue:
                  'The menu on the left is what your company sees. Drag rows or section headers to reorder, double click a row or press F2 to rename. Every module stays reachable under More modules and Ctrl+K.',
              })}
            />
            <MenuStudioEditor
              draft={menu}
              onChange={(next) => update({ menu: next })}
              previous={previous}
              modules={modules}
              pack={packMenu}
              countryName={cName}
              presets={presets}
              chosenPresets={chosen}
              canEditCompany={isAdmin}
            />
          </div>
        )}
      </div>
    </StudioShell>
  );
}

// ── Step 0: Quick or Advanced ────────────────────────────────────────────────

function StepWelcome({ onQuick, onAdvanced }: { onQuick: () => void; onAdvanced: () => void }) {
  const { t } = useTranslation();
  const miniRows = ['/', '/projects', '/files', '/boq', '/costs', '/schedule', '/tenders', '/daily-diary', '/inspections', '/contracts', '/changeorders', '/rfi', '/meetings', '/safety', '/punchlist', '/finance'];
  const steps = (keys: [string, string][]) => (
    <ol className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-content-secondary">
      {keys.map(([k, d], i) => (
        <li key={k} className="flex items-center gap-2">
          <span className="flex h-4 w-4 items-center justify-center rounded-full bg-surface-secondary text-2xs">{i + 1}</span>
          {t(k, { defaultValue: d })}
        </li>
      ))}
    </ol>
  );
  const stat = (value: string, label: string) => (
    <div className="rounded-lg bg-surface-secondary px-3 py-2">
      <div className="text-lg font-semibold text-content-primary">{value}</div>
      <div className="text-2xs text-content-tertiary">{label}</div>
    </div>
  );
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <StepHeading
        overline={t('onboarding.quick_welcome', { defaultValue: 'Welcome' })}
        title={t('onboarding.quick_how', { defaultValue: 'How do you want to set up?' })}
        lead={t('onboarding.quick_how_lead', {
          defaultValue: 'Quick gives you a menu that fits your company in about a minute. Advanced walks through every setting.',
        })}
      />
      <div className="grid gap-4 md:grid-cols-2" role="radiogroup">
        <button
          type="button"
          role="radio"
          aria-checked
          onClick={onQuick}
          className="group flex flex-col overflow-hidden rounded-xl border-2 border-oe-blue bg-surface-primary text-left"
        >
          <div className="relative flex h-44 gap-4 bg-oe-blue/5 px-4 pt-3">
            <div className="w-44 overflow-hidden rounded-t-lg border border-b-0 border-border-light bg-surface-primary p-2.5 shadow-sm" aria-hidden>
              <div className="mb-1 h-1.5 w-16 rounded-full bg-border-light" aria-hidden />
              {miniRows.map((r, i) => {
                const item = NAV_ITEM(r);
                const added = i > 5 && i < 11;
                return (
                  <div key={r} className={clsx('flex items-center gap-1.5 text-2xs leading-[15px]', added ? 'font-medium text-oe-blue' : 'text-content-secondary')}>
                    <span className={clsx('h-1.5 w-1.5 shrink-0 rounded-sm', added ? 'bg-oe-blue' : 'bg-border-light')} aria-hidden />
                    <span className="truncate">{item ? t(item.labelKey, { defaultValue: item.defaultLabel ?? item.labelKey }) : r}</span>
                  </div>
                );
              })}
            </div>
            <div className="ms-auto mt-2 h-fit rounded-xl border border-border-light bg-surface-primary px-4 py-3 text-center shadow-sm">
              <Clock size={18} className="mx-auto text-oe-blue" aria-hidden />
              <div className="text-xl font-semibold text-content-primary">{t('onboarding.quick_one_min', { defaultValue: '~1 min' })}</div>
              <div className="text-2xs text-content-tertiary">{t('onboarding.quick_to_menu', { defaultValue: 'to a ready menu' })}</div>
            </div>
            <span className="absolute end-3 top-3 flex h-5 w-5 items-center justify-center rounded-full bg-oe-blue text-white">
              <Check size={12} aria-hidden />
            </span>
          </div>
          <div className="space-y-3 p-4">
            <div className="flex items-center gap-3">
              <Hex icon={Zap} active />
              <div>
                <div className="text-lg font-semibold text-content-primary">{t('onboarding.quick', { defaultValue: 'Quick' })}</div>
                <span className="rounded-full bg-semantic-success-bg px-2 py-0.5 text-2xs font-medium text-semantic-success">
                  {t('onboarding.quick_recommended', { defaultValue: 'Recommended' })}
                </span>
              </div>
            </div>
            <p className="text-sm text-content-secondary">
              {t('onboarding.quick_card_body', {
                defaultValue: 'Your country, what your company does and a few yes or no questions. You get a ready menu you can still fine-tune in Menu Studio.',
              })}
            </p>
            <div className="grid grid-cols-3 gap-2">
              {stat('4', t('onboarding.quick_stat_steps', { defaultValue: 'steps' }))}
              {stat('5', t('onboarding.quick_stat_questions', { defaultValue: 'questions' }))}
              {stat('1', t('onboarding.quick_stat_menu', { defaultValue: 'ready menu' }))}
            </div>
            {steps([
              ['onboarding.quick_s1', 'Country and language'],
              ['onboarding.quick_s2', 'What your company does'],
              ['onboarding.quick_s3', 'A few questions'],
              ['onboarding.quick_s4', 'Review in Menu Studio'],
            ])}
          </div>
        </button>
        <button
          type="button"
          role="radio"
          aria-checked={false}
          onClick={onAdvanced}
          className="flex flex-col overflow-hidden rounded-xl border border-border-light bg-surface-primary text-left hover:border-content-tertiary"
        >
          <div className="flex h-44 items-center gap-4 bg-surface-secondary px-4">
            <div className="grid grid-cols-4 gap-2">
              {Array.from({ length: 12 }, (_, i) => (
                <span key={i} className="flex h-8 w-10 items-center justify-center rounded-md border border-border-light bg-surface-primary">
                  <span className={clsx('h-2.5 w-5 rounded-full', i % 3 === 1 ? 'bg-border-light' : 'bg-content-tertiary')} />
                </span>
              ))}
            </div>
            <div className="ms-auto h-fit rounded-xl border border-border-light bg-surface-primary px-4 py-3 text-center shadow-sm">
              <Clock size={18} className="mx-auto text-content-tertiary" aria-hidden />
              <div className="text-xl font-semibold text-content-primary">{t('onboarding.quick_ten_min', { defaultValue: '~10 min' })}</div>
              <div className="text-2xs text-content-tertiary">{t('onboarding.quick_every_setting', { defaultValue: 'every setting' })}</div>
            </div>
          </div>
          <div className="space-y-3 p-4">
            <div className="flex items-center gap-3">
              <Hex icon={ShieldCheck} />
              <div>
                <div className="text-lg font-semibold text-content-primary">{t('onboarding.advanced', { defaultValue: 'Advanced' })}</div>
                <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-2xs font-medium text-content-secondary">
                  {t('onboarding.quick_about_ten', { defaultValue: 'About ten minutes' })}
                </span>
              </div>
            </div>
            <p className="text-sm text-content-secondary">
              {t('onboarding.quick_adv_body', {
                defaultValue: 'Every setting in one guided wizard: profile, modules one by one, regional settings, demo data and your team.',
              })}
            </p>
            <div className="grid grid-cols-3 gap-2">
              {stat('4', t('onboarding.quick_stat_steps', { defaultValue: 'steps' }))}
              {stat(String(ALL_MODULES.length), t('onboarding.quick_stat_modules', { defaultValue: 'modules, one by one' }))}
              {stat('+', t('onboarding.quick_stat_demo', { defaultValue: 'demo data and team' }))}
            </div>
            {steps([
              ['onboarding.quick_a1', 'Company profile'],
              ['onboarding.quick_a2', 'Modules, one by one'],
              ['onboarding.quick_a3', 'Regional settings'],
              ['onboarding.quick_a4', 'Demo project and team'],
            ])}
          </div>
        </button>
      </div>
      <p className="mt-3 flex items-center justify-center gap-1.5 text-xs text-content-tertiary">
        <Info size={12} aria-hidden />
        {t('onboarding.quick_not_sure', {
          defaultValue: 'Not sure? Start Quick. You can switch to Advanced at any time, your answers are kept.',
        })}
      </p>
    </div>
  );
}

/** A lucide icon on a hexagon tile, the concept's mark for a company type. */
export function Hex({ icon: Icon, active = false }: { icon: LucideIcon; active?: boolean }) {
  return (
    <span
      className={clsx('flex h-9 w-9 shrink-0 items-center justify-center', active ? 'bg-oe-blue text-white' : 'bg-surface-secondary text-content-secondary')}
      style={{ clipPath: 'polygon(25% 3%, 75% 3%, 100% 50%, 75% 97%, 25% 97%, 0% 50%)' }}
      aria-hidden
    >
      <Icon size={16} strokeWidth={1.75} />
    </span>
  );
}

// ── Step 1: country and language ─────────────────────────────────────────────

function StepCountry({
  overline,
  country,
  packs,
  packsLoading,
  packSlug,
  lang,
  onCountry,
  onPack,
  onLang,
  ownPack,
  countryPacks,
}: {
  overline: string;
  country: string | null;
  packs: InstalledPartnerPack[];
  packsLoading: boolean;
  packSlug: string | null;
  lang: string | null;
  onCountry: (c: string) => void;
  onPack: (slug: string | null) => void;
  onLang: (l: string) => void;
  ownPack: InstalledPartnerPack | null;
  countryPacks: InstalledPartnerPack[];
}) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language || 'en';
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<'all' | 'pack' | 'generic'>('all');
  const [allLangs, setAllLangs] = useState(false);
  const packFor = useMemo(() => {
    const m = new Map<string, InstalledPartnerPack>();
    for (const p of packs) {
      const c = packCountryCode(p);
      if (c && isCountrysOwnPack(p) && !m.has(c)) m.set(c, p);
    }
    return m;
  }, [packs]);
  const countries = useMemo(() => {
    const all = [...new Set([...QUICK_COUNTRIES, ...packFor.keys()])].filter((c) => c !== 'xx');
    return all
      .map((code) => ({ code, name: countryName(code, locale), pack: packFor.get(code) ?? null }))
      .sort((a, b) => a.name.localeCompare(b.name, locale));
  }, [packFor, locale]);
  const q = query.trim().toLocaleLowerCase(locale);
  const shown = countries.filter((c) => {
    if (filter === 'pack' && !c.pack) return false;
    if (filter === 'generic' && c.pack) return false;
    if (!q) return true;
    const refs = ((c.pack?.metadata?.regulator_refs as string[] | undefined) ?? []).join(' ');
    return `${c.name} ${c.code} ${refs}`.toLocaleLowerCase(locale).includes(q);
  });
  const withPack = countries.filter((c) => c.pack).length;
  const suggested = ['de', 'gb', 'us', 'fr'];
  const langs = allLangs ? allLanguages() : languagesFor(country);
  const chosenLang = lang ?? languagesFor(country)[0] ?? 'en';
  const refs = ((ownPack?.metadata?.regulator_refs as string[] | undefined) ?? []).slice(0, 5);
  const variants = countryPacks.filter((p) => p !== ownPack && packVariantOf(p) === ownPack?.slug);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <StepHeading
        overline={overline}
        title={t('onboarding.quick_country_title', { defaultValue: 'Where do you work?' })}
        lead={t('onboarding.quick_country_lead', {
          defaultValue: 'Your country brings its standards, contract rules, tax and language. Countries with a pack today: {{packs}}. Every other country gets a clean generic setup you can extend.',
          packs: packsLoading ? '…' : withPack,
        })}
      />
      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <section className="flex min-h-0 flex-col rounded-xl border border-border-light bg-surface-primary p-3">
          <label className="relative block">
            <Search size={14} className="absolute start-2.5 top-2.5 text-content-quaternary" aria-hidden />
            <input
              className="oe-input w-full ps-8"
              placeholder={t('onboarding.quick_country_search', {
                defaultValue: 'Search a country, or a standard like DIN 276',
              })}
              aria-label={t('onboarding.quick_country_search_label', { defaultValue: 'Search countries' })}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <div className="mt-2 flex h-8 w-fit rounded-lg border border-border-light p-0.5" role="group">
            {(
              [
                ['all', t('onboarding.quick_filter_all', { defaultValue: 'All' }), countries.length],
                ['pack', t('onboarding.quick_filter_pack', { defaultValue: 'With a pack' }), withPack],
                ['generic', t('onboarding.quick_filter_generic', { defaultValue: 'Generic setup' }), countries.length - withPack],
              ] as const
            ).map(([id, label, n]) => (
              <button
                key={id}
                type="button"
                data-oe-segment
                aria-pressed={filter === id}
                onClick={() => setFilter(id)}
                className={clsx('rounded-sm px-2.5 text-xs font-medium', filter === id ? 'bg-surface-secondary text-content-primary' : 'text-content-tertiary')}
              >
                {label} <span className="tabular-nums text-content-tertiary">{packsLoading && id !== 'all' ? '' : n}</span>
              </button>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5 border-b border-border-light pb-2">
            <span className="oe-overline me-1">{t('onboarding.quick_suggested', { defaultValue: 'Suggested' })}</span>
            {suggested.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => onCountry(c)}
                aria-pressed={country === c}
                className={clsx(
                  'flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs',
                  country === c ? 'border-oe-blue bg-oe-blue/10 text-oe-blue' : 'border-border-light text-content-secondary',
                )}
              >
                <CountryFlag code={c} size={14} />
                {countryName(c, locale)}
              </button>
            ))}
          </div>
          <div className="mt-1 min-h-0 flex-1 overflow-y-auto" role="listbox" aria-label={t('onboarding.quick_countries', { defaultValue: 'Countries' })}>
            {packsLoading ? (
              <div className="grid grid-cols-2 gap-2 p-1">
                {Array.from({ length: 10 }, (_, i) => (
                  <Skeleton key={i} className="h-10" />
                ))}
              </div>
            ) : shown.length === 0 ? (
              <p className="p-4 text-center text-sm text-content-tertiary">
                {t('onboarding.quick_no_country', { defaultValue: 'No country matches. Pick the closest one, a generic setup works everywhere.' })}
              </p>
            ) : (
              <ul className="grid grid-cols-1 gap-x-3 sm:grid-cols-2">
                {shown.map((c) => {
                  const std = fmtList(
                    ((c.pack?.metadata?.regulator_refs as string[] | undefined) ?? [])
                      .slice(0, 2)
                      .map((r) => r.split(/[(,]/)[0]!.trim()),
                  );
                  return (
                    <li key={c.code}>
                      <button
                        type="button"
                        role="option"
                        data-country={c.code}
                        aria-selected={country === c.code}
                        onClick={() => onCountry(c.code)}
                        className={clsx(
                          'flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left',
                          country === c.code ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary',
                        )}
                      >
                        <CountryFlag code={c.code} size={22} />
                        <span className="min-w-0">
                          <span className="block truncate text-sm font-medium text-content-primary">{c.name}</span>
                          <span className={clsx('block truncate text-2xs', c.pack ? 'text-semantic-success' : 'text-content-tertiary')}>
                            {c.pack
                              ? t('onboarding.quick_pack_available', { defaultValue: 'Pack available: {{std}}', std: std || c.pack.partner_name })
                              : t('onboarding.quick_generic', { defaultValue: 'Generic setup' })}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </section>

        <section className="min-h-0 overflow-y-auto rounded-xl border border-border-light bg-surface-primary p-4" aria-live="polite">
          {!country ? (
            <p className="py-10 text-center text-sm text-content-tertiary">
              {t('onboarding.quick_pick_country', { defaultValue: 'Pick a country to see what it brings.' })}
            </p>
          ) : (
            <div className="space-y-4">
              <div className="flex items-center gap-3">
                <CountryFlag code={country} size={36} />
                <div>
                  <div className="text-lg font-semibold text-content-primary">{countryName(country, locale)}</div>
                  <div className="text-xs text-content-tertiary">
                    {ownPack?.partner_name ?? t('onboarding.quick_generic', { defaultValue: 'Generic setup' })}
                  </div>
                </div>
              </div>
              {ownPack && (
                <div>
                  <div className="oe-overline mb-1.5">{t('onboarding.quick_region', { defaultValue: 'Region' })}</div>
                  <div className="flex flex-wrap gap-1.5">
                    {[ownPack, ...variants].map((p) => (
                      <button
                        key={p.slug}
                        type="button"
                        aria-pressed={packSlug === p.slug}
                        onClick={() => onPack(p.slug)}
                        className={clsx(
                          'rounded-full border px-2.5 py-1 text-xs',
                          packSlug === p.slug ? 'border-oe-blue bg-oe-blue/10 text-oe-blue' : 'border-border-light text-content-secondary',
                        )}
                      >
                        {p === ownPack
                          ? t('onboarding.quick_whole_country', { defaultValue: 'Whole country' })
                          : p.partner_name}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {refs.length > 0 && (
                <div>
                  <div className="oe-overline mb-1.5">{t('onboarding.quick_pack_brings', { defaultValue: 'What the pack brings' })}</div>
                  <ul className="space-y-2">
                    {refs.map((r) => (
                      <li key={r} className="flex items-start gap-2 text-sm text-content-primary">
                        <ShieldCheck size={15} className="mt-0.5 shrink-0 text-oe-blue" aria-hidden />
                        {r}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {ownPack && (
                <div className="grid grid-cols-3 gap-2">
                  <Tile label={t('onboarding.quick_currency', { defaultValue: 'Currency' })} value={ownPack.default_currency} />
                  <Tile label={t('onboarding.quick_rule_packs', { defaultValue: 'Rule packs' })} value={String(ownPack.validation_rule_packs.length)} />
                  <Tile label={t('onboarding.quick_cost_regions', { defaultValue: 'Cost databases' })} value={String(ownPack.cwicr_regions.length)} />
                </div>
              )}
              <div>
                <div className="oe-overline mb-1.5">{t('onboarding.quick_language', { defaultValue: 'Interface language' })}</div>
                <div className="grid grid-cols-2 gap-2" role="radiogroup">
                  {langs.map((code) => {
                    const n = languageNames(code, locale);
                    const flag = code.split('-')[1]?.toLowerCase() ?? (code === 'en' ? 'gb' : code);
                    return (
                      <button
                        key={code}
                        type="button"
                        role="radio"
                        aria-checked={chosenLang === code}
                        onClick={() => onLang(code)}
                        className={clsx(
                          'flex items-center gap-2 rounded-lg border px-2.5 py-2 text-left',
                          chosenLang === code ? 'border-oe-blue bg-oe-blue/5' : 'border-border-light hover:border-content-tertiary',
                        )}
                      >
                        <CountryFlag code={flag} size={16} />
                        <span className="min-w-0">
                          <span className="block truncate text-sm font-medium text-content-primary">{n.native}</span>
                          <span className="block truncate text-2xs text-content-tertiary">{n.local}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
                <button type="button" className="mt-2 flex items-center gap-1 text-xs font-medium text-oe-blue" onClick={() => setAllLangs((v) => !v)} aria-expanded={allLangs}>
                  <ChevronDown size={12} className={clsx(allLangs && 'rotate-180')} aria-hidden />
                  {allLangs
                    ? t('onboarding.quick_fewer_langs', { defaultValue: 'Suggested languages only' })
                    : t('onboarding.quick_all_langs', { defaultValue: 'All languages ({{n}})', n: allLanguages().length })}
                </button>
                <p className="mt-2 text-xs text-content-tertiary">
                  {t('onboarding.quick_lang_note', { defaultValue: 'Each person can change it later from the flag at the top right.' })}
                </p>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-surface-secondary px-3 py-2">
      <div className="text-2xs text-content-tertiary">{label}</div>
      <div className="text-sm font-semibold text-content-primary">{value}</div>
    </div>
  );
}

// ── Step 2: company types ────────────────────────────────────────────────────

function StepCompany({
  presets,
  loading,
  failed,
  onRetry,
  chosen,
  onToggle,
  packName,
  recommendations,
  onChangeCountry,
}: {
  presets: CompanyPresetAPI[];
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  chosen: ReadonlySet<string>;
  onToggle: (key: string) => void;
  packName: string | null;
  recommendations: { module: string; standard: string }[];
  onChangeCountry: () => void;
}) {
  const { t } = useTranslation();
  const byKey = new Map(presets.map((p) => [p.key, p]));
  const cards = COMPANY_PROFILE_ORDER.map((k) => byKey.get(k)).filter((p): p is CompanyPresetAPI => !!p);
  const current = new Set(quickRoutes(new Set([...chosen].flatMap((k) => byKey.get(k)?.enabled_modules ?? []))));

  if (failed) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 text-sm text-content-secondary" role="alert">
        {t('onboarding.quick_presets_failed', { defaultValue: 'Company types could not be loaded.' })}
        <Button variant="secondary" onClick={onRetry}>
          {t('common.retry', { defaultValue: 'Retry' })}
        </Button>
      </div>
    );
  }
  return (
    <div className="min-h-0 flex-1 overflow-y-auto pe-1">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" role="group" aria-label={t('onboarding.quick_company_title', { defaultValue: 'What does your company do?' })}>
        {loading
          ? Array.from({ length: 9 }, (_, i) => <Skeleton key={i} className="h-36 rounded-xl" />)
          : cards.map((p) => {
              const on = chosen.has(p.key);
              const adds = quickRoutes(new Set(p.enabled_modules)).filter((r) => !current.has(r) && !CORE_ROUTES.includes(r));
              const names = adds.slice(0, 3).map((r) => {
                const item = NAV_ITEM(r);
                return item ? t(item.labelKey, { defaultValue: item.defaultLabel ?? item.labelKey }) : r;
              });
              return (
                <button
                  key={p.key}
                  type="button"
                  role="checkbox"
                  aria-checked={on}
                  data-preset={p.key}
                  onClick={() => onToggle(p.key)}
                  className={clsx(
                    'relative flex flex-col gap-2 rounded-xl border bg-surface-primary p-4 text-left transition-colors',
                    on ? 'border-oe-blue ring-1 ring-oe-blue' : 'border-border-light hover:border-content-tertiary',
                  )}
                >
                  <Hex icon={getPresetIcon(p.icon)} active={on} />
                  <span className="text-base font-semibold text-content-primary">
                    {t(`onboarding.company_${p.key}`, { defaultValue: p.label })}
                  </span>
                  <span className="text-xs text-content-secondary">
                    {t(`onboarding.company_${p.key}_desc`, { defaultValue: p.description })}
                  </span>
                  <span className={clsx('pe-6 text-xs', on ? 'text-oe-blue' : 'text-content-tertiary')}>
                    {adds.length === 0
                      ? t('onboarding.quick_adds_nothing', { defaultValue: 'Already in your menu' })
                      : adds.length > 3
                        ? t('onboarding.quick_adds_more', {
                            defaultValue: 'Adds {{names}} +{{n}}',
                            names: fmtList(names),
                            n: adds.length - 3,
                          })
                        : t('onboarding.quick_adds', { defaultValue: 'Adds {{names}}', names: fmtList(names) })}
                  </span>
                  <span
                    className={clsx(
                      'absolute bottom-3 end-3 flex h-5 w-5 items-center justify-center rounded-full border',
                      on ? 'border-oe-blue bg-oe-blue text-white' : 'border-border-light',
                    )}
                    aria-hidden
                  >
                    {on && <Check size={12} />}
                  </span>
                </button>
              );
            })}
        {packName && recommendations.length > 0 && (
          <div className="flex flex-col gap-2 rounded-xl border border-dashed border-oe-blue/40 bg-oe-blue/5 p-4">
            <Hex icon={Globe} active />
            <span className="text-base font-semibold text-content-primary">
              {t('menu_studio.recommended_for', { defaultValue: 'Recommended for {{country}}', country: packName })}
            </span>
            <span className="flex flex-wrap gap-1">
              {[...new Set(recommendations.map((r) => r.standard).filter(Boolean))].slice(0, 4).map((s) => (
                <span key={s} className="rounded-full bg-surface-primary px-2 py-0.5 text-2xs font-medium text-oe-blue">
                  {s}
                </span>
              ))}
            </span>
            <span className="text-xs text-content-secondary">
              {t('onboarding.quick_rec_note', { defaultValue: 'Added for every company type, from the country pack.' })}
            </span>
            <button type="button" className="w-fit text-xs font-medium text-oe-blue" onClick={onChangeCountry}>
              {t('onboarding.quick_change_country', { defaultValue: 'Change country' })}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function NAV_ITEM(route: string) {
  return NAV_ITEM_BY_ROUTE.get(route);
}

// ── Step 3: questions ────────────────────────────────────────────────────────

function StepQuestions({
  chosen,
  presets,
  answers,
  touched,
  onAnswer,
}: {
  chosen: ReadonlySet<string>;
  presets: CompanyPresetAPI[];
  answers: Record<string, Answer>;
  touched: Record<string, Answer>;
  onAnswer: (id: string, a: Answer) => void;
}) {
  const { t } = useTranslation();
  const questions = visibleQuestions(chosen);
  const text: Record<string, [string, string, string, string]> = {
    bim: ['onboarding.q_bim', 'Do you work with BIM or CAD models?', 'onboarding.q_bim_desc', 'Adds the 3D model viewer, model requirements and clash detection. Say no if you work from PDFs.'],
    procurement: ['onboarding.q_procurement', 'Do you run procurement yourselves?', 'onboarding.q_procurement_desc', 'Adds procurement, tenders and supplier catalogues.'],
    site: ['onboarding.q_site', 'Do you manage sites day to day?', 'onboarding.q_site_desc', 'Adds the daily diary, inspections, safety and the punch list.'],
    ai: ['onboarding.q_ai', 'Do you want AI help on estimates?', 'onboarding.q_ai_desc', 'Adds AI estimating and the project chat. AI suggests, a person confirms.'],
    carbon: ['onboarding.q_carbon', 'Do clients ask you for carbon figures?', 'onboarding.q_carbon_desc', 'Adds embodied carbon and sustainability reporting.'],
    units: ['onboarding.q_units', 'Do you sell or lease units?', 'onboarding.q_units_desc', 'Adds plots, buyers, sales and leasing.'],
  };
  const answered = questions.filter((q) => answers[q.id] !== undefined).length;
  const firstOpen = questions.find((q) => answers[q.id] === undefined) ?? questions.find((q) => touched[q.id] === undefined);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!firstOpen || e.altKey || e.ctrlKey || e.metaKey) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;
      if (e.key === 'y' || e.key === 'Y') onAnswer(firstOpen.id, 'yes');
      if (e.key === 'n' || e.key === 'N') onAnswer(firstOpen.id, 'no');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [firstOpen, onAnswer]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto pe-1">
        {questions.map((q) => {
          const Icon = Q_ICONS[q.icon] ?? Box;
          const [tk, td, dk, dd] = text[q.id]!;
          const mods = [...questionModules(q, presets)];
          const rows = routesForModules(new Set(mods), 'essentials').slice(0, 5);
          const preset = touched[q.id] === undefined && answers[q.id] !== undefined;
          return (
            <div key={q.id} className="flex items-center gap-4 rounded-xl border border-border-light bg-surface-primary p-4" role="radiogroup" aria-label={t(tk, { defaultValue: td })}>
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-surface-secondary text-content-secondary">
                <Icon size={16} aria-hidden />
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-base font-semibold text-content-primary">{t(tk, { defaultValue: td })}</div>
                <div className="text-sm text-content-secondary">{t(dk, { defaultValue: dd })}</div>
                {rows.length > 0 && (
                  <div className="mt-0.5 truncate text-xs text-content-tertiary">
                    + {fmtList(rows.map((r) => { const i = NAV_ITEM(r); return i ? t(i.labelKey, { defaultValue: i.defaultLabel ?? i.labelKey }) : r; }))}
                  </div>
                )}
                {preset && chosen.size > 0 && (
                  <span className="mt-1 inline-flex items-center gap-1 rounded-full bg-oe-blue/10 px-2 py-0.5 text-2xs text-oe-blue">
                    <Info size={11} aria-hidden />
                    {t('onboarding.quick_preset_by_type', { defaultValue: 'Set by your company type, change if needed' })}
                  </span>
                )}
              </div>
              <div className="flex h-9 shrink-0 rounded-lg border border-border-light bg-surface-secondary p-0.5">
                {(['yes', 'no'] as Answer[]).map((a) => (
                  <button
                    key={a}
                    type="button"
                    role="radio"
                    aria-checked={answers[q.id] === a}
                    data-answer={`${q.id}:${a}`}
                    onClick={() => onAnswer(q.id, a)}
                    className={clsx(
                      'w-16 rounded-md text-sm font-medium transition-colors',
                      answers[q.id] === a ? (a === 'yes' ? 'bg-oe-blue text-white' : 'bg-surface-primary text-content-primary shadow-sm') : 'text-content-secondary',
                    )}
                  >
                    {a === 'yes' ? t('onboarding.q_yes', { defaultValue: 'Yes' }) : t('onboarding.q_no', { defaultValue: 'No' })}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      <div className="mt-2 flex shrink-0 items-center justify-between text-xs text-content-tertiary">
        <span>{t('onboarding.quick_keys', { defaultValue: 'Keys: Y or N answers the first open question.' })}</span>
        <span className="flex items-center gap-2">
          <span className="h-1.5 w-24 overflow-hidden rounded-full bg-surface-secondary">
            <span className="block h-full bg-oe-blue" style={{ width: `${(answered / Math.max(1, questions.length)) * 100}%` }} />
          </span>
          {t('onboarding.quick_answered', { defaultValue: '{{n}} of {{total}} answered', n: answered, total: questions.length })}
        </span>
      </div>
    </div>
  );
}


// ── Step 4: cost base ────────────────────────────────────────────────────────

function StepCosts({
  overline,
  pack,
  selected,
  onChange,
}: {
  overline: string;
  pack: InstalledPartnerPack | null;
  selected: string[] | null;
  onChange: (regions: string[] | null) => void;
}) {
  const { t } = useTranslation();
  const regions = pack?.cwicr_regions ?? [];
  const chosen = new Set(selected ?? regions);
  const toggle = (id: string) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange(next.size === regions.length ? null : [...next]);
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto" data-testid="quick-costs">
      <StepHeading
        overline={overline}
        title={t('onboarding.quick_costs_title', { defaultValue: 'Which cost base do you want?' })}
        lead={t('onboarding.quick_costs_lead', {
          defaultValue: 'Prices for estimating load in the background while you work. You can add or change cost databases later in Costs.',
        })}
      />
      {regions.length === 0 ? (
        <p className="rounded-xl border border-border-light bg-surface-secondary px-4 py-3 text-sm text-content-secondary" data-testid="quick-costs-none">
          {t('onboarding.quick_costs_none', {
            defaultValue: 'No country pack with a cost base is chosen, so nothing loads now. Open Costs any time to load one.',
          })}
        </p>
      ) : (
        <ul className="grid gap-2 sm:grid-cols-2" role="group" aria-label={t('onboarding.quick_cost_regions', { defaultValue: 'Cost databases' })}>
          {regions.map((id) => {
            const db = CWICR_DATABASES.find((d) => d.id === id);
            const on = chosen.has(id);
            return (
              <li key={id}>
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={on}
                  data-testid={`quick-cost-${id}`}
                  onClick={() => toggle(id)}
                  className={clsx(
                    'flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-start',
                    on ? 'border-oe-blue bg-oe-blue/5' : 'border-border-light bg-surface-primary',
                  )}
                >
                  {db && <CountryFlag code={db.flagId} size={18} />}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-content-primary">{db?.name ?? id}</span>
                    {db && <span className="block truncate text-2xs text-content-tertiary">{db.city} · {db.currency}</span>}
                  </span>
                  {on && <Check size={14} className="text-oe-blue" aria-hidden />}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
