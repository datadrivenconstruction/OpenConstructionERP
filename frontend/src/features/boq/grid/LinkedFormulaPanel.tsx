// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { boqApi, type QuantityAggregation } from '../api';
import { fmtList, getIntlLocale } from '@/shared/lib/formatters';
import {
  buildFormulaLinkPayload,
  collectFormulaVars,
  previewFormula,
  type FormulaElementInput,
} from './formula/linkedFormula';
import {
  buildInheritLinkPayload,
  parseImposedValue,
  previewWithOverrides,
  variableCoverage,
} from './formula/ouvrage';

/**
 * Refresh everything a model-driven quantity write moves: the bill, the
 * editor's Total card (cost breakdown and markups), the resource summary and
 * the quantity-link health behind the grid warnings.
 */
export async function invalidateAfterQuantityWrite(qc: QueryClient, boqId: string): Promise<void> {
  await Promise.all([
    qc.invalidateQueries({ queryKey: ['boq'] }),
    qc.invalidateQueries({ queryKey: ['boq-cost-breakdown', boqId] }),
    qc.invalidateQueries({ queryKey: ['boq-markups', boqId] }),
    qc.invalidateQueries({ queryKey: ['boq-resource-summary', boqId] }),
    qc.invalidateQueries({ queryKey: ['boq-activity', boqId] }),
    qc.invalidateQueries({ queryKey: ['boq-quantity-links', boqId] }),
  ]);
}

/** Issue #592: the panel takes the quantity from the elements of the section above. */
export interface InheritMode {
  sectionLabel: string;
  /** The line has model elements or links of its own; confirming removes them. */
  replaceOwn?: boolean;
  /** Editing an existing inherit link: its formula and imposed values are replaced. */
  linkId?: string;
  initialFormula?: string;
  initialAggregation?: QuantityAggregation;
  initialOverrides?: Record<string, string>;
}

const AGGREGATIONS: QuantityAggregation[] = ['sum', 'max', 'min', 'count'];

interface Props {
  elements: FormulaElementInput[];
  modelId: string;
  /** Stable ids of the linked elements, as the backend expects them. */
  elementStableIds: string[];
  boqId?: string;
  positionId: string;
  currentQuantity: number;
  /** Writes the quantity once and records the formula on the position metadata. */
  onSetQuantity: (value: number, formula: string, aggregation: QuantityAggregation) => void;
  onLinked?: () => void;
  inherit?: InheritMode;
}

const fmt = (n: number) =>
  Number.isInteger(n) ? String(n) : n.toLocaleString(getIntlLocale(), { maximumFractionDigits: 4 });

export function LinkedFormulaPanel({
  elements,
  modelId,
  elementStableIds,
  boqId,
  positionId,
  currentQuantity,
  onSetQuantity,
  onLinked,
  inherit,
}: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [formula, setFormula] = useState(inherit?.initialFormula ?? '');
  const [agg, setAgg] = useState<QuantityAggregation>(inherit?.initialAggregation ?? 'sum');
  const [pending, setPending] = useState<'set' | 'link' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Imposed values as typed, so "2," can be on its way to "2,5".
  const [imposedText, setImposedText] = useState<Record<string, string>>(() => ({ ...(inherit?.initialOverrides ?? {}) }));
  const overrides = useMemo(() => {
    const out: Record<string, string> = {};
    for (const [name, text] of Object.entries(imposedText)) {
      const v = parseImposedValue(text);
      if (v !== null) out[name] = v;
    }
    return out;
  }, [imposedText]);

  const chips = useMemo(() => collectFormulaVars(elements), [elements]);
  const preview = useMemo(
    () => (inherit ? previewWithOverrides(formula, agg, elements, overrides) : previewFormula(formula, agg, elements)),
    [formula, agg, elements, overrides, inherit],
  );
  const coverage = useMemo(
    () => (inherit ? variableCoverage(formula, elements, overrides) : []),
    [inherit, formula, elements, overrides],
  );
  const canWrite = preview.total !== null && !preview.error && formula.trim() !== '';

  const insertChip = (name: string) => {
    const el = inputRef.current;
    const start = el?.selectionStart ?? formula.length;
    const end = el?.selectionEnd ?? formula.length;
    setFormula(formula.slice(0, start) + name + formula.slice(end));
    setPending(null);
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(start + name.length, start + name.length);
    });
  };

  const confirm = async () => {
    if (!canWrite || preview.total === null) return;
    setError(null);
    if (pending === 'set') {
      onSetQuantity(preview.total, formula.trim(), agg);
      setPending(null);
      return;
    }
    if (!boqId) return;
    setBusy(true);
    try {
      let linkId: string;
      if (inherit?.linkId) {
        await boqApi.updateQuantityLink(positionId, inherit.linkId, {
          variable_overrides: overrides,
          formula: formula.trim(),
          aggregation: agg,
        });
        linkId = inherit.linkId;
      } else {
        const link = await boqApi.createQuantityLink(
          positionId,
          inherit
            ? buildInheritLinkPayload(formula, agg, overrides, !!inherit.replaceOwn)
            : buildFormulaLinkPayload(modelId, elementStableIds, formula, agg),
        );
        linkId = link.id;
      }
      await boqApi.applyQuantityLinks(boqId, [linkId]);
      await invalidateAfterQuantityWrite(qc, boqId);
      setPending(null);
      onLinked?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2 p-3 text-2xs" data-testid="linked-formula-panel">
      {inherit && (
        <div className="text-content-secondary" data-testid="formula-inherit-source">
          {t('boq.ouvrage_source', {
            defaultValue: 'Quantity from the {{n}} element(s) of {{section}}',
            n: elements.length,
            section: inherit.sectionLabel,
          })}
        </div>
      )}
      {inherit?.replaceOwn && (
        <div
          className="flex items-start gap-1 rounded border border-semantic-warning/30 bg-semantic-warning-bg p-1.5 text-semantic-warning"
          data-testid="formula-replace-own"
        >
          <AlertTriangle size={12} className="mt-px shrink-0" />
          {t('boq.ouvrage_replace_own_warning', {
            defaultValue: "This line's own model elements and quantity links are removed when you confirm.",
          })}
        </div>
      )}
      <label className="text-content-secondary">
        {t('boq.formula_per_element', { defaultValue: 'Formula per element' })}
        <input
          ref={inputRef}
          value={formula}
          onChange={(e) => {
            setFormula(e.target.value);
            setPending(null);
          }}
          placeholder="volume + type_bp_volume"
          spellCheck={false}
          className="oe-input-sm mt-0.5 w-full font-mono"
          data-testid="formula-input"
        />
      </label>
      <div className="flex flex-wrap gap-1 max-h-24 overflow-y-auto rounded border border-border-light p-1" data-testid="formula-chips">
        {chips.length === 0 && (
          <span className="text-content-tertiary">
            {t('boq.formula_no_vars', { defaultValue: 'No numeric properties on the linked elements' })}
          </span>
        )}
        {chips.map((c) => (
          <button
            key={c.name}
            type="button"
            onClick={() => insertChip(c.name)}
            title={`${c.label} (${c.count}/${elements.length})`}
            className="rounded border border-border-light px-1.5 py-0.5 font-mono text-2xs hover:bg-semantic-success hover:text-white"
          >
            {c.name}
          </button>
        ))}
      </div>
      {coverage.length > 0 && (
        <ul className="flex flex-col gap-1" data-testid="formula-coverage">
          {coverage.map((c) => (
            <li key={c.name} className="flex items-center gap-2">
              <span className="w-28 shrink-0 truncate font-mono" title={c.name}>{c.name}</span>
              <span
                className={`min-w-0 flex-1 ${
                  c.imposed !== null
                    ? 'text-content-tertiary line-through'
                    : c.fromModel < c.total
                      ? 'text-semantic-warning'
                      : 'text-content-tertiary'
                }`}
              >
                {t('boq.ouvrage_var_from_model', {
                  defaultValue: 'from the model {{n}}/{{total}}',
                  n: c.fromModel,
                  total: c.total,
                })}
              </span>
              <input
                value={imposedText[c.name] ?? ''}
                onChange={(e) => {
                  setImposedText({ ...imposedText, [c.name]: e.target.value });
                  setPending(null);
                }}
                inputMode="decimal"
                placeholder={t('boq.ouvrage_impose_placeholder', { defaultValue: 'or impose' })}
                aria-label={t('boq.ouvrage_impose_value', {
                  defaultValue: 'Impose a value for {{name}} on every element',
                  name: c.name,
                })}
                className={`oe-input-sm w-28 shrink-0 font-mono ${
                  (imposedText[c.name] ?? '').trim() !== '' && c.imposed === null ? 'border-semantic-error' : ''
                }`}
                data-testid={`formula-impose-${c.name}`}
              />
            </li>
          ))}
        </ul>
      )}
      <label className="flex items-center gap-2 whitespace-nowrap text-content-secondary">
        {t('boq.formula_aggregation', { defaultValue: 'Combine elements' })}
        <select
          value={agg}
          onChange={(e) => {
            setAgg(e.target.value as QuantityAggregation);
            setPending(null);
          }}
          className="oe-select-sm min-w-0 flex-1"
          data-testid="formula-agg"
        >
          {AGGREGATIONS.map((a) => (
            <option key={a} value={a}>
              {t(`boq.formula_agg_${a}`, { defaultValue: a })}
            </option>
          ))}
        </select>
      </label>

      <div className="rounded border border-border-light/60 p-2" data-testid="formula-preview">
        {preview.error ? (
          <div className="text-semantic-error">{preview.error}</div>
        ) : formula.trim() === '' ? (
          <div className="text-content-tertiary">
            {t('boq.formula_enter_hint', { defaultValue: 'Enter a formula to see the result' })}
          </div>
        ) : (
          <>
            <div className="font-semibold">
              {t('boq.formula_total', { defaultValue: 'Total' })}:{' '}
              <span data-testid="formula-total">{preview.total === null ? '-' : fmt(preview.total)}</span>
            </div>
            <ul className="max-h-24 overflow-y-auto font-mono text-2xs">
              {preview.rows.map((r) => (
                <li key={r.id} className="flex justify-between gap-2">
                  <span className="truncate">{r.label}</span>
                  <span>{fmt(r.value)}</span>
                </li>
              ))}
            </ul>
            {preview.skipped.length > 0 && (
              <div className="mt-1 text-semantic-warning" data-testid="formula-skipped">
                {t('boq.formula_skipped', {
                  defaultValue: '{{n}} element(s) skipped, not counted as 0:',
                  n: preview.skipped.length,
                })}
                <ul className="font-mono text-2xs">
                  {preview.skipped.map((s) => (
                    <li key={s.id} className="truncate">
                      {s.label}
                      {s.missing.length > 0 ? ` - ${fmtList(s.missing)}` : s.error ? ` - ${s.error}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </div>

      {pending && canWrite && preview.total !== null && (
        <div className="rounded border border-semantic-warning/30 bg-semantic-warning-bg p-2" data-testid="formula-confirm">
          {pending === 'set'
            ? t('boq.formula_confirm_set', {
                defaultValue: 'Quantity changes from {{from}} to {{to}}; the formula is saved on the position.',
                from: fmt(currentQuantity),
                to: fmt(preview.total),
              })
            : inherit
              ? t('boq.ouvrage_confirm_link', {
                  defaultValue:
                    'The line takes its quantity from {{section}}: it becomes {{to}} now, and model changes come to the review before they reach the bill.',
                  section: inherit.sectionLabel,
                  to: fmt(preview.total),
                })
              : t('boq.formula_confirm_link', {
                  defaultValue:
                    'A live link to the model is created and applied: quantity becomes {{to}} and updates when the model changes.',
                  to: fmt(preview.total),
                })}
          <div className="mt-1 flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={confirm}
              className="inline-flex items-center gap-1 rounded bg-semantic-success px-2 py-1 text-white"
              data-testid="formula-confirm-btn"
            >
              {busy && <Loader2 size={10} className="animate-spin" />}
              {t('boq.formula_confirm', { defaultValue: 'Confirm' })}
            </button>
            <button type="button" onClick={() => setPending(null)} className="px-2 py-1">
              {t('boq.formula_cancel', { defaultValue: 'Cancel' })}
            </button>
          </div>
        </div>
      )}
      {error && <div className="text-semantic-error">{error}</div>}

      <div className="flex gap-2">
        {!inherit && (
          <button
            type="button"
            disabled={!canWrite}
            onClick={() => setPending('set')}
            className="flex-1 rounded bg-semantic-success px-2 py-1 text-white disabled:opacity-40"
            data-testid="formula-set"
          >
            {t('boq.bim_qty_use_as_quantity', { defaultValue: 'Set as quantity' })}
          </button>
        )}
        <button
          type="button"
          disabled={!canWrite || !boqId}
          onClick={() => setPending('link')}
          className="flex-1 rounded border border-semantic-success/60 px-2 py-1 text-semantic-success disabled:opacity-40"
          data-testid="formula-link"
        >
          {inherit
            ? t('boq.ouvrage_link_to_section', { defaultValue: 'Take from section' })
            : t('boq.formula_link_to_model', { defaultValue: 'Link to model' })}
        </button>
      </div>
    </div>
  );
}
