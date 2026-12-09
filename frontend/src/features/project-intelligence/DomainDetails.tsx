// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * DomainDetails — tabbed panel showing detailed metrics per domain.
 *
 * Each tab shows key metrics, status indicators, and action buttons.
 */

import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  Table2,
  ShieldCheck,
  CalendarDays,
  TrendingUp,
  Ruler,
  ShieldAlert,
  FileText,
  FolderOpen,
  FileBarChart,
  Zap,
  CheckCircle2,
  AlertTriangle,
  X as XIcon,
} from 'lucide-react';
import { fmtList, getIntlLocale } from '@/shared/lib/formatters';

// Domain tab config
const DOMAIN_TABS = [
  { id: 'boq', label: 'BOQ', icon: Table2, color: '#f0883e' },
  { id: 'validation', label: 'Validation', icon: ShieldCheck, color: '#3fb950' },
  { id: 'schedule', label: 'Schedule', icon: CalendarDays, color: '#58a6ff' },
  { id: 'cost_model', label: 'Cost Model', icon: TrendingUp, color: '#bc8cff' },
  { id: 'takeoff', label: 'Takeoff', icon: Ruler, color: '#39d353' },
  { id: 'risk', label: 'Risk', icon: ShieldAlert, color: '#ff7b72' },
  { id: 'tendering', label: 'Tendering', icon: FileText, color: '#ffa657' },
  { id: 'documents', label: 'Documents', icon: FolderOpen, color: '#79c0ff' },
  { id: 'reports', label: 'Reports', icon: FileBarChart, color: '#56d364' },
];

interface ActionDef {
  id: string;
  label: string;
  description: string;
  icon: string;
  navigate_to: string | null;
  has_backend_action: boolean;
}

/** Domain state map from backend API — each domain sub-object contains
 *  heterogeneous fields (numbers, strings, booleans, arrays). */
type DomainStateValue = string | number | boolean | string[] | null | undefined;
type DomainStateMap = Record<string, Record<string, DomainStateValue>> & { project_name?: string };

/** Safely extract a number from a domain state field, defaulting to 0. */
function n(val: DomainStateValue): number {
  return typeof val === 'number' ? val : 0;
}
/** Safely extract a string from a domain state field. */
function s(val: DomainStateValue): string {
  return typeof val === 'string' ? val : '';
}
/** Safely extract a string array from a domain state field. */
function arr(val: DomainStateValue): string[] {
  return Array.isArray(val) ? val : [];
}

interface DomainDetailsProps {
  state: DomainStateMap;
  scores: Record<string, number>;
  selectedDomain: string | null;
  onSelectDomain: (domain: string | null) => void;
  onAction: (actionId: string) => void;
  actions: ActionDef[];
  /** RFC 25: restrict the tab bar to a subset (e.g. BOQ / Cost / Schedule / Risk). */
  allowedDomains?: string[];
}

export function DomainDetails({
  state,
  scores,
  selectedDomain,
  onSelectDomain,
  onAction,
  actions,
  allowedDomains,
}: DomainDetailsProps) {
  const { t } = useTranslation();
  const visibleTabs = allowedDomains
    ? DOMAIN_TABS.filter((tab) => allowedDomains.includes(tab.id))
    : DOMAIN_TABS;

  return (
    <div className="bg-surface-secondary rounded-xl border border-border-light overflow-hidden">
      {/* Tab bar */}
      <div className="flex overflow-x-auto border-b border-border-light px-2 pt-2 gap-0.5">
        {visibleTabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = selectedDomain === tab.id;
          const score = scores[tab.id] ?? 0;
          return (
            <button
              key={tab.id}
              onClick={() => onSelectDomain(isActive ? null : tab.id)}
              className={clsx(
                'flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-md transition-colors whitespace-nowrap',
                isActive
                  ? 'bg-surface-tertiary text-content-primary border-b-2'
                  : 'text-content-tertiary hover:text-content-secondary hover:bg-surface-tertiary/50'
              )}
              style={isActive ? { borderBottomColor: tab.color } : undefined}
            >
              <Icon size={14} style={isActive ? { color: tab.color } : undefined} />
              {tab.label}
              <span className="text-2xs text-content-quaternary">{Math.round(score)}%</span>
            </button>
          );
        })}
      </div>

      {/* Detail content */}
      <div className="px-4 py-3">
        {!selectedDomain ? (
          <p className="text-xs text-content-tertiary text-center py-3">
            {t('project_intelligence.select_domain', {
              defaultValue: 'Select a domain tab above to see detailed metrics.',
            })}
          </p>
        ) : (
          <DomainContent
            domain={selectedDomain}
            state={state}
            score={scores[selectedDomain] ?? 0}
            onAction={onAction}
            actions={actions}
          />
        )}
      </div>
    </div>
  );
}

function DomainContent({
  domain,
  state,
  score,
  onAction,
  actions,
}: {
  domain: string;
  state: DomainStateMap;
  score: number;
  onAction: (actionId: string) => void;
  actions: ActionDef[];
}) {
  const { t } = useTranslation();
  const rows: { label: string; value: string | number; status?: 'ok' | 'warn' | 'error' }[] = [];

  // Build metrics rows based on domain
  switch (domain) {
    case 'boq': {
      const b = state.boq || {};
      rows.push(
        { label: t('project_intelligence.row.total_items', { defaultValue: 'Total items' }), value: n(b.total_items) },
        { label: t('project_intelligence.row.sections', { defaultValue: 'Sections' }), value: n(b.sections_count) },
        {
          label: t('project_intelligence.row.with_prices', { defaultValue: 'With prices' }),
          value: n(b.total_items) - n(b.items_with_zero_price),
          status: n(b.items_with_zero_price) === 0 ? 'ok' : 'warn',
        },
        {
          label: t('project_intelligence.row.zero_price', { defaultValue: 'Zero price' }),
          value: n(b.items_with_zero_price),
          status: n(b.items_with_zero_price) === 0 ? 'ok' : 'warn',
        },
        {
          label: t('project_intelligence.row.zero_quantity', { defaultValue: 'Zero quantity' }),
          value: n(b.items_with_zero_quantity),
          status: n(b.items_with_zero_quantity) === 0 ? 'ok' : 'warn',
        },
        { label: t('project_intelligence.row.last_modified', { defaultValue: 'Last modified' }), value: s(b.last_modified) ? _formatDate(s(b.last_modified)) : t('project_intelligence.row.never', { defaultValue: 'Never' }) },
        {
          label: t('project_intelligence.row.export_ready', { defaultValue: 'Export ready' }),
          value: b.export_ready ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: b.export_ready ? 'ok' : 'warn',
        }
      );
      break;
    }
    case 'schedule': {
      const sc = state.schedule || {};
      rows.push(
        { label: t('project_intelligence.row.activities', { defaultValue: 'Activities' }), value: n(sc.activities_count) },
        { label: t('project_intelligence.row.start_date', { defaultValue: 'Start date' }), value: s(sc.start_date) || t('common.not_set', { defaultValue: 'Not set' }) },
        { label: t('project_intelligence.row.end_date', { defaultValue: 'End date' }), value: s(sc.end_date) || t('common.not_set', { defaultValue: 'Not set' }) },
        { label: t('project_intelligence.row.duration', { defaultValue: 'Duration' }), value: sc.duration_days != null ? `${sc.duration_days} ${t('common.days', { defaultValue: 'days' })}` : t('common.unknown', { defaultValue: 'Unknown' }) },
        {
          label: t('project_intelligence.row.baseline_set', { defaultValue: 'Baseline set' }),
          value: sc.baseline_set ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: sc.baseline_set ? 'ok' : 'warn',
        },
        {
          label: t('project_intelligence.row.critical_path', { defaultValue: 'Critical path' }),
          value: sc.has_critical_path ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: sc.has_critical_path ? 'ok' : undefined,
        }
      );
      break;
    }
    case 'validation': {
      const v = state.validation || {};
      rows.push(
        { label: t('project_intelligence.row.last_run', { defaultValue: 'Last run' }), value: s(v.last_run) ? _formatDate(s(v.last_run)) : t('project_intelligence.row.never', { defaultValue: 'Never' }) },
        {
          label: t('project_intelligence.row.errors', { defaultValue: 'Errors' }),
          value: n(v.total_errors),
          status: n(v.total_errors) === 0 ? 'ok' : 'error',
        },
        {
          label: t('project_intelligence.row.warnings', { defaultValue: 'Warnings' }),
          value: n(v.warnings),
          status: n(v.warnings) === 0 ? 'ok' : 'warn',
        },
        { label: t('project_intelligence.row.passed_rules', { defaultValue: 'Passed rules' }), value: n(v.passed_rules), status: 'ok' },
        { label: t('project_intelligence.row.total_rules', { defaultValue: 'Total rules' }), value: n(v.total_rules) }
      );
      break;
    }
    case 'risk': {
      const r = state.risk || {};
      rows.push(
        { label: t('project_intelligence.row.total_risks', { defaultValue: 'Total risks' }), value: n(r.total_risks) },
        {
          label: t('project_intelligence.row.high_unmitigated', { defaultValue: 'High unmitigated' }),
          value: n(r.high_severity_unmitigated),
          status: n(r.high_severity_unmitigated) === 0 ? 'ok' : 'error',
        },
        {
          label: t('project_intelligence.row.contingency_set', { defaultValue: 'Contingency set' }),
          value: r.contingency_set ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: r.contingency_set ? 'ok' : 'warn',
        }
      );
      break;
    }
    case 'takeoff': {
      const tk = state.takeoff || {};
      rows.push(
        { label: t('project_intelligence.row.files_uploaded', { defaultValue: 'Files uploaded' }), value: n(tk.files_uploaded) },
        { label: t('project_intelligence.row.files_processed', { defaultValue: 'Files processed' }), value: n(tk.files_processed) },
        { label: t('project_intelligence.row.formats', { defaultValue: 'Formats' }), value: fmtList(arr(tk.formats)) || t('project_intelligence.row.none', { defaultValue: 'None' }) },
        { label: t('project_intelligence.row.quantities_extracted', { defaultValue: 'Quantities extracted' }), value: n(tk.quantities_extracted) }
      );
      break;
    }
    case 'cost_model': {
      const cm = state.cost_model || {};
      rows.push(
        {
          label: t('project_intelligence.row.budget_set', { defaultValue: 'Budget set' }),
          value: cm.budget_set ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: cm.budget_set ? 'ok' : 'warn',
        },
        {
          label: t('project_intelligence.row.baseline_exists', { defaultValue: 'Baseline exists' }),
          value: cm.baseline_exists ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: cm.baseline_exists ? 'ok' : 'warn',
        },
        {
          label: t('project_intelligence.row.actuals_linked', { defaultValue: 'Actuals linked' }),
          value: cm.actuals_linked ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: cm.actuals_linked ? 'ok' : undefined,
        },
        {
          label: t('project_intelligence.row.earned_value', { defaultValue: 'Earned value' }),
          value: cm.earned_value_active ? t('project_intelligence.row.active', { defaultValue: 'Active' }) : t('project_intelligence.row.inactive', { defaultValue: 'Inactive' }),
          status: cm.earned_value_active ? 'ok' : undefined,
        }
      );
      break;
    }
    case 'tendering': {
      const td = state.tendering || {};
      rows.push(
        { label: t('project_intelligence.row.bid_packages', { defaultValue: 'Bid packages' }), value: n(td.bid_packages) },
        { label: t('project_intelligence.row.bids_received', { defaultValue: 'Bids received' }), value: n(td.bids_received) },
        {
          label: t('project_intelligence.row.bids_compared', { defaultValue: 'Bids compared' }),
          value: td.bids_compared ? t('common.yes', { defaultValue: 'Yes' }) : t('common.no', { defaultValue: 'No' }),
          status: td.bids_compared ? 'ok' : undefined,
        }
      );
      break;
    }
    case 'documents': {
      const doc = state.documents || {};
      rows.push(
        { label: t('project_intelligence.row.total_files', { defaultValue: 'Total files' }), value: n(doc.total_files) },
        {
          label: t('project_intelligence.row.categories', { defaultValue: 'Categories' }),
          value: fmtList(arr(doc.categories_covered)) || t('project_intelligence.row.none', { defaultValue: 'None' }),
        }
      );
      break;
    }
    case 'reports': {
      const rep = state.reports || {};
      rows.push(
        { label: t('project_intelligence.row.reports_generated', { defaultValue: 'Reports generated' }), value: n(rep.reports_generated) },
        { label: t('project_intelligence.row.last_report', { defaultValue: 'Last report' }), value: s(rep.last_report) ? _formatDate(s(rep.last_report)) : t('project_intelligence.row.never', { defaultValue: 'Never' }) }
      );
      break;
    }
  }

  const domainConfig = DOMAIN_TABS.find((d) => d.id === domain);

  const domainActions = actions.filter((a) => _isActionForDomain(a, domain));

  return (
    <div>
      {/* Score bar — compact */}
      <div className="flex items-center gap-2 mb-3">
        <span className="text-xs font-semibold text-content-primary">
          {domainConfig?.label || domain}
        </span>
        <div className="flex-1 h-1.5 bg-border-light/40 rounded-full overflow-hidden">
          <div
            className="h-full rounded-full transition-all duration-500 ease-out"
            style={{
              width: `${score}%`,
              backgroundColor: domainConfig?.color || '#8b949e',
            }}
          />
        </div>
        <span className="text-xs font-semibold tabular-nums" style={{ color: domainConfig?.color }}>
          {Math.round(score)}%
        </span>
      </div>

      {/* Metrics — compact card grid */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2 mb-3">
        {rows.map((row) => (
          <div
            key={row.label}
            className="flex items-center justify-between gap-2 rounded-lg bg-surface-tertiary/50 px-2.5 py-1.5"
          >
            <span className="text-2xs text-content-tertiary truncate">{row.label}</span>
            <span className="text-xs font-medium text-content-secondary tabular-nums flex items-center gap-1 shrink-0">
              {String(row.value)}
              {row.status === 'ok' && <CheckCircle2 size={10} className="text-semantic-success" />}
              {row.status === 'warn' && <AlertTriangle size={10} className="text-semantic-warning" />}
              {row.status === 'error' && <XIcon size={10} className="text-semantic-error" />}
            </span>
          </div>
        ))}
      </div>

      {/* Domain actions */}
      {domainActions.length > 0 && (
        <div className="flex flex-wrap gap-2 pt-2 border-t border-border-light">
          {domainActions.map((action) => (
            <button
              key={action.id}
              onClick={() => onAction(action.id)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs text-content-secondary bg-surface-tertiary border border-border-light rounded-lg hover:bg-surface-quaternary transition-colors"
            >
              <Zap size={12} />
              {action.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function _isActionForDomain(action: ActionDef, domain: string): boolean {
  // Map actions to domains based on their ID patterns
  const mapping: Record<string, string[]> = {
    boq: ['action_create_boq_ai', 'action_open_boq', 'action_match_cwicr_prices'],
    validation: ['action_run_validation', 'action_open_validation'],
    schedule: ['action_generate_schedule', 'action_link_schedule_boq'],
    risk: ['action_open_risks'],
  };
  return (mapping[domain] || []).includes(action.id);
}

function _formatDate(dateStr: string): string {
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    const now = new Date();
    const diff = now.getTime() - d.getTime();
    const hours = Math.floor(diff / (1000 * 60 * 60));
    if (hours < 1) return 'just now';
    if (hours < 24) return `${hours}h ago`;
    const days = Math.floor(hours / 24);
    if (days < 7) return `${days}d ago`;
    return d.toLocaleDateString(getIntlLocale());
  } catch {
    return dateStr;
  }
}
