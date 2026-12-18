// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The full-page chat opened for cost questions: price region, where to go next and which model answers. */
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Bot, Calculator, Globe, MessageSquare, Search } from 'lucide-react';
import { DismissibleInfo, IntroRichText } from '@/shared/ui';
import { DataPathsButton } from '@/shared/ui/DataPaths/DataPathsButton';
import { apiGet } from '@/shared/lib/api';
import { REGION_MAP } from '@/stores/useCostDatabaseStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';

/** A region code from a link, or "" when it cannot be one. */
export function knownRegion(raw: string | null): string {
  return raw && /^[A-Za-z0-9_]{2,50}$/.test(raw) ? raw : '';
}

/** "Germany (DE_BERLIN)" in the reader's language; the code alone for a region of one's own. */
export function regionLabel(code: string, language: string): string {
  const country = REGION_MAP[code]?.flag;
  if (!country) return code;
  try {
    return `${new Intl.DisplayNames([language], { type: 'region' }).of(country.toUpperCase())} (${code})`;
  } catch {
    return `${REGION_MAP[code]!.name} (${code})`;
  }
}

export function AdvisorBar({ region, onRegion, provider }: { region: string; onRegion: (region: string) => void; provider: string }) {
  const { t, i18n } = useTranslation();
  // Only installed price bases: any other region would have no rates to answer from.
  const installed = useQuery({ queryKey: ['costs', 'regions'], queryFn: () => apiGet<string[]>('/v1/costs/regions/') }).data ?? [];
  const regions = region && !installed.includes(region) ? [region, ...installed] : installed;
  const project = useProjectContextStore((s) => (s.activeProjectId ? s.activeProjectName : ''));
  const more = t('advisor.intro_more', { defaultValue: '' });
  const links = [
    { to: '/costs', icon: Search, label: t('advisor.intro_link_costs', { defaultValue: 'Cost database' }) },
    { to: '/ai-estimate', icon: Calculator, label: t('nav.ai_estimate', { defaultValue: 'AI Quick Estimate' }) },
    { to: '/ai-agents', icon: Bot, label: t('nav.ai_agents', { defaultValue: 'AI Agents' }) },
    { to: '/chat', icon: MessageSquare, label: t('nav.erp_chat', { defaultValue: 'AI Chat' }) },
  ];
  return (
    <div className="shrink-0 border-b border-border-light px-4 py-2" data-testid="advisor-bar">
      <DismissibleInfo
        storageKey="advisor"
        className="mb-2"
        title={t('advisor.intro_title', { defaultValue: 'Ask the price book a plain question' })}
        more={more ? <IntroRichText text={more} /> : undefined}
      >
        {t('advisor.intro_body', {
          defaultValue:
            'Ask in plain language what something should cost and the advisor answers from your installed regional cost databases, showing the source rates, units and regions behind each reply. Use it to sanity-check a number before you commit it to an estimate.',
        })}
      </DismissibleInfo>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-content-primary">{t('nav.ai_advisor', { defaultValue: 'AI Cost Advisor' })}</p>
          <p className="truncate text-xs text-content-tertiary">
            {project
              ? t('ai.advisor_scoped', { defaultValue: 'Using {{project}} region & currency as default context', project })
              : t('ai.advisor_desc_short', { defaultValue: 'Ask about costs, materials, and pricing from CWICR database + AI' })}
          </p>
        </div>
        <label className="flex items-center gap-2">
          <Globe size={14} className="text-content-tertiary" aria-hidden />
          <select
            value={region}
            onChange={(e) => onRegion(e.target.value)}
            aria-label={t('ai.advisor_region_filter', { defaultValue: 'Filter cost sources by region' })}
            className="oe-select-sm"
          >
            <option value="">{t('ai.all_regions', { defaultValue: 'All regions' })}</option>
            {regions.map((code) => (
              <option key={code} value={code}>{regionLabel(code, i18n.language)}</option>
            ))}
          </select>
        </label>
        {provider && <span className="text-2xs font-medium text-semantic-success" data-testid="advisor-provider">{provider}</span>}
        <nav className="flex flex-wrap items-center gap-3" aria-label={t('ai.cross_strip_label', { defaultValue: 'Other AI tools' })}>
          {links.map(({ to, icon: Icon, label }) => (
            <Link key={to} to={to} className="inline-flex items-center gap-1 text-xs text-content-secondary hover:text-oe-blue">
              <Icon size={14} aria-hidden />
              {label}
            </Link>
          ))}
        </nav>
        <DataPathsButton />
      </div>
    </div>
  );
}
