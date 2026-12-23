// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertCircle, Box, CheckCircle2, Link2, Loader2 } from 'lucide-react';
import { fetchBIMCompleteness } from './api';
import { buildLinkFromModelUrl } from './quantityRuleLinks';

function Coverage({ label, pct, gaps }: { label: string; pct: number; gaps: number }) {
  return (
    <div className="min-w-0 flex-1 rounded-xl border border-border-light bg-surface-primary p-4">
      <div className="text-2xs font-medium text-content-secondary">{label}</div>
      <div
        className={`mt-1 text-2xl font-semibold tabular-nums ${gaps ? 'text-semantic-warning' : 'text-semantic-success'}`}
      >
        {pct}%
      </div>
    </div>
  );
}

/**
 * Both directions of the model/bill link: elements linked to no BOQ position
 * and measurable positions linked to no element. Each row opens the element in
 * the viewer or the position in the BOQ.
 */
export function BIMCompletenessPanel({ projectId, modelId }: { projectId: string; modelId?: string }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const query = useQuery({
    queryKey: ['bim-completeness', projectId, modelId ?? ''],
    queryFn: () => fetchBIMCompleteness(projectId, { modelId: modelId || undefined }),
  });

  if (query.isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-content-secondary">
        <Loader2 size={16} className="animate-spin" />
      </div>
    );
  }
  if (query.error || !query.data) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-semantic-error">
        <AlertCircle size={20} />
        {t('bim_rules.completeness_error', { defaultValue: 'Failed to load the completeness report.' })}
      </div>
    );
  }
  const { elements, positions } = query.data;
  const firstModel = elements.models[0]?.model_id;

  return (
    <div className="space-y-4" data-testid="bim-completeness">
      <div className="flex flex-wrap gap-3">
        <Coverage
          label={t('bim_rules.completeness_elements_cov', { defaultValue: 'Elements linked to a position' })}
          pct={elements.coverage_pct}
          gaps={elements.unlinked}
        />
        <Coverage
          label={t('bim_rules.completeness_positions_cov', { defaultValue: 'Positions linked to elements' })}
          pct={positions.coverage_pct}
          gaps={positions.unlinked}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="min-w-0 rounded-xl border border-border-light bg-surface-primary p-4">
          <h3 className="oe-card-title flex items-center gap-2">
            <Box size={14} />
            {t('bim_rules.completeness_elements_title', {
              defaultValue: 'Elements without a BOQ position ({{count}})',
              count: elements.unlinked,
            })}
          </h3>
          {elements.unlinked === 0 ? (
            <p className="mt-2 flex items-center gap-1.5 text-xs text-semantic-success">
              <CheckCircle2 size={14} />
              {t('bim_rules.completeness_elements_ok', { defaultValue: 'Every element is linked to a position.' })}
            </p>
          ) : (
            elements.models
              .filter((m) => m.unlinked_total > 0)
              .map((m) => (
                <div key={m.model_id} className="mt-3">
                  <div className="text-xs font-medium text-content-primary">
                    {m.name} · {m.unlinked_total}/{m.element_total}
                  </div>
                  <ul className="mt-1 max-h-96 divide-y divide-border-light overflow-y-auto text-2xs">
                    {m.unlinked_elements.map((el) => (
                      <li key={el.id} className="flex items-center gap-2 py-1">
                        <span className="min-w-0 flex-1 truncate">
                          <span className="text-content-tertiary">{el.element_type}</span>{' '}
                          {el.name || el.stable_id}
                        </span>
                        <button
                          type="button"
                          className="shrink-0 text-oe-blue hover:underline"
                          onClick={() =>
                            navigate(
                              `/projects/${encodeURIComponent(projectId)}/bim/${encodeURIComponent(m.model_id)}?element=${encodeURIComponent(el.id)}`,
                            )
                          }
                        >
                          {t('bim_rules.completeness_open_element', { defaultValue: 'Show in viewer' })}
                        </button>
                      </li>
                    ))}
                  </ul>
                  {m.unlinked_total > m.unlinked_elements.length && (
                    <p className="mt-1 text-2xs text-content-tertiary">
                      {t('bim_rules.completeness_more', {
                        defaultValue: '{{count}} more not listed',
                        count: m.unlinked_total - m.unlinked_elements.length,
                      })}
                    </p>
                  )}
                </div>
              ))
          )}
        </section>

        <section className="min-w-0 rounded-xl border border-border-light bg-surface-primary p-4">
          <h3 className="oe-card-title flex items-center gap-2">
            <Link2 size={14} />
            {t('bim_rules.completeness_positions_title', {
              defaultValue: 'Positions without BIM elements ({{count}})',
              count: positions.unlinked,
            })}
          </h3>
          {positions.unlinked === 0 ? (
            <p className="mt-2 flex items-center gap-1.5 text-xs text-semantic-success">
              <CheckCircle2 size={14} />
              {t('bim_rules.completeness_positions_ok', { defaultValue: 'Every position is linked to elements.' })}
            </p>
          ) : (
            <>
              <ul className="mt-2 max-h-96 divide-y divide-border-light overflow-y-auto text-2xs">
                {positions.items.map((p) => (
                  <li key={p.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 py-1">
                    <span className="min-w-0 flex-1 truncate">
                      <span className="tabular-nums text-content-tertiary">{p.ordinal}</span> {p.description}
                      {p.unit ? <span className="text-content-tertiary"> · {p.unit}</span> : null}
                    </span>
                    <button
                      type="button"
                      className="shrink-0 text-oe-blue hover:underline"
                      onClick={() => navigate(`/boq/${encodeURIComponent(p.boq_id)}?highlight=${encodeURIComponent(p.id)}`)}
                    >
                      {t('bim_rules.completeness_open_position', { defaultValue: 'Open position' })}
                    </button>
                    {firstModel && (
                      <button
                        type="button"
                        className="shrink-0 text-oe-blue hover:underline"
                        onClick={() =>
                          navigate(
                            buildLinkFromModelUrl({
                              projectId,
                              modelId: modelId || firstModel,
                              boqId: p.boq_id,
                              positionId: p.id,
                              label: `${p.ordinal ?? ''} ${p.description}`.trim(),
                            }),
                          )
                        }
                      >
                        {t('bim_rules.completeness_link_elements', { defaultValue: 'Link elements' })}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
              {positions.unlinked > positions.items.length && (
                <p className="mt-1 text-2xs text-content-tertiary">
                  {t('bim_rules.completeness_more', {
                    defaultValue: '{{count}} more not listed',
                    count: positions.unlinked - positions.items.length,
                  })}
                </p>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}

export default BIMCompletenessPanel;
