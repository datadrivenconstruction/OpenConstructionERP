// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Import wizard: bring quantities measured elsewhere (CSV / XLSX reports) into
 * the takeoff as "measured outside" rows.
 *
 * Flow: File -> Columns -> Conditions -> Review -> Done (with Undo).
 * Every step after File reuses one server preview, so what the user sees in
 * Review is exactly what Commit writes (the digest ties the two together).
 */

import { WizardMaturityBadge } from '@/features/modules/wizardMaturity';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { AlertTriangle, ArrowLeft, ArrowRight, Check, FileSpreadsheet, Loader2, Undo2, UploadCloud } from 'lucide-react';
import { WideModal } from '@/shared/ui/WideModal';
import { Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { commitImport, importProgress, IoError, previewImport, undoImport, type CommitResult } from '../../lib/io/ioApi';
import {
  CONDITION_PALETTE,
  defaultUnitOf,
  formatBytes,
  formatQuantity,
  initialChoices,
  isSupportedImportFile,
  issueSeverity,
  ISSUE_TEXT,
  mappingProblems,
  ROLE_LABELS,
  ROLES,
  statusCounts,
  withColumnRole,
  type ConditionChoice,
  type DecimalStyle,
  type ImportMapping,
  type ImportPreview,
} from '../../lib/io/importModel';

type Step = 'file' | 'columns' | 'conditions' | 'review' | 'done';
const STEPS: Step[] = ['file', 'columns', 'conditions', 'review'];

export interface ImportWizardProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  /** Drawings of the project, offered as an optional attachment for the imported rows. */
  documents?: { id: string; filename: string }[];
  /** Called after a commit or an undo changed the measurement set. */
  onChanged?: () => void;
}

export function ImportWizard({ open, onClose, projectId, documents = [], onChanged }: ImportWizardProps) {
  const { t } = useTranslation();
  const [step, setStep] = useState<Step>('file');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<ImportMapping | null>(null);
  const [choices, setChoices] = useState<Record<string, ConditionChoice>>({});
  const [documentId, setDocumentId] = useState('');
  const [allowDuplicate, setAllowDuplicate] = useState(false);
  const [busy, setBusy] = useState<'preview' | 'commit' | 'undo' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CommitResult | null>(null);
  const [undone, setUndone] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  // Reset on close so a stale file never carries into the next session.
  useEffect(() => {
    if (open) return;
    abortRef.current?.abort();
    setStep('file');
    setFile(null);
    setPreview(null);
    setMapping(null);
    setChoices({});
    setDocumentId('');
    setAllowDuplicate(false);
    setBusy(null);
    setError(null);
    setResult(null);
    setUndone(false);
    setProgress(null);
  }, [open]);

  const errorText = useCallback(
    (e: unknown): string => {
      const code = e instanceof IoError ? e.code : '';
      const key = code.replace(/^import_file:/, '');
      const known: Record<string, string> = {
        file_too_large: t('takeoff.io.err_too_large', { defaultValue: 'The file is larger than 25 MB.' }),
        too_many_rows: t('takeoff.io.err_too_many_rows', { defaultValue: 'The sheet has more rows than one import can take. Split it and import in parts.' }),
        empty_file: t('takeoff.io.err_empty', { defaultValue: 'The file is empty.' }),
        bad_xlsx: t('takeoff.io.err_bad_xlsx', { defaultValue: 'This does not look like a valid XLSX spreadsheet.' }),
        bad_csv: t('takeoff.io.err_bad_csv', { defaultValue: 'The text file could not be read as a table.' }),
        legacy_xls: t('takeoff.io.err_legacy_xls', { defaultValue: 'Old .xls files are not supported. Save the report as .xlsx or .csv.' }),
        unsupported_format: t('takeoff.io.err_unsupported', { defaultValue: 'Use a .csv, .tsv or .xlsx file.' }),
        no_columns: t('takeoff.io.err_no_columns', { defaultValue: 'No columns were found. Check the header row.' }),
        nothing_to_import: t('takeoff.io.err_nothing', { defaultValue: 'No rows can be imported with this mapping.' }),
        sheet_not_found: t('takeoff.io.err_sheet', { defaultValue: 'That sheet is not in the workbook.' }),
        import_changed: t('takeoff.io.err_changed', { defaultValue: 'The preview no longer matches the file. Go back one step and review again.' }),
        import_duplicate: t('takeoff.io.err_duplicate', { defaultValue: 'This exact file was imported before.' }),
      };
      return known[key] ?? known[code] ?? t('takeoff.io.err_generic', { defaultValue: 'The import service could not process this request. Try again.' });
    },
    [t],
  );

  const runPreview = useCallback(
    async (f: File, m: ImportMapping | null, keepChoices: boolean) => {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      const seq = ++seqRef.current;
      setBusy('preview');
      setError(null);
      try {
        const p = await previewImport(projectId, f, m, ctrl.signal);
        if (seq !== seqRef.current) return null;
        setPreview(p);
        setMapping(p.mapping);
        setChoices((prev) => {
          const fresh = initialChoices(p.conditions, CONDITION_PALETTE);
          if (!keepChoices) return fresh;
          const merged: Record<string, ConditionChoice> = {};
          for (const name of Object.keys(fresh)) merged[name] = prev[name] ?? fresh[name]!;
          return merged;
        });
        return p;
      } catch (e) {
        if (ctrl.signal.aborted) return null;
        setError(errorText(e));
        return null;
      } finally {
        if (seq === seqRef.current) setBusy(null);
      }
    },
    [projectId, errorText],
  );

  const pickFile = useCallback(
    async (f: File | undefined) => {
      if (!f) return;
      if (!isSupportedImportFile(f.name)) {
        setError(errorText(new IoError('unsupported_format', 422)));
        return;
      }
      setFile(f);
      const p = await runPreview(f, null, false);
      if (p) setStep('columns');
    },
    [runPreview, errorText],
  );

  // Mapping edits re-parse after a short pause so typing a header row does not fire a request per key.
  const editTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const editMapping = useCallback(
    (next: ImportMapping) => {
      setMapping(next);
      if (!file) return;
      if (editTimer.current) clearTimeout(editTimer.current);
      editTimer.current = setTimeout(() => void runPreview(file, next, true), 350);
    },
    [file, runPreview],
  );
  useEffect(() => () => { if (editTimer.current) clearTimeout(editTimer.current); }, []);

  const problems = useMemo(() => (mapping ? mappingProblems(mapping) : []), [mapping]);
  const problemText = (code: string) =>
    ({
      no_quantity_column: t('takeoff.io.prob_no_quantity', { defaultValue: 'Mark one column as the quantity (or length / area / volume / count).' }),
      no_condition_column: t('takeoff.io.prob_no_condition', { defaultValue: 'Mark one column as the condition name, or at least a label.' }),
    } as Record<string, string>)[code] ??
    t('takeoff.io.prob_duplicate', { defaultValue: 'Two columns share a role that only one column can have.' });

  const importable = preview?.stats.importable ?? 0;
  const canContinue = step === 'columns' ? !busy && !error && problems.length === 0 && importable > 0 : !busy;

  const commit = useCallback(async () => {
    if (!file || !preview || !mapping) return;
    setBusy('commit');
    setError(null);
    const jobId = crypto.randomUUID();
    // Large imports are written in chunks; poll how far the server got so the wait is not a blank spinner.
    const poll = setInterval(() => {
      void importProgress(jobId)
        .then((p) => { if (p.state !== 'unknown') setProgress({ done: p.done, total: p.total }); })
        .catch(() => undefined);
    }, 700);
    try {
      const r = await commitImport({
        projectId,
        file,
        mapping,
        conditions: choices,
        digest: preview.digest,
        documentId: documentId || null,
        allowDuplicate,
        jobId,
      });
      setResult(r);
      setStep('done');
      onChanged?.();
    } catch (e) {
      setError(errorText(e));
    } finally {
      clearInterval(poll);
      setProgress(null);
      setBusy(null);
    }
  }, [file, preview, mapping, choices, projectId, documentId, allowDuplicate, onChanged, errorText]);

  const undo = useCallback(async () => {
    if (!result) return;
    setBusy('undo');
    try {
      await undoImport(projectId, result.batch_id);
      setUndone(true);
      onChanged?.();
      useToastStore.getState().addToast({
        type: 'success',
        title: t('takeoff.io.undone', { defaultValue: 'Import undone' }),
      });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }, [result, projectId, onChanged, t, errorText]);

  const stepLabel: Record<Step, string> = {
    file: t('takeoff.io.step_file', { defaultValue: 'File' }),
    columns: t('takeoff.io.step_columns', { defaultValue: 'Columns' }),
    conditions: t('takeoff.io.step_conditions', { defaultValue: 'Conditions' }),
    review: t('takeoff.io.step_review', { defaultValue: 'Review' }),
    done: t('takeoff.io.step_review', { defaultValue: 'Review' }),
  };

  const index = STEPS.indexOf(step === 'done' ? 'review' : step);
  const back = () => setStep(STEPS[Math.max(0, index - 1)]!);
  const next = () => setStep(STEPS[Math.min(STEPS.length - 1, index + 1)]!);

  const footer =
    step === 'done' ? (
      <>
        {!undone && (
          <Button
            variant="secondary"
            icon={busy === 'undo' ? <Loader2 size={16} className="animate-spin" /> : <Undo2 size={16} />}
            onClick={undo}
            disabled={busy !== null}
            data-testid="takeoff-import-undo"
          >
            {t('takeoff.io.undo', { defaultValue: 'Undo import' })}
          </Button>
        )}
        <Button variant="primary" onClick={onClose}>
          {t('common.done', { defaultValue: 'Done' })}
        </Button>
      </>
    ) : (
      <>
        {step !== 'file' && (
          <Button variant="ghost" icon={<ArrowLeft size={16} />} onClick={back} disabled={busy === 'commit'}>
            {t('common.back', { defaultValue: 'Back' })}
          </Button>
        )}
        <Button variant="secondary" onClick={onClose} disabled={busy === 'commit'}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
        {step === 'review' ? (
          <Button
            variant="primary"
            onClick={commit}
            disabled={!canContinue || importable === 0 || (!!preview?.duplicate_of && !allowDuplicate) || !!preview?.over_limit}
            icon={busy === 'commit' ? <Loader2 size={16} className="animate-spin" /> : <Check size={16} />}
            data-testid="takeoff-import-commit"
          >
            {t('takeoff.io.commit', { defaultValue_one: 'Import {{count}} row', defaultValue_other: 'Import {{count}} rows', count: importable })}
          </Button>
        ) : step !== 'file' ? (
          <Button variant="primary" onClick={next} disabled={!canContinue} icon={<ArrowRight size={16} />} data-testid="takeoff-import-next">
            {t('common.continue', { defaultValue: 'Continue' })}
          </Button>
        ) : null}
      </>
    );

  return (
    <WideModal
      open={open}
      onClose={onClose}
      busy={busy === 'commit'}
      size="xl"
      title={t('takeoff.io.import_title', { defaultValue: 'Import measurements' })}
      subtitle={
        <>
          {t('takeoff.io.import_subtitle', {
            defaultValue: 'Bring in quantities measured in another tool. They stay marked as measured outside and can be linked to your BOQ.',
          })}{' '}
          <WizardMaturityBadge id="takeoffImport" />
        </>
      }
      footer={footer}
      testId="takeoff-import-wizard"
    >
      {step !== 'done' && <Stepper steps={STEPS} labels={stepLabel} current={index} />}

      {error && (
        <div role="alert" className="mb-4 flex items-start gap-2 rounded-lg border border-semantic-error/30 bg-semantic-error/5 px-3 py-2.5 text-sm text-content">
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-error" />
          <span>{error}</span>
        </div>
      )}

      {step === 'file' && <FileStep busy={busy === 'preview'} fileName={file?.name} onPick={pickFile} />}

      {step === 'columns' && preview && mapping && (
        <ColumnsStep
          preview={preview}
          mapping={mapping}
          problems={problems.map(problemText)}
          busy={busy === 'preview'}
          onChange={editMapping}
        />
      )}

      {step === 'conditions' && preview && <ConditionsStep preview={preview} choices={choices} onChange={setChoices} />}

      {step === 'review' && preview && (
        <ReviewStep
          preview={preview}
          choices={choices}
          documents={documents}
          documentId={documentId}
          onDocument={setDocumentId}
          allowDuplicate={allowDuplicate}
          onAllowDuplicate={setAllowDuplicate}
          progress={busy === 'commit' ? (progress ?? { done: 0, total: importable }) : null}
        />
      )}

      {step === 'done' && result && <DoneStep result={result} undone={undone} />}
    </WideModal>
  );
}

/* ── pieces ─────────────────────────────────────────────────────────── */

function Stepper({ steps, labels, current }: { steps: Step[]; labels: Record<Step, string>; current: number }) {
  const { t } = useTranslation();
  return (
    <ol className="mb-5 flex items-center gap-2" aria-label={t('takeoff.io.progress', { defaultValue: 'Import progress' })}>
      {steps.map((s, i) => {
        const state = i < current ? 'done' : i === current ? 'current' : 'todo';
        return (
          <li key={s} className="flex min-w-0 flex-1 items-center gap-2" aria-current={state === 'current' ? 'step' : undefined}>
            <span
              className={clsx(
                'flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-2xs font-semibold tabular-nums transition-colors',
                state === 'done' && 'bg-oe-blue text-[color:var(--oe-on-accent)]',
                state === 'current' && 'bg-oe-blue/15 text-oe-blue-text ring-2 ring-oe-blue/40',
                state === 'todo' && 'bg-surface-secondary text-content-tertiary',
              )}
            >
              {state === 'done' ? <Check size={12} strokeWidth={3} /> : i + 1}
            </span>
            <span className={clsx('truncate text-xs font-medium', state === 'todo' ? 'text-content-tertiary' : 'text-content')}>{labels[s]}</span>
            {i < steps.length - 1 && <span className={clsx('h-px flex-1', i < current ? 'bg-oe-blue' : 'bg-border-light')} aria-hidden />}
          </li>
        );
      })}
    </ol>
  );
}

function FileStep({ busy, fileName, onPick }: { busy: boolean; fileName?: string; onPick: (f: File | undefined) => void }) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div>
      <button
        type="button"
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); onPick(e.dataTransfer.files[0]); }}
        disabled={busy}
        className={clsx(
          'group flex w-full flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-6 py-14 text-center transition-colors',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue focus-visible:ring-offset-2',
          over ? 'border-oe-blue bg-oe-blue/5' : 'border-border hover:border-oe-blue/60 hover:bg-surface-secondary/60',
        )}
        data-testid="takeoff-import-dropzone"
      >
        {busy ? (
          <Loader2 size={32} className="animate-spin text-oe-blue" />
        ) : (
          <UploadCloud size={32} className="text-content-tertiary transition-colors group-hover:text-oe-blue" />
        )}
        <span className="text-base font-semibold text-content">
          {busy
            ? t('takeoff.io.reading', { defaultValue: 'Reading {{name}}', name: fileName ?? '' })
            : t('takeoff.io.drop', { defaultValue: 'Drop a quantity report here' })}
        </span>
        <span className="max-w-md text-sm text-content-secondary">
          {t('takeoff.io.drop_hint', {
            defaultValue: 'or choose a file. CSV, TSV and spreadsheet (.xlsx) reports are read; columns are detected for you.',
          })}
        </span>
      </button>
      <input
        ref={input}
        type="file"
        accept=".csv,.tsv,.txt,.xlsx,.xlsm"
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => { onPick(e.target.files?.[0]); e.target.value = ''; }}
        data-testid="takeoff-import-file"
      />
      <ul className="mt-4 grid gap-2 text-xs text-content-secondary sm:grid-cols-3">
        {[
          t('takeoff.io.tip_units', { defaultValue: 'Units like 125\' 6 1/2", 12,5 m or 3.2 m2 are understood.' }),
          t('takeoff.io.tip_total', { defaultValue: 'Total and subtotal rows are skipped.' }),
          t('takeoff.io.tip_undo', { defaultValue: 'Every import can be undone as one batch.' }),
        ].map((line) => (
          <li key={line} className="flex gap-2 rounded-lg bg-surface-secondary px-3 py-2">
            <FileSpreadsheet size={14} className="mt-0.5 shrink-0 text-content-tertiary" />
            <span>{line}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ColumnsStep({
  preview,
  mapping,
  problems,
  busy,
  onChange,
}: {
  preview: ImportPreview;
  mapping: ImportMapping;
  problems: string[];
  busy: boolean;
  onChange: (m: ImportMapping) => void;
}) {
  const { t } = useTranslation();
  const { stats } = preview;
  const roleLabel = (r: string) => t(`takeoff.io.role_${r}`, { defaultValue: ROLE_LABELS[r] ?? r });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg bg-surface-secondary px-4 py-2.5 text-sm" aria-live="polite">
        <span className="font-medium text-content">{preview.file.name}</span>
        <span className="text-content-tertiary">{formatBytes(preview.file.size)}</span>
        <span className="ml-auto flex items-center gap-3 text-xs">
          {busy && <Loader2 size={14} className="animate-spin text-oe-blue" />}
          <Stat n={stats.importable} label={t('takeoff.io.stat_ready', { defaultValue: 'ready' })} tone="ok" />
          <Stat n={stats.skipped} label={t('takeoff.io.stat_skipped', { defaultValue: 'skipped' })} tone="muted" />
          <Stat n={stats.error} label={t('takeoff.io.stat_errors', { defaultValue: 'errors' })} tone="bad" />
        </span>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {preview.sheets.length > 1 && (
          <Field label={t('takeoff.io.sheet', { defaultValue: 'Sheet' })}>
            <select
              className="oe-select oe-input-sm w-full"
              value={mapping.sheet ?? preview.sheet}
              onChange={(e) => onChange({ ...mapping, sheet: e.target.value, columns: {}, header_row: 1 })}
            >
              {preview.sheets.map((s) => (
                <option key={s.name} value={s.name}>{s.name} ({s.rows})</option>
              ))}
            </select>
          </Field>
        )}
        <Field label={t('takeoff.io.header_row', { defaultValue: 'Header row' })}>
          <input
            type="number"
            min={1}
            max={200}
            className="oe-input oe-input-sm w-full tabular-nums"
            value={mapping.header_row}
            onChange={(e) => {
              const n = Math.max(1, Math.min(200, Number(e.target.value) || 1));
              onChange({ ...mapping, header_row: n, columns: {} });
            }}
          />
        </Field>
        <Field label={t('takeoff.io.decimal', { defaultValue: 'Decimal separator' })}>
          <select
            className="oe-select oe-input-sm w-full"
            value={mapping.decimal_style}
            onChange={(e) => onChange({ ...mapping, decimal_style: e.target.value as DecimalStyle })}
          >
            <option value="auto">{t('takeoff.io.decimal_auto', { defaultValue: 'Detect (recommended)' })}</option>
            <option value="dot">{t('takeoff.io.decimal_dot', { defaultValue: '1,234.56 (dot)' })}</option>
            <option value="comma">{t('takeoff.io.decimal_comma', { defaultValue: '1.234,56 (comma)' })}</option>
          </select>
        </Field>
        <Field label={t('takeoff.io.default_page', { defaultValue: 'Default sheet for rows without one' })}>
          <input
            type="number"
            min={1}
            className="oe-input oe-input-sm w-full tabular-nums"
            value={mapping.default_page}
            onChange={(e) => onChange({ ...mapping, default_page: Math.max(1, Number(e.target.value) || 1) })}
          />
        </Field>
      </div>

      <div className="flex flex-wrap gap-x-6 gap-y-2">
        {([
          ['skip_totals', t('takeoff.io.opt_skip_totals', { defaultValue: 'Skip total rows' })],
          ['fill_down', t('takeoff.io.opt_fill_down', { defaultValue: 'Fill merged / blank condition cells downward' })],
          ['negative_as_deduction', t('takeoff.io.opt_negative', { defaultValue: 'Treat negative numbers as deductions' })],
        ] as const).map(([key, label]) => (
          <label key={key} className="inline-flex cursor-pointer items-center gap-2 text-sm text-content-secondary">
            <input
              type="checkbox"
              className="h-4 w-4 accent-oe-blue"
              checked={mapping[key]}
              onChange={(e) => onChange({ ...mapping, [key]: e.target.checked })}
            />
            {label}
          </label>
        ))}
      </div>

      <div className="overflow-x-auto rounded-xl border border-border-light">
        <table className="w-full min-w-[640px] border-collapse text-sm">
          <thead>
            <tr className="bg-surface-secondary text-left text-2xs font-semibold uppercase tracking-wide text-content-tertiary">
              <th className="px-3 py-2">{t('takeoff.io.col_header', { defaultValue: 'Column in file' })}</th>
              <th className="px-3 py-2">{t('takeoff.io.col_samples', { defaultValue: 'First values' })}</th>
              <th className="w-56 px-3 py-2">{t('takeoff.io.col_role', { defaultValue: 'Use as' })}</th>
            </tr>
          </thead>
          <tbody>
            {preview.columns.map((c) => {
              const role = mapping.columns[String(c.index)] ?? 'ignore';
              return (
                <tr key={c.index} className={clsx('border-t border-border-light', role === 'ignore' && 'opacity-60')}>
                  <td className="px-3 py-2 align-top">
                    <div className="font-medium text-content">{c.header || `#${c.index + 1}`}</div>
                    {c.unit_hint && <div className="text-2xs text-content-tertiary">{c.unit_hint}</div>}
                  </td>
                  <td className="max-w-[280px] px-3 py-2 align-top text-xs text-content-secondary">
                    <span className="line-clamp-2 break-words">{(() => {
                      const shown = c.samples.map((x) => x.trim()).filter(Boolean).slice(0, 4);
                      return shown.length ? shown.join('  ·  ') : <span className="text-content-quaternary">{t('takeoff.io.empty_value', { defaultValue: '(empty)' })}</span>;
                    })()}</span>
                  </td>
                  <td className="px-3 py-2 align-top">
                    <select
                      className="oe-select oe-input-sm w-full"
                      aria-label={t('takeoff.io.role_for', { defaultValue: 'Use column {{name}} as', name: c.header || `#${c.index + 1}` })}
                      value={role}
                      onChange={(e) => onChange(withColumnRole(mapping, c.index, e.target.value))}
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>{roleLabel(r)}</option>
                      ))}
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {problems.length > 0 && (
        <ul className="space-y-1 text-sm text-semantic-warning-text">
          {problems.map((p) => (
            <li key={p} className="flex gap-2"><AlertTriangle size={14} className="mt-0.5 shrink-0" />{p}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ConditionsStep({
  preview,
  choices,
  onChange,
}: {
  preview: ImportPreview;
  choices: Record<string, ConditionChoice>;
  onChange: (c: Record<string, ConditionChoice>) => void;
}) {
  const { t } = useTranslation();
  const listId = 'takeoff-import-groups';
  const set = (name: string, patch: Partial<ConditionChoice>) =>
    onChange({ ...choices, [name]: { ...choices[name]!, ...patch } });
  if (preview.conditions.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-border px-6 py-12 text-center text-sm text-content-secondary">
        {t('takeoff.io.no_conditions', { defaultValue: 'No conditions were found with this mapping. Go back and mark a condition or label column.' })}
      </p>
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-content-secondary">
        {t('takeoff.io.conditions_hint', {
          defaultValue: 'Each condition becomes a group. Pick a BOQ position to link its quantity; weak matches are only suggested.',
        })}
      </p>
      <datalist id={listId}>
        {preview.existing_groups.map((g) => <option key={g.name} value={g.name} />)}
      </datalist>
      <ul className="space-y-2">
        {preview.conditions.map((c) => {
          const ch = choices[c.name];
          if (!ch) return null;
          const total = Object.entries(c.totals).map(([dim, v]) => formatQuantity(v, defaultUnitOf(dim))).join('  ·  ');
          return (
            <li key={c.name} className="grid gap-3 rounded-xl border border-border-light bg-surface-elevated p-3 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.3fr)]">
              <div className="min-w-0">
                <div className="truncate text-sm font-semibold text-content" title={c.name}>
                  {c.name || t('takeoff.io.unnamed', { defaultValue: '(no name)' })}
                </div>
                <div className="mt-0.5 text-xs text-content-tertiary">
                  {t('takeoff.io.rows_total', { defaultValue_one: '{{count}} row', defaultValue_other: '{{count}} rows', count: c.rows })}
                  {total && <span className="ml-2 tabular-nums">{total}</span>}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  value={ch.color ?? '#2563eb'}
                  onChange={(e) => set(c.name, { color: e.target.value })}
                  className="h-8 w-8 shrink-0 cursor-pointer rounded-md border border-border bg-transparent p-0.5"
                  aria-label={t('takeoff.io.color_for', { defaultValue: 'Colour for {{name}}', name: c.name })}
                />
                <input
                  list={listId}
                  className="oe-input oe-input-sm min-w-0 flex-1"
                  value={ch.group ?? ''}
                  placeholder={t('takeoff.io.group_ph', { defaultValue: 'Group name' })}
                  aria-label={t('takeoff.io.group_for', { defaultValue: 'Group for {{name}}', name: c.name })}
                  onChange={(e) => set(c.name, { group: e.target.value || null })}
                />
              </div>
              <select
                className="oe-select oe-input-sm w-full min-w-0"
                value={ch.boq_position_id ?? ''}
                aria-label={t('takeoff.io.boq_for', { defaultValue: 'BOQ position for {{name}}', name: c.name })}
                onChange={(e) => set(c.name, { boq_position_id: e.target.value || null })}
              >
                <option value="">{t('takeoff.io.no_link', { defaultValue: 'Do not link to BOQ' })}</option>
                {c.boq_suggestions.map((s) => (
                  <option key={s.position_id} value={s.position_id}>
                    {s.ordinal} · {s.description.slice(0, 60)} ({Math.round(s.score * 100)}%)
                  </option>
                ))}
              </select>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function ReviewStep({
  preview,
  choices,
  documents,
  documentId,
  onDocument,
  allowDuplicate,
  onAllowDuplicate,
  progress,
}: {
  preview: ImportPreview;
  choices: Record<string, ConditionChoice>;
  documents: { id: string; filename: string }[];
  documentId: string;
  onDocument: (id: string) => void;
  allowDuplicate: boolean;
  onAllowDuplicate: (v: boolean) => void;
  progress: { done: number; total: number } | null;
}) {
  const { t } = useTranslation();
  const counts = statusCounts(preview.rows);
  const linked = Object.values(choices).filter((c) => c.boq_position_id).length;
  const totals = preview.stats.totals as Record<string, string> | undefined;
  return (
    <div className="space-y-4">
      {progress && (
        <div role="status" aria-live="polite" className="rounded-lg bg-surface-secondary px-4 py-3">
          <div className="mb-2 flex justify-between text-xs tabular-nums text-content-secondary">
            <span>{t('takeoff.io.writing', { defaultValue: 'Writing measurements' })}</span>
            <span>{progress.done} / {progress.total}</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-border-light">
            <div
              className="h-full rounded-full bg-oe-blue transition-[width] duration-300 motion-reduce:transition-none"
              style={{ width: `${progress.total ? Math.min(100, (progress.done / progress.total) * 100) : 0}%` }}
            />
          </div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Tile value={preview.stats.importable} label={t('takeoff.io.tile_rows', { defaultValue: 'rows to import' })} />
        <Tile value={preview.conditions.length} label={t('takeoff.io.tile_conditions', { defaultValue: 'conditions' })} />
        <Tile value={linked} label={t('takeoff.io.tile_linked', { defaultValue: 'linked to BOQ' })} />
        <Tile
          value={preview.stats.skipped + preview.stats.error}
          label={t('takeoff.io.tile_left_out', { defaultValue: 'left out' })}
          tone={preview.stats.error > 0 ? 'bad' : undefined}
        />
      </div>

      {totals && (
        <p className="text-sm tabular-nums text-content-secondary">
          {(['length', 'area', 'volume', 'count'] as const)
            .filter((k) => totals[k] !== undefined && Number(totals[k]) !== 0)
            .map((k) => formatQuantity(totals[k], defaultUnitOf(k)))
            .join('  ·  ')}
        </p>
      )}

      {preview.duplicate_of && (
        <label className="flex items-start gap-3 rounded-lg border border-semantic-warning/40 bg-semantic-warning/5 px-3 py-2.5 text-sm text-content">
          <input type="checkbox" className="mt-0.5 h-4 w-4 accent-oe-blue" checked={allowDuplicate} onChange={(e) => onAllowDuplicate(e.target.checked)} />
          <span>
            {t('takeoff.io.duplicate', {
              defaultValue_one: 'This exact file was already imported ({{count}} row). Tick to import it again.',
              defaultValue_other: 'This exact file was already imported ({{count}} rows). Tick to import it again.',
              count: preview.duplicate_of.rows,
            })}
          </span>
        </label>
      )}
      {preview.over_limit && (
        <p role="alert" className="rounded-lg border border-semantic-error/30 bg-semantic-error/5 px-3 py-2.5 text-sm text-content">
          {t('takeoff.io.over_limit', { defaultValue: 'This sheet has more importable rows than one import accepts. Split the file.' })}
        </p>
      )}

      {documents.length > 0 && (
        <Field label={t('takeoff.io.attach', { defaultValue: 'Attach to a drawing (optional)' })}>
          <select className="oe-select oe-input-sm w-full max-w-md" value={documentId} onChange={(e) => onDocument(e.target.value)}>
            <option value="">{t('takeoff.io.attach_none', { defaultValue: 'None, keep as measured outside' })}</option>
            {documents.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
          </select>
        </Field>
      )}

      <div className="overflow-x-auto rounded-xl border border-border-light">
        <table className="w-full min-w-[620px] border-collapse text-sm">
          <thead>
            <tr className="bg-surface-secondary text-left text-2xs font-semibold uppercase tracking-wide text-content-tertiary">
              <th className="px-3 py-2">{t('takeoff.io.row', { defaultValue: 'Row' })}</th>
              <th className="px-3 py-2">{t('takeoff.io.condition', { defaultValue: 'Condition' })}</th>
              <th className="px-3 py-2 text-right">{t('takeoff.io.quantity', { defaultValue: 'Quantity' })}</th>
              <th className="px-3 py-2">{t('takeoff.io.source', { defaultValue: 'As written' })}</th>
              <th className="px-3 py-2">{t('takeoff.io.status', { defaultValue: 'Status' })}</th>
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((r) => (
              <tr key={r.row_no} className={clsx('border-t border-border-light', r.status === 'skipped' && 'opacity-55')}>
                <td className="px-3 py-1.5 tabular-nums text-content-tertiary">{r.row_no}</td>
                <td className="max-w-[220px] truncate px-3 py-1.5 text-content" title={r.condition}>{r.condition || r.label || '—'}</td>
                <td className="px-3 py-1.5 text-right tabular-nums text-content">
                  {r.is_deduction && '−'}{formatQuantity(r.value, r.unit)}
                </td>
                <td className="max-w-[160px] truncate px-3 py-1.5 text-xs text-content-tertiary" title={r.source_text}>{r.source_text}</td>
                <td className="px-3 py-1.5"><RowStatus row={r} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-content-tertiary">
        {preview.rows_truncated
          ? t('takeoff.io.sample', { defaultValue: 'Showing a sample that includes every row with a problem. {{ok}} rows are fine.', ok: counts.ok })
          : t('takeoff.io.all_rows', { defaultValue: 'Every row of the file is listed.' })}
      </p>
    </div>
  );
}

function RowStatus({ row }: { row: ImportPreview['rows'][number] }) {
  const { t } = useTranslation();
  const hasError = row.status === 'error' || row.issues.some((i) => issueSeverity(i.code) === 'error');
  const label =
    row.status === 'skipped' ? t('takeoff.io.st_skipped', { defaultValue: 'Skipped' })
    : hasError ? t('takeoff.io.st_error', { defaultValue: 'Error' })
    : row.status === 'warning' ? t('takeoff.io.st_warning', { defaultValue: 'Check' })
    : t('takeoff.io.st_ok', { defaultValue: 'OK' });
  const tip = row.issues.map((i) => t(`takeoff.io.issue_${i.code}`, { defaultValue: ISSUE_TEXT[i.code] ?? i.code })).join(' ');
  return (
    <span
      title={tip || undefined}
      className={clsx(
        'inline-flex items-center rounded-full px-2 py-0.5 text-2xs font-medium',
        row.status === 'skipped' ? 'bg-surface-secondary text-content-tertiary'
        : hasError ? 'bg-semantic-error/10 text-semantic-error'
        : row.status === 'warning' ? 'bg-semantic-warning/10 text-semantic-warning-text'
        : 'bg-semantic-success/10 text-semantic-success',
      )}
    >
      {label}
    </span>
  );
}

function DoneStep({ result, undone }: { result: CommitResult; undone: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col items-center gap-3 py-8 text-center" data-testid="takeoff-import-done">
      <span className={clsx('flex h-14 w-14 items-center justify-center rounded-full', undone ? 'bg-surface-secondary text-content-tertiary' : 'bg-semantic-success/10 text-semantic-success')}>
        {undone ? <Undo2 size={26} /> : <Check size={28} strokeWidth={2.5} />}
      </span>
      <h3 className="text-lg font-semibold text-content">
        {undone
          ? t('takeoff.io.done_undone', { defaultValue: 'Import undone' })
          : t('takeoff.io.done_title', { defaultValue_one: '{{count}} measurement imported', defaultValue_other: '{{count}} measurements imported', count: result.created })}
      </h3>
      {!undone && (
        <p className="max-w-md text-sm text-content-secondary">
          {t('takeoff.io.done_body', {
            defaultValue_one: '{{count}} linked to a BOQ position. They appear in the quantity summary marked as measured outside, and the BOQ itself was not changed.',
            defaultValue_other: '{{count}} linked to BOQ positions. They appear in the quantity summary marked as measured outside, and the BOQ itself was not changed.',
            count: result.linked,
          })}
        </p>
      )}
    </div>
  );
}

/* ── small atoms ────────────────────────────────────────────────────── */

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block min-w-0">
      <span className="mb-1 block text-2xs font-medium text-content-tertiary">{label}</span>
      {children}
    </label>
  );
}

function Stat({ n, label, tone }: { n: number; label: string; tone: 'ok' | 'muted' | 'bad' }) {
  return (
    <span
      className={clsx(
        'tabular-nums',
        tone === 'ok' && 'text-semantic-success',
        tone === 'bad' && n > 0 && 'text-semantic-error',
        (tone === 'muted' || (tone === 'bad' && n === 0)) && 'text-content-tertiary',
      )}
    >
      <strong className="font-semibold">{n}</strong> {label}
    </span>
  );
}

function Tile({ value, label, tone }: { value: number; label: string; tone?: 'bad' }) {
  return (
    <div className="rounded-xl border border-border-light bg-surface-elevated px-4 py-3">
      <div className={clsx('text-2xl font-semibold tabular-nums', tone === 'bad' ? 'text-semantic-error' : 'text-content')}>{value}</div>
      <div className="text-xs text-content-tertiary">{label}</div>
    </div>
  );
}
