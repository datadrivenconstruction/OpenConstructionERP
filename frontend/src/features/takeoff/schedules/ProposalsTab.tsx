// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Proposals from the schedules: pick, correct a quantity, check the evidence on the sheet, add to a bill. */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, Check, FileText } from 'lucide-react';
import { BOQPicker, Badge, Button } from '@/shared/ui';
import {
  buildApplyBody,
  canApply,
  confidenceTone,
  effectiveQuantity,
  groupProposals,
  humanize,
  isActionable,
  parseQuantity,
  tagCites,
  tagFor,
} from './lib';
import type { ApplyBody } from './api';
import type { Cite, MarkCount, Proposal, ScheduleAnalysis } from './types';

interface Props {
  analysis: ScheduleAnalysis;
  projectId: string | null;
  canApply: boolean;
  applying: boolean;
  onCite: (cites: Cite[]) => void;
  onApply: (body: ApplyBody) => void;
}

const TONE: Record<string, 'success' | 'warning' | 'error'> = { high: 'success', medium: 'warning', low: 'error' };

export function ProposalsTab({ analysis, projectId, canApply: mayApply, applying, onCite, onApply }: Props) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [boqId, setBoqId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const groups = useMemo(() => groupProposals(analysis.proposals), [analysis.proposals]);
  const applied = analysis.applied;
  const ids = useMemo(
    () => analysis.proposals.filter((p) => canApply(p, applied, edits)).map((p) => p.id),
    [analysis.proposals, applied, edits],
  );
  const chosen = ids.filter((id) => selected.has(id));
  const toggle = (id: string, on: boolean) =>
    setSelected((s) => { const n = new Set(s); if (on) n.add(id); else n.delete(id); return n; });

  if (analysis.proposals.length === 0) {
    return (
      <p className="p-6 text-center text-xs text-content-tertiary" data-testid="proposals-none">
        {t('takeoff_schedules.no_proposals', { defaultValue: 'Nothing to propose yet. Door, window, finish and room schedules produce proposals.' })}
      </p>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto" data-testid="proposal-list">
        {groups.map((g) => {
          const selectable = g.items.filter((p) => ids.includes(p.id));
          const all = selectable.length > 0 && selectable.every((p) => selected.has(p.id));
          return (
            <section key={g.kind} aria-label={humanize(g.kind)}>
              <header className="sticky top-0 z-10 flex items-center justify-between border-b border-border-light bg-surface-secondary px-3 py-1.5">
                <h3 className="text-2xs font-semibold uppercase tracking-wide text-content-secondary">
                  {t(`takeoff_schedules.kind_${g.kind}`, { defaultValue: humanize(g.kind) })}
                  <span className="ms-1.5 font-normal tabular-nums text-content-tertiary">{g.items.length}</span>
                </h3>
                {selectable.length > 0 && (
                  <label className="flex items-center gap-1.5 text-2xs text-content-secondary">
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-oe-blue"
                      checked={all}
                      onChange={(e) => setSelected((s) => { const n = new Set(s); selectable.forEach((p) => e.target.checked ? n.add(p.id) : n.delete(p.id)); return n; })}
                    />
                    {t('takeoff_schedules.select_all', { defaultValue: 'Select all' })}
                  </label>
                )}
              </header>
              <ul className="divide-y divide-border-light">
                {g.items.map((p) => (
                  <ProposalRow
                    key={p.id}
                    p={p}
                    done={p.id in applied}
                    selectable={ids.includes(p.id)}
                    checked={selected.has(p.id)}
                    focused={focus === p.id}
                    tag={p.mark ? tagFor(analysis.tags, p.mark) : undefined}
                    edit={edits[p.id]}
                    onToggle={(on) => toggle(p.id, on)}
                    onEdit={(v) => setEdits((e) => ({ ...e, [p.id]: v }))}
                    onResetEdit={() => setEdits((e) => { const n = { ...e }; delete n[p.id]; return n; })}
                    onFocus={() => { setFocus(p.id); onCite(p.citations); }}
                    onCite={onCite}
                  />
                ))}
              </ul>
            </section>
          );
        })}
      </div>

      <footer className="shrink-0 space-y-2 border-t border-border bg-surface-primary p-3">
        {projectId ? (
          <BOQPicker projectId={projectId} selectedBoqId={boqId} onSelectBoq={setBoqId} showProjectSelector={false} />
        ) : (
          <p className="text-2xs text-content-tertiary">
            {t('takeoff_schedules.no_project', { defaultValue: 'Open this drawing from a project to add positions to its bill.' })}
          </p>
        )}
        <Button
          className="w-full"
          disabled={!mayApply || !boqId || chosen.length === 0}
          loading={applying}
          disabledReason={!mayApply ? t('takeoff_schedules.no_permission', { defaultValue: 'You need permission to edit this bill.' }) : undefined}
          onClick={() => boqId && onApply(buildApplyBody(boqId, null, chosen, analysis.proposals, applied, edits))}
          data-testid="proposals-apply"
        >
          {t('takeoff_schedules.add_to_bill', { defaultValue: 'Add to the bill ({{n}})', n: chosen.length })}
        </Button>
      </footer>
    </div>
  );
}

function ProposalRow({
  p, done, selectable, checked, focused, tag, edit, onToggle, onEdit, onResetEdit, onFocus, onCite,
}: {
  tag: MarkCount | undefined;
  onResetEdit: () => void;
  onCite: (cites: Cite[]) => void;
  p: Proposal;
  done: boolean;
  selectable: boolean;
  checked: boolean;
  focused: boolean;
  edit: string | undefined;
  onToggle: (on: boolean) => void;
  onEdit: (v: string) => void;
  onFocus: () => void;
}) {
  const { t } = useTranslation();
  const actionable = isActionable(p);
  const q = effectiveQuantity(p, edit ? { [p.id]: edit } : {});
  const bad = edit !== undefined && edit.trim() !== '' && parseQuantity(edit) === null;
  const warn = (w: string) => {
    switch (w) {
      case 'qty_mismatch':
        return t('takeoff_schedules.warn_qty_mismatch', { defaultValue: 'Plan shows {{plan}}, schedule says {{sched}}', plan: p.plan_quantity ?? 0, sched: p.schedule_quantity ?? 0 });
      case 'uncertain_tags':
        return t('takeoff_schedules.warn_uncertain_tags', { defaultValue: 'Some tags on the plan are unsure' });
      case 'missing_hardware_set':
        return t('takeoff_schedules.warn_missing_set', { defaultValue: 'Set is not in a hardware schedule' });
      default:
        return humanize(w);
    }
  };
  return (
    <li className={clsx('flex gap-2.5 px-3 py-2.5', focused && 'bg-oe-blue-subtle/40', done && 'opacity-70')}>
      <input
        type="checkbox"
        className="mt-1 h-4 w-4 shrink-0 accent-oe-blue disabled:opacity-40"
        checked={checked && selectable}
        disabled={!selectable}
        aria-label={t('takeoff_schedules.select_proposal', { defaultValue: 'Select {{name}}', name: p.description })}
        onChange={(e) => onToggle(e.target.checked)}
      />
      <div className="min-w-0 flex-1">
        <button
          type="button"
          onClick={onFocus}
          className="block w-full text-start text-sm text-content-primary hover:text-oe-blue-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          {p.description}
        </button>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          {actionable && (
            <Badge size="sm" variant={TONE[confidenceTone(p.confidence)]}>{Math.round(p.confidence * 100)}%</Badge>
          )}
          {p.quantity_source && (
            <span className="text-2xs text-content-tertiary">
              {t(`takeoff_schedules.source_${p.quantity_source}`, { defaultValue: humanize(p.quantity_source) })}
            </span>
          )}
          {p.citations.length > 0 && (
            <button
              type="button"
              onClick={onFocus}
              title={t('takeoff_schedules.cited_cells', { defaultValue: 'Show the schedule cells this comes from' })}
              className="inline-flex items-center gap-1 rounded px-1 text-2xs text-content-tertiary hover:text-oe-blue-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            >
              <FileText size={11} aria-hidden="true" />
              {t('takeoff_schedules.evidence', { defaultValue: 'Evidence: {{n}}', n: p.citations.length })}
            </button>
          )}
          {done && (
            <Badge size="sm" variant="success"><Check size={10} aria-hidden="true" />{t('takeoff_schedules.in_bill', { defaultValue: 'In the bill' })}</Badge>
          )}
        </div>
        {p.warnings.map((w) => (
          <div key={w} className="mt-1">
            <p className="flex items-center gap-1 text-2xs text-semantic-warning">
              <AlertTriangle size={11} className="shrink-0" aria-hidden="true" />
              {warn(w)}
            </p>
            {!done && w === 'qty_mismatch' && p.plan_quantity != null && p.schedule_quantity != null && (
              <div className="mt-1 flex flex-wrap gap-1" role="group" aria-label={t('takeoff_schedules.resolve', { defaultValue: 'Resolve the difference' })}>
                <ResolveChip active={q === p.plan_quantity} onClick={() => onEdit(String(p.plan_quantity))}>
                  {t('takeoff_schedules.use_plan', { defaultValue: 'Use plan count ({{n}})', n: p.plan_quantity })}
                </ResolveChip>
                <ResolveChip active={q === p.schedule_quantity} onClick={() => onEdit(String(p.schedule_quantity))}>
                  {t('takeoff_schedules.use_schedule', { defaultValue: 'Use schedule count ({{n}})', n: p.schedule_quantity })}
                </ResolveChip>
                {tag && tag.hits.length > 0 && (
                  <ResolveChip onClick={() => onCite(tagCites(tag))}>
                    {t('takeoff_schedules.show_tags_short', { defaultValue: 'Show tags on the sheet' })}
                  </ResolveChip>
                )}
                {edit !== undefined && (
                  <ResolveChip onClick={onResetEdit}>{t('takeoff_schedules.undo_choice', { defaultValue: 'Undo' })}</ResolveChip>
                )}
              </div>
            )}
            {w === 'uncertain_tags' && tag && tag.hits.some((h) => !h.counted) && (
              <div className="mt-1">
                <ResolveChip onClick={() => onCite(tag.hits.filter((h) => !h.counted).map((h) => ({ page: h.page, box: h.box, text: h.text })))}>
                  {t('takeoff_schedules.show_unsure', { defaultValue: 'Show unsure tags' })}
                </ResolveChip>
              </div>
            )}
          </div>
        ))}
      </div>
      {actionable && (
        <label className="shrink-0 text-end">
          <span className="sr-only">{t('takeoff_schedules.quantity', { defaultValue: 'Quantity' })}</span>
          <input
            inputMode="decimal"
            value={edit ?? (p.quantity === null ? '' : String(p.quantity))}
            disabled={done}
            placeholder="0"
            aria-invalid={bad || (q === null && !done)}
            onChange={(e) => onEdit(e.target.value)}
            className={clsx(
              'h-7 w-16 rounded-md border bg-surface-primary px-1.5 text-end text-xs tabular-nums text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:bg-surface-secondary',
              bad || (q === null && !done) ? 'border-semantic-error' : 'border-border',
            )}
          />
          <span className="mt-0.5 block text-2xs text-content-tertiary">{p.unit ?? ''}</span>
        </label>
      )}
    </li>
  );
}

function ResolveChip({ children, onClick, active }: { children: React.ReactNode; onClick: () => void; active?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={clsx(
        'h-6 rounded-full px-2 text-2xs ring-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
        active ? 'bg-oe-blue text-content-inverse ring-oe-blue' : 'bg-surface-primary text-content-secondary ring-border hover:text-oe-blue-text',
      )}
    >
      {children}
    </button>
  );
}
