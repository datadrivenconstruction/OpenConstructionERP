// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Where this line comes from" for a line priced from a model: the elements
 * behind its quantity (highlight them in the viewer), the cost row behind its
 * rate (open it in the cost database), and the rule and engine that computed
 * both. Read-only: it explains a figure, it never changes one.
 */

import { fmtList } from '@/shared/lib/formatters';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { Cuboid, Database, ShieldCheck, TriangleAlert } from 'lucide-react';

import { Button, SideDrawer } from '@/shared/ui';
import { describeSelect, isProvenanceComplete, type LineProvenance } from './lineProvenance';

const LISTED = 12;

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(6rem,8.5rem)_1fr] gap-3 py-1 text-sm">
      <dt className="text-content-secondary">{label}</dt>
      <dd className="min-w-0 break-words text-content-primary">{children}</dd>
    </div>
  );
}

export function LineProvenanceDrawer({
  ordinal,
  description,
  provenance: lp,
  onClose,
}: {
  ordinal: string;
  description: string;
  provenance: LineProvenance;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // A line is traced only with both sources: elements for the quantity and a cost row for the rate.
  const complete = isProvenanceComplete(lp, true);
  const shown = lp.elementIds.slice(0, LISTED);
  const more = lp.elementCount - shown.length;

  const highlight = () => {
    if (!lp.modelId) return;
    // Element ids go in router state: a line can hold thousands of them.
    navigate(`/bim/${encodeURIComponent(lp.modelId)}`, { state: { isolate: lp.elementIds } });
  };

  return (
    <SideDrawer
      open
      onClose={onClose}
      widthClass="max-w-lg"
      title={t('boq.provenance.title', { defaultValue: 'Where this line comes from' })}
      subtitle={`${ordinal} ${description}`.trim()}
    >
      <div className="space-y-6 px-5 py-4" data-testid="line-provenance-drawer">
        <p
          className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm ${
            complete ? 'bg-semantic-success-bg text-semantic-success' : 'bg-semantic-warning-bg text-semantic-warning'
          }`}
          role="status"
          data-testid="line-provenance-status"
        >
          {complete ? <ShieldCheck size={16} aria-hidden /> : <TriangleAlert size={16} aria-hidden />}
          {complete
            ? t('boq.provenance.complete', { defaultValue: 'Quantity and rate are traced to their sources.' })
            : t('boq.provenance.incomplete', { defaultValue: 'A source is missing: check this line by hand.' })}
        </p>

        <section aria-labelledby="lp-qty">
          <h3 id="lp-qty" className="oe-overline mb-1">
            {t('boq.provenance.quantity', { defaultValue: 'Quantity' })}
          </h3>
          <dl>
            {lp.quantityFormula && (
              <Row label={t('boq.provenance.formula', { defaultValue: 'Computed as' })}>
                <code className="font-mono text-xs">{lp.quantityFormula}</code>
              </Row>
            )}
            <Row label={t('boq.provenance.elements', { defaultValue: 'Elements' })}>
              {t('boq.provenance.elements_n', {
                defaultValue: '{{count}} elements, {{used}} with a value',
                count: lp.elementCount,
                used: lp.contributing,
              })}
              {lp.missingCount > 0 && (
                <span className="ms-1 text-semantic-warning">
                  {t('boq.provenance.missing_n', { defaultValue: '({{count}} without)', count: lp.missingCount })}
                </span>
              )}
            </Row>
          </dl>
          {shown.length > 0 && (
            <ul className="mt-2 flex flex-wrap gap-1" data-testid="line-provenance-ids">
              {shown.map((id) => (
                <li key={id} className="rounded bg-surface-secondary px-1.5 py-0.5 font-mono text-2xs text-content-secondary">
                  {id}
                </li>
              ))}
              {more > 0 && (
                <li className="px-1.5 py-0.5 text-2xs text-content-tertiary">
                  {t('boq.provenance.more_n', { defaultValue: '+{{count}} more', count: more })}
                </li>
              )}
            </ul>
          )}
          {lp.modelId && lp.elementIds.length > 0 && (
            <Button size="sm" variant="secondary" className="mt-3" onClick={highlight} data-testid="line-provenance-highlight" icon={<Cuboid size={14} aria-hidden />}>
              {t('boq.provenance.highlight', { defaultValue: 'Highlight in model' })}
            </Button>
          )}
        </section>

        <section aria-labelledby="lp-rate">
          <h3 id="lp-rate" className="oe-overline mb-1">
            {t('boq.provenance.rate', { defaultValue: 'Rate' })}
          </h3>
          {lp.costRow ? (
            <>
              <dl>
                <Row label={t('boq.provenance.cost_row', { defaultValue: 'Cost row' })}>
                  <span className="font-mono text-xs">{lp.costRow.code}</span>
                </Row>
                <Row label={t('boq.provenance.database', { defaultValue: 'Database' })}>
                  {lp.costRow.database}
                  {lp.costRow.version ? ` · ${lp.costRow.version}` : ''}
                </Row>
                <Row label={t('boq.provenance.catalogue_rate', { defaultValue: 'Catalogue rate' })}>
                  <span className="tabular-nums">
                    {lp.costRow.rate} {lp.costRow.currency} / {lp.costRow.unit}
                  </span>
                </Row>
                {lp.costRow.conversion && (
                  <Row label={t('boq.provenance.conversion', { defaultValue: 'Converted' })}>
                    <span className="tabular-nums">{lp.costRow.conversion}</span>
                  </Row>
                )}
                {lp.costRow.priceDate && (
                  <Row label={t('boq.provenance.price_date', { defaultValue: 'Price date' })}>{lp.costRow.priceDate}</Row>
                )}
              </dl>
              {lp.costRow.costItemId && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="mt-2"
                  icon={<Database size={14} aria-hidden />}
                  iconPosition="left"
                  onClick={() => navigate(`/costs?highlight=${encodeURIComponent(lp.costRow!.costItemId)}`)}
                >
                  {t('boq.view_in_cost_db', { defaultValue: 'View in Cost Database' })}
                </Button>
              )}
            </>
          ) : (
            <p className="text-sm text-content-secondary">
              {t('boq.provenance.no_rate', { defaultValue: 'No cost row priced this line; the rate was left for you.' })}
            </p>
          )}
        </section>

        <section aria-labelledby="lp-rule">
          <h3 id="lp-rule" className="oe-overline mb-1">
            {t('boq.provenance.rule', { defaultValue: 'Rule' })}
          </h3>
          <dl>
            <Row label={t('boq.provenance.rule_code', { defaultValue: 'Mapping' })}>
              <span className="font-mono text-xs">{lp.rule.code}</span>
              <span className="ms-2 font-mono text-2xs text-content-tertiary">v{lp.rule.version}</span>
            </Row>
            <Row label={t('boq.provenance.selects', { defaultValue: 'Selects' })}>
              <span className="text-xs">{describeSelect(lp.rule.select)}</span>
            </Row>
            {lp.rule.quantityKey && (
              <Row label={t('boq.provenance.reads', { defaultValue: 'Reads' })}>
                <code className="font-mono text-xs">{lp.rule.quantityKey}</code>
              </Row>
            )}
            {lp.flags.length > 0 && (
              <Row label={t('boq.provenance.flags', { defaultValue: 'Flags' })}>
                <span className="text-xs text-semantic-warning">{fmtList(lp.flags)}</span>
              </Row>
            )}
          </dl>
        </section>

        <p className="border-t border-border-light pt-3 font-mono text-2xs text-content-tertiary">
          {lp.engine} · {lp.inputHash}
        </p>
      </div>
    </SideDrawer>
  );
}
