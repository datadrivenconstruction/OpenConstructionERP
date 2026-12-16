// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Export dialog: one scope (drawings, conditions), three formats.
 *
 * A preflight call runs whenever the scope changes so the user sees what the
 * file will and will not contain (rows without geometry, uncalibrated sheets)
 * before downloading, instead of finding a silently thinner drawing later.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, Check, Download, FileSpreadsheet, FileText, Loader2, PenTool } from 'lucide-react';
import { WideModal } from '@/shared/ui/WideModal';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import {
  exportPreflight,
  IoError,
  runExport,
  type ExportFormat,
  type ExportOutcome,
  type Preflight,
} from '../../lib/io/ioApi';
import { buildExportBody, formatCaveats, type ExportOptions } from '../../lib/io/exportModel';

export interface ExportDialogProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  /** Pre-select one drawing, e.g. the one open in the viewer. */
  currentDocumentId?: string | null;
}

const FORMATS: { id: ExportFormat; icon: typeof FileText }[] = [
  { id: 'xlsx', icon: FileSpreadsheet },
  { id: 'pdf', icon: FileText },
  { id: 'dxf', icon: PenTool },
];

export function ExportDialog({ open, onClose, projectId, currentDocumentId }: ExportDialogProps) {
  const { t } = useTranslation();
  const [format, setFormat] = useState<ExportFormat>('xlsx');
  const [docs, setDocs] = useState<Set<string> | null>(() => (currentDocumentId ? new Set([currentDocumentId]) : null)); // null = all
  const [groups, setGroups] = useState<Set<string> | null>(null);
  const [opts, setOpts] = useState<ExportOptions>({
    dxfUnit: 'm',
    dxfUncalibrated: 'skip',
    hatch: true,
    labels: true,
    frames: true,
    legend: true,
    summaryPage: true,
    onlyMarkedPages: false,
  });
  const [pre, setPre] = useState<Preflight | null>(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<ExportOutcome | null>(null);

  useEffect(() => {
    if (!open) return;
    setDone(null);
    setError(null);
    setDocs(currentDocumentId ? new Set([currentDocumentId]) : null);
    setGroups(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const scopeKey = `${[...(docs ?? [])].sort().join(',')}|${[...(groups ?? [])].sort().join(',')}|${docs === null}|${groups === null}`;
  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    setLoading(true);
    exportPreflight(
      {
        project_id: projectId,
        document_ids: docs ? [...docs] : null,
        groups: groups ? [...groups] : null,
      },
      ctrl.signal,
    )
      .then((p) => { setPre(p); setError(null); })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e instanceof IoError && e.status === 403 ? t('takeoff.io.exp_err_forbidden', { defaultValue: 'You do not have access to export this project.' }) : t('takeoff.io.exp_err_preflight', { defaultValue: 'Could not read the takeoff. Try again.' })); })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, projectId, scopeKey]);

  const toggle = (set: Set<string> | null, all: string[], id: string): Set<string> | null => {
    const cur = new Set(set ?? all);
    if (cur.has(id)) cur.delete(id);
    else cur.add(id);
    return cur.size === all.length ? null : cur;
  };

  const caveats = useMemo(() => (pre ? formatCaveats(format, pre, docs !== null) : []), [pre, format, docs]);
  const nothing = !!pre && pre.total === 0;
  const emptySelection = (docs !== null && docs.size === 0) || (groups !== null && groups.size === 0);

  const go = useCallback(async () => {
    setRunning(true);
    setError(null);
    try {
      const out = await runExport(format, buildExportBody(format, projectId, docs, groups, opts));
      setDone(out);
      useToastStore.getState().addToast({
        type: 'success',
        title: t('takeoff.io.exp_done', { defaultValue: 'Export ready' }),
        message: out.filename,
      });
    } catch (e) {
      setError(
        e instanceof IoError && e.status === 404
          ? t('takeoff.io.exp_err_nothing', { defaultValue: 'Nothing to export for this selection.' })
          : t('takeoff.io.exp_err_run', { defaultValue: 'The export failed. Try again, or narrow the selection.' }),
      );
    } finally {
      setRunning(false);
    }
  }, [format, projectId, docs, groups, opts, t]);

  const label: Record<ExportFormat, { name: string; hint: string }> = {
    xlsx: {
      name: t('takeoff.io.fmt_xlsx', { defaultValue: 'Spreadsheet (XLSX)' }),
      hint: t('takeoff.io.fmt_xlsx_hint', { defaultValue: 'Summary, by sheet, floor and room, materials and a provenance audit.' }),
    },
    pdf: {
      name: t('takeoff.io.fmt_pdf', { defaultValue: 'Marked-up PDF' }),
      hint: t('takeoff.io.fmt_pdf_hint', { defaultValue: 'Your drawings with vector markup, a legend and per-sheet totals.' }),
    },
    dxf: {
      name: t('takeoff.io.fmt_dxf', { defaultValue: 'DXF drawing' }),
      hint: t('takeoff.io.fmt_dxf_hint', { defaultValue: 'One layer per condition, closed polylines, hatches and labels.' }),
    },
  };

  return (
    <WideModal
      open={open}
      onClose={onClose}
      busy={running}
      size="lg"
      title={t('takeoff.io.export_title', { defaultValue: 'Export takeoff' })}
      subtitle={t('takeoff.io.export_subtitle', { defaultValue: 'Choose what to include, then a format.' })}
      testId="takeoff-export-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={running}>
            {done ? t('common.close', { defaultValue: 'Close' }) : t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            onClick={go}
            disabled={running || loading || nothing || emptySelection || !pre}
            icon={running ? <Loader2 size={16} className="animate-spin" /> : <Download size={16} />}
            data-testid="takeoff-export-run"
          >
            {running
              ? t('takeoff.io.exp_building', { defaultValue: 'Building file' })
              : t('takeoff.io.exp_download', { defaultValue: 'Download {{format}}', format: format.toUpperCase() })}
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div role="radiogroup" aria-label={t('takeoff.io.format', { defaultValue: 'Format' })} className="grid gap-2 sm:grid-cols-3">
          {FORMATS.map(({ id, icon: Icon }) => {
            const on = format === id;
            return (
              <button
                key={id}
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => { setFormat(id); setDone(null); }}
                className={clsx(
                  'flex flex-col items-start gap-1.5 rounded-xl border p-3 text-left transition-colors',
                  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue focus-visible:ring-offset-2',
                  on ? 'border-oe-blue bg-oe-blue/5' : 'border-border-light hover:border-border hover:bg-surface-secondary/60',
                )}
                data-testid={`takeoff-export-fmt-${id}`}
              >
                <span className="flex w-full items-center gap-2">
                  <Icon size={18} className={on ? 'text-oe-blue' : 'text-content-tertiary'} />
                  <span className="text-sm font-semibold text-content">{label[id].name}</span>
                  {on && <Check size={14} className="ml-auto text-oe-blue" />}
                </span>
                <span className="text-xs leading-snug text-content-secondary">{label[id].hint}</span>
              </button>
            );
          })}
        </div>

        {error && (
          <div role="alert" className="flex items-start gap-2 rounded-lg border border-semantic-error/30 bg-semantic-error/5 px-3 py-2.5 text-sm text-content">
            <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-error" />
            <span>{error}</span>
          </div>
        )}

        {!pre && loading && (
          <div className="flex items-center justify-center gap-2 py-8 text-sm text-content-tertiary">
            <Loader2 size={16} className="animate-spin" />
            {t('takeoff.io.exp_reading', { defaultValue: 'Reading the takeoff' })}
          </div>
        )}

        {nothing && (
          <p className="rounded-xl border border-dashed border-border px-6 py-10 text-center text-sm text-content-secondary">
            {t('takeoff.io.exp_empty', { defaultValue: 'There are no measurements to export yet.' })}
          </p>
        )}

        {pre && !nothing && (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <Picker
                title={t('takeoff.io.scope_docs', { defaultValue: 'Drawings' })}
                items={pre.documents.map((d) => ({ id: d.id, name: d.name, count: d.rows }))}
                selected={docs}
                onToggle={(id) => setDocs(toggle(docs, pre.documents.map((d) => d.id), id))}
                onAll={() => setDocs(null)}
              />
              <Picker
                title={t('takeoff.io.scope_groups', { defaultValue: 'Conditions' })}
                items={pre.groups.map((g) => ({ id: g.name, name: g.name, count: g.rows, color: g.color }))}
                selected={groups}
                onToggle={(id) => setGroups(toggle(groups, pre.groups.map((g) => g.name), id))}
                onAll={() => setGroups(null)}
              />
            </div>

            <FormatOptions format={format} opts={opts} onChange={setOpts} />

            <div className={clsx('rounded-xl bg-surface-secondary px-4 py-3 text-sm', loading && 'opacity-60')} aria-live="polite">
              <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 tabular-nums">
                <span className="font-semibold text-content">
                  {t('takeoff.io.pf_total', { defaultValue_one: '{{count}} measurement', defaultValue_other: '{{count}} measurements', count: pre.total })}
                </span>
                {format !== 'xlsx' && (
                  <span className="text-content-secondary">
                    {t('takeoff.io.pf_drawable', { defaultValue: '{{count}} with geometry', count: pre.drawable })}
                  </span>
                )}
                {pre.measured_outside > 0 && (
                  <span className="text-content-secondary">
                    {t('takeoff.io.pf_outside', { defaultValue: '{{count}} measured outside', count: pre.measured_outside })}
                  </span>
                )}
              </div>
              {caveats.length > 0 && (
                <ul className="mt-2 space-y-1 text-xs text-semantic-warning-text">
                  {caveats.map((c) => (
                    <li key={c.code} className="flex gap-2">
                      <AlertTriangle size={13} className="mt-0.5 shrink-0" />
                      {t(`takeoff.io.caveat_${c.code}`, { ...CAVEAT_TEXT[c.code], count: c.count })}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}

        {done && (
          <div className="flex items-center gap-2 rounded-lg border border-semantic-success/30 bg-semantic-success/5 px-3 py-2.5 text-sm text-content" role="status">
            <Check size={16} className="shrink-0 text-semantic-success" />
            <span className="min-w-0 truncate">{done.filename}</span>
          </div>
        )}
      </div>
    </WideModal>
  );
}

const CAVEAT_TEXT: Record<string, { defaultValue_one: string; defaultValue_other: string }> = {
  no_geometry: {
    defaultValue_one: '{{count}} row was measured outside and has no drawing geometry; it is listed in the workbook only.',
    defaultValue_other: '{{count}} rows were measured outside and have no drawing geometry; they are listed in the workbook only.',
  },
  uncalibrated: {
    defaultValue_one: '{{count}} drawn measurement is on a sheet without a scale and cannot be placed in real units.',
    defaultValue_other: '{{count}} drawn measurements are on sheets without a scale and cannot be placed in real units.',
  },
  no_source_pdf: {
    defaultValue_one: 'The source PDF of {{count}} drawing is no longer stored; that sheet is left out of the PDF.',
    defaultValue_other: 'The source PDFs of {{count}} drawings are no longer stored; those sheets are left out of the PDF.',
  },
};

function Picker({
  title,
  items,
  selected,
  onToggle,
  onAll,
}: {
  title: string;
  items: { id: string; name: string; count: number; color?: string | null }[];
  selected: Set<string> | null;
  onToggle: (id: string) => void;
  onAll: () => void;
}) {
  const { t } = useTranslation();
  return (
    <fieldset className="min-w-0 rounded-xl border border-border-light p-3">
      <legend className="sr-only">{title}</legend>
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold text-content">{title}</span>
        <button
          type="button"
          onClick={onAll}
          disabled={selected === null}
          className="rounded text-xs font-medium text-oe-blue-text hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue disabled:text-content-tertiary disabled:no-underline"
        >
          {t('takeoff.io.all', { defaultValue: 'All' })}
        </button>
      </div>
      <ul className="max-h-40 space-y-0.5 overflow-y-auto pr-1">
        {items.map((it) => {
          const on = selected === null || selected.has(it.id);
          return (
            <li key={it.id}>
              <label className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-surface-secondary">
                <input type="checkbox" className="h-4 w-4 shrink-0 accent-oe-blue" checked={on} onChange={() => onToggle(it.id)} />
                {it.color && <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: it.color }} aria-hidden />}
                <span className="min-w-0 flex-1 truncate text-content" title={it.name}>{it.name}</span>
                <span className="text-2xs tabular-nums text-content-tertiary">{it.count}</span>
              </label>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

function FormatOptions({
  format,
  opts,
  onChange,
}: {
  format: ExportFormat;
  opts: ExportOptions;
  onChange: (o: ExportOptions) => void;
}) {
  const { t } = useTranslation();
  const check = (key: keyof ExportOptions, text: string) => (
    <label key={key} className="inline-flex cursor-pointer items-center gap-2 text-sm text-content-secondary">
      <input
        type="checkbox"
        className="h-4 w-4 accent-oe-blue"
        checked={opts[key] as boolean}
        onChange={(e) => onChange({ ...opts, [key]: e.target.checked })}
      />
      {text}
    </label>
  );
  if (format === 'xlsx') {
    return (
      <p className="text-sm text-content-secondary">
        {t('takeoff.io.xlsx_sheets', { defaultValue: 'Sheets: Summary, By sheet, Floor and room, Materials, Provenance, Details.' })}
      </p>
    );
  }
  if (format === 'pdf') {
    return (
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {check('labels', t('takeoff.io.opt_labels', { defaultValue: 'Quantity labels' }))}
        {check('legend', t('takeoff.io.opt_legend', { defaultValue: 'Legend on each sheet' }))}
        {check('summaryPage', t('takeoff.io.opt_summary', { defaultValue: 'Summary page' }))}
        {check('onlyMarkedPages', t('takeoff.io.opt_only_marked', { defaultValue: 'Only sheets with markup' }))}
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="mb-1 block text-2xs font-medium text-content-tertiary">{t('takeoff.io.dxf_unit', { defaultValue: 'Drawing unit' })}</span>
          <select className="oe-select oe-input-sm w-full" value={opts.dxfUnit} onChange={(e) => onChange({ ...opts, dxfUnit: e.target.value as ExportOptions['dxfUnit'] })}>
            {(['m', 'mm', 'cm', 'ft', 'in'] as const).map((u) => <option key={u} value={u}>{u}</option>)}
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-2xs font-medium text-content-tertiary">{t('takeoff.io.dxf_uncal', { defaultValue: 'Sheets without a scale' })}</span>
          <select className="oe-select oe-input-sm w-full" value={opts.dxfUncalibrated} onChange={(e) => onChange({ ...opts, dxfUncalibrated: e.target.value as ExportOptions['dxfUncalibrated'] })}>
            <option value="skip">{t('takeoff.io.dxf_uncal_skip', { defaultValue: 'Leave out' })}</option>
            <option value="paper">{t('takeoff.io.dxf_uncal_paper', { defaultValue: 'Draw in paper units' })}</option>
          </select>
        </label>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {check('hatch', t('takeoff.io.opt_hatch', { defaultValue: 'Hatch areas' }))}
        {check('labels', t('takeoff.io.opt_labels', { defaultValue: 'Quantity labels' }))}
        {check('frames', t('takeoff.io.opt_frames', { defaultValue: 'Sheet frames' }))}
      </div>
    </div>
  );
}
