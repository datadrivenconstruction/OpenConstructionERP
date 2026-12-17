// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Modal wizard for previewing a BOQ file import before committing it. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  X,
  Loader2,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FileSpreadsheet,
  Download,
} from 'lucide-react';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import { activeLanguageTag, extractErrorMessageFromBody } from '@/shared/lib/api';
import { fmtFixed } from '@/shared/lib/formatters';
import { importIssueText, type ImportIssue } from './importIssueText';
import { importWarningLines, type QuantityWarning } from './importWarnings';
import { alreadyImported, importFailureFromBody, importFailureText } from './importFailureText';
import { chooseColumn, columnMappingField, type ColumnMapping } from './columnMappingOverride';
import {
  ImportJobFailedError,
  importProgressText,
  isImportJob,
  waitForImportJob,
  type ImportProgress,
} from './importJob';
import type { FidelityReport } from './exchangeFidelityApi';
import {
  applyFields,
  hasReviewableChanges,
  isSpreadsheetName,
  previewExcelChanges,
  type ExcelReviewPreview,
  type ReviewChoices,
} from './excelReviewApi';
import { ExcelReviewDialog } from './ExcelReviewDialog';
import { needsAttention } from './exchangeFidelityText';
import { FidelityReportView } from './FidelityReportView';

/* ── Types ──────────────────────────────────────────────────────────── */

interface PreviewPosition {
  ordinal: string;
  code: string;
  description: string;
  unit: string;
  quantity: string | number | null;
  /** Money arrives as a decimal string ("12.50") so no precision is lost. */
  unit_rate: string | number | null;
  total: string | number | null;
  is_section: boolean;
}

type PreviewWarning = ImportIssue;
type PreviewError = ImportIssue;

interface PreviewResponse {
  positions: PreviewPosition[];
  total_positions: number;
  total_sections: number;
  currency: string;
  source_format: string;
  warnings: PreviewWarning[];
  errors: PreviewError[];
  skipped: number;
  truncated: boolean;
  /** What the import will not carry into the bill; null when the report failed. */
  fidelity?: FidelityReport | null;
  metadata?: {
    original_columns?: string[];
    column_mapping?: Record<string, string>;
    /** Measured rows read from an XPWE bill's measurement sheets. */
    measurement_rows?: number;
    [key: string]: unknown;
  };
}

/** The canonical BOQ fields a column can map to: the targets the importer accepts. */
const CANONICAL_FIELDS = [
  { value: '', label: 'Skip' },
  { value: 'ordinal', label: 'Position number' },
  { value: 'description', label: 'Description' },
  { value: 'unit', label: 'Unit' },
  { value: 'quantity', label: 'Quantity' },
  { value: 'unit_rate', label: 'Unit rate' },
  { value: 'total', label: 'Total' },
  { value: 'classification', label: 'Classification' },
] as const;

interface ImportPreviewDialogProps {
  open: boolean;
  onClose: () => void;
  boqId: string;
  onImported: () => void;
  /** Open the stored exchange report of a finished import. */
  onFidelityReport?: (reportId: string) => void;
  /** A file chosen before the dialog opened; it is previewed at once. */
  initialFile?: File | null;
  /** Open the bill structuring tool on the freshly imported bill. */
  onStructure?: () => void;
  /** The bill the rows go into, named in the confirmation. */
  boqName?: string;
}

type Step = 'upload' | 'preview' | 'confirm';

/* ── Helpers ────────────────────────────────────────────────────────── */

const FORMAT_EXTS: Record<string, string[]> = {
  GAEB: ['x81', 'x83', 'x84'],
  Excel: ['xlsx', 'xls'],
  CSV: ['csv'],
  PDF: ['pdf'],
  XPWE: ['xpwe', 'pwe'],
};

function detectFormat(filename: string): string {
  const ext = (filename.split('.').pop() ?? '').toLowerCase();
  // GAEB files that end in .xml but have .x8* in the name
  if (ext === 'xml' && /\.(x8[134]|gaeb)\.xml$/i.test(filename)) return 'GAEB';
  for (const [fmt, exts] of Object.entries(FORMAT_EXTS)) {
    if (exts.includes(ext)) return fmt;
  }
  if (ext === 'xml') return 'XML';
  return ext.toUpperCase() || 'Unknown';
}

const SUPPORTED_FORMATS = ['GAEB', 'Excel', 'PDF', 'CSV', 'XPWE'] as const;

const MAX_PREVIEW_ROWS = 500;

function fmtNumber(v: number | string | null | undefined): string {
  if (v == null || v === '') return '';
  return fmtFixed(typeof v === 'number' ? v : Number(v), 2);
}

/* ── Component ──────────────────────────────────────────────────────── */

export function ImportPreviewDialog({ open, onClose, boqId, onImported, onFidelityReport, initialFile, onStructure, boqName }: ImportPreviewDialogProps) {
  const [fidelityExpanded, setFidelityExpanded] = useState(false);
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [step, setStep] = useState<Step>('upload');
  // The dry-run diff of an edited export, shown before it is applied.
  const [review, setReview] = useState<ExcelReviewPreview | null>(null);
  const reviewMutation = useMutation({ mutationFn: (f: File) => previewExcelChanges(boqId, f) });
  const [file, setFile] = useState<File | null>(null);
  const [fileFormat, setFileFormat] = useState<string>('');
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [parsing, setParsing] = useState(false);
  const [importing, setImporting] = useState(false);
  // Progress of the background job the import runs as; null before it answers.
  const [jobProgress, setJobProgress] = useState<ImportProgress | null>(null);
  // Stops polling when the editor goes away. Closing the dialog does not: the
  // import goes on on the server and its result toast still comes.
  const jobWaitRef = useRef<AbortController | null>(null);
  useEffect(() => () => jobWaitRef.current?.abort(), []);
  const [error, setError] = useState<string | null>(null);
  // The file was imported into this bill before: said in words, with the
  // choice to import it again.
  const [alreadyDone, setAlreadyDone] = useState<string | null>(null);
  const [warningsExpanded, setWarningsExpanded] = useState(false);
  const [errorsExpanded, setErrorsExpanded] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  // What the importer read each column as, and what the user has chosen.
  // Only the difference is sent, see columnMappingOverride.ts.
  const [readMapping, setReadMapping] = useState<ColumnMapping>({});
  const [columnMapping, setColumnMapping] = useState<ColumnMapping>({});
  // The mapping field the preview on screen was made with. The import sends
  // exactly this, and a mapping changed since has to be previewed first, so
  // the counts the user confirms are the bill that lands.
  const [previewedMapping, setPreviewedMapping] = useState<string | null>(null);
  const [mappingExpanded, setMappingExpanded] = useState(false);

  // Reset state when the dialog closes
  useEffect(() => {
    if (!open) {
      setStep('upload');
      setFile(null);
      setFileFormat('');
      setPreview(null);
      setParsing(false);
      setImporting(false);
      setJobProgress(null);
      setError(null);
      setWarningsExpanded(false);
      setErrorsExpanded(false);
      setDragOver(false);
      setReadMapping({});
      setColumnMapping({});
      setPreviewedMapping(null);
      setMappingExpanded(false);
    }
  }, [open]);

  // Escape key
  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [open, onClose]);

  /* ── Step 1: Upload & parse ─────────────────────────────────────── */

  // ``again`` previews the same file once more with ``mapping``, the columns
  // the user changed, so a header the importer did not know can reach the
  // import; a new file starts from the importer's own reading.
  const handleFile = useCallback(
    async (f: File, mapping: string | null = null, again = false) => {
      if (!again) {
        setFile(f);
        setFileFormat(detectFormat(f.name));
        setStep('upload'); // Stay on upload step while parsing
      }
      setError(null);
      setAlreadyDone(null);
      setParsing(true);

      const token = useAuthStore.getState().accessToken;
      const form = new FormData();
      form.append('file', f);
      if (mapping) form.append('column_mapping', mapping);

      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 90_000);

      try {
        const res = await fetch('/api/v1/boq/import/preview/', {
          method: 'POST',
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          body: form,
          signal: controller.signal,
        });
        clearTimeout(timeoutId);

        if (!res.ok) {
          const body = await res.json().catch(() => ({ detail: res.statusText }));
          const failed = t('boq.import_failed', { defaultValue: 'Import failed' });
          throw new Error(importFailureFromBody(body, t, failed) ?? extractErrorMessageFromBody(body) ?? failed);
        }

        const data: PreviewResponse = await res.json();
        setPreview(data);
        setPreviewedMapping(mapping);
        if (!again) {
          const read = data.metadata?.column_mapping ?? {};
          setReadMapping(read);
          setColumnMapping(read);
          // Spreadsheet columns are what the user came to check, so show them open.
          setMappingExpanded(
            (data.metadata?.original_columns?.length ?? 0) > 0 ||
              data.errors.some((e) => e.code === 'header_not_recognised'),
          );
        }
        setStep('preview');
      } catch (err) {
        clearTimeout(timeoutId);
        const isTimeout = err instanceof DOMException && err.name === 'AbortError';
        setError(
          isTimeout
            ? t('boq.import_preview.parse_timeout', {
                defaultValue: 'Server did not respond within 90 seconds. The file may be too large.',
              })
            : err instanceof Error
              ? err.message
              : 'Unknown error',
        );
        setStep(again ? 'preview' : 'upload');
      } finally {
        setParsing(false);
      }
    },
    [boqId, t],
  );

  /* ── Step 3: Confirm import ─────────────────────────────────────── */

  const handleImport = useCallback(async (force = false, choices?: ReviewChoices) => {
    if (!file) return;
    // A spreadsheet that carries Position IDs is a round trip: show what it
    // would change first. Any failure here falls through to the import, which
    // reports the same problem in its own words.
    if (!choices && isSpreadsheetName(file.name)) {
      try {
        const found = await reviewMutation.mutateAsync(file);
        if (hasReviewableChanges(found)) {
          setReview(found);
          return;
        }
      } catch {
        /* the import below answers */
      }
    }
    setImporting(true);
    setJobProgress(null);
    setError(null);
    setAlreadyDone(null);

    const token = useAuthStore.getState().accessToken;
    const form = new FormData();
    form.append('file', file);
    if (previewedMapping) form.append('column_mapping', previewedMapping);
    if (choices) {
      for (const [key, value] of Object.entries(applyFields(choices))) form.append(key, value);
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 90_000);

    try {
      // A raw fetch gets no Accept-Language from the api client, and the
      // refusal it may bring back (a locked bill's 409) is worded by the
      // server, so name the UI language or it comes in the browser's.
      const lang = activeLanguageTag();
      const headers = {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(lang ? { 'Accept-Language': lang } : {}),
      };
      // In the background: the server answers at once with a job to follow,
      // and the same file posted again while that job runs gets the job back
      // instead of importing the bill a second time. A file imported before
      // is answered 409 and imports again only on ``force``. The 90 s limit
      // is for this answer.
      const query = force ? '?background=true&force=true' : '?background=true';
      const res = await fetch(`/api/v1/boq/boqs/${boqId}/import/auto/${query}`, {
        method: 'POST',
        headers,
        body: form,
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: res.statusText }));
        const done = alreadyImported(res.status, body);
        if (done) {
          setAlreadyDone(importFailureText(done, t, t('boq.import_failed', { defaultValue: 'Import failed' })));
          return;
        }
        const failed = t('boq.import_failed', { defaultValue: 'Import failed' });
        throw new Error(importFailureFromBody(body, t, failed) ?? extractErrorMessageFromBody(body) ?? failed);
      }

      const answer: unknown = await res.json();
      let body = answer;
      if (isImportJob(answer)) {
        const wait = new AbortController();
        jobWaitRef.current = wait;
        setJobProgress({ percent: answer.progress_percent, phase: null });
        body = await waitForImportJob({
          boqId,
          jobId: answer.job_id,
          headers,
          t,
          onProgress: setJobProgress,
          signal: wait.signal,
        });
      }

      const result = body as {
        imported?: number;
        created?: number;
        updated?: number;
        errors?: { item?: string; error: string }[];
        skipped?: number;
        source_format?: string;
        currency?: string;
        warnings?: ImportIssue[];
        quantity_warnings?: QuantityWarning[];
        fidelity?: FidelityReport | null;
      };
      const fidelityId = result.fidelity?.id ?? null;
      const fidelityAction =
        fidelityId && onFidelityReport && needsAttention(result.fidelity?.summary)
          ? {
              label: t('boq.fidelity.view_report', { defaultValue: 'View report' }),
              onClick: () => onFidelityReport(fidelityId),
            }
          : undefined;

      const imported = result.imported ?? ((result.created ?? 0) + (result.updated ?? 0));
      const warningLines = importWarningLines(result, t, fmtNumber);
      addToast({
        type: imported > 0 && warningLines.length === 0 ? 'success' : 'warning',
        title: t('boq.import_preview.import_success', {
          defaultValue: 'Imported {{count}} positions',
          count: imported,
        }),
        message: warningLines.length > 0 ? warningLines.join('\n') : undefined,
        action:
          fidelityAction ??
          (imported > 0 && onStructure
            ? { label: t('boq.structure_title', { defaultValue: 'Structure the bill' }), onClick: onStructure }
            : undefined),
      });

      onImported();
      onClose();
    } catch (err) {
      clearTimeout(timeoutId);
      if (err instanceof DOMException && err.name === 'AbortError' && jobWaitRef.current?.signal.aborted) {
        // The editor went away while the job ran; nothing to tell.
        return;
      }
      if (err instanceof ImportJobFailedError) {
        // Also as a toast: the dialog may have been closed while the job ran.
        addToast({
          type: 'error',
          title: t('boq.import_failed', { defaultValue: 'Import failed' }),
          message: err.message,
        });
      }
      const isTimeout = err instanceof DOMException && err.name === 'AbortError';
      setError(
        isTimeout
          ? t('boq.import_preview.import_timeout', {
              defaultValue: 'Server did not respond within 90 seconds.',
            })
          : err instanceof Error
            ? err.message
            : 'Unknown error',
      );
    } finally {
      setImporting(false);
      setJobProgress(null);
      jobWaitRef.current = null;
    }
  }, [file, boqId, addToast, t, onImported, onStructure, onClose, previewedMapping, reviewMutation]);

  const preloaded = useRef<File | null>(null);
  useEffect(() => {
    if (!open) {
      preloaded.current = null;
      return;
    }
    if (initialFile && preloaded.current !== initialFile) {
      preloaded.current = initialFile;
      void handleFile(initialFile);
    }
  }, [open, initialFile, handleFile]);

  /* ── Drag & drop handlers ───────────────────────────────────────── */

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(true);
  }, []);

  const onDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
  }, []);

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      setDragOver(false);
      const f = e.dataTransfer.files[0];
      if (f) handleFile(f);
    },
    [handleFile],
  );

  /* ── Render ─────────────────────────────────────────────────────── */

  const mappingPending = columnMappingField(readMapping, columnMapping) !== previewedMapping;

  if (!open) return null;

  const positions = preview?.positions ?? [];
  const visibleRows = positions.slice(0, MAX_PREVIEW_ROWS);
  const remaining = positions.length > MAX_PREVIEW_ROWS ? positions.length - MAX_PREVIEW_ROWS : 0;

  return (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/70 backdrop-blur-lg"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="relative w-full max-w-3xl mx-4 rounded-xl border border-border-light bg-surface-elevated shadow-xl overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* ── Header ────────────────────────────────────────────────── */}
        <div className="flex items-center justify-between px-5 py-3 border-b border-border-light">
          <h2 className="oe-card-title">
            {t('boq.import_preview.title', { defaultValue: 'Import preview' })}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('common.close', { defaultValue: 'Close' })}
            className="flex h-7 w-7 items-center justify-center rounded text-content-tertiary hover:bg-surface-secondary hover:text-content-primary"
          >
            <X size={16} />
          </button>
        </div>

        {/* ── Body ──────────────────────────────────────────────────── */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">

          {/* Step 1: Upload */}
          {step === 'upload' && !parsing && (
            <>
              <p className="text-xs text-content-secondary">
                {t('boq.import_preview.upload_hint', {
                  defaultValue: 'Choose a file to preview before importing into this BOQ.',
                })}
              </p>

              {/* Drop zone */}
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                onDragOver={onDragOver}
                onDragLeave={onDragLeave}
                onDrop={onDrop}
                className={`w-full rounded-xl border-2 border-dashed transition-colors py-10 flex flex-col items-center gap-3 text-content-secondary ${
                  dragOver
                    ? 'border-oe-blue bg-oe-blue/10'
                    : 'border-border-light hover:border-oe-blue hover:bg-oe-blue/5'
                }`}
              >
                <Download size={24} className="text-content-tertiary" />
                <span className="text-sm font-medium">
                  {t('boq.import_preview.drop_zone', { defaultValue: 'Drop file here or click to browse' })}
                </span>
                <span className="text-2xs text-content-tertiary">
                  {t('boq.import_preview.drop_hint', {
                    defaultValue: 'GAEB XML, Excel, PDF or CSV',
                  })}
                </span>
              </button>

              {/* Format badges */}
              <div className="flex items-center gap-2 flex-wrap">
                {SUPPORTED_FORMATS.map((fmt) => (
                  <span
                    key={fmt}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-surface-secondary text-2xs font-medium text-content-tertiary"
                  >
                    <FileSpreadsheet size={10} />
                    {fmt}
                  </span>
                ))}
              </div>

              <input
                ref={fileInputRef}
                type="file"
                accept=".xlsx,.xls,.csv,.pdf,.x81,.x83,.x84,.xml,.xpwe,.pwe,.dcf"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) handleFile(f);
                  e.target.value = '';
                }}
              />

              {error && (
                <div className="flex items-start gap-2 p-2 rounded-lg bg-semantic-error/10 text-semantic-error text-xs">
                  <AlertTriangle size={14} className="shrink-0 mt-0.5" />
                  <p>{error}</p>
                </div>
              )}
            </>
          )}

          {/* Parsing spinner */}
          {parsing && (
            <div className="py-10 flex flex-col items-center gap-3 text-content-tertiary">
              <Loader2 size={24} className="animate-spin" />
              <p className="text-xs">
                {t('boq.import_preview.parsing', { defaultValue: 'Parsing file...' })}
              </p>
              {file && fileFormat && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-oe-blue/10 text-oe-blue text-2xs font-medium">
                  {fileFormat}
                </span>
              )}
            </div>
          )}

          {/* Step 2: Preview */}
          {step === 'preview' && preview && (
            <>
              {/* File & format badge */}
              {file && (
                <div className="flex items-center gap-2 text-xs text-content-secondary">
                  <FileSpreadsheet size={14} className="text-content-tertiary" />
                  <span className="truncate">{file.name}</span>
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-oe-blue/10 text-oe-blue text-2xs font-medium">
                    {preview.source_format || fileFormat}
                  </span>
                </div>
              )}

              {/* Stats bar */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <StatCard
                  label={t('boq.import_preview.stats_positions', { defaultValue: 'Positions' })}
                  value={String(preview.total_positions)}
                />
                <StatCard
                  label={t('boq.import_preview.stats_sections', { defaultValue: 'Sections' })}
                  value={String(preview.total_sections)}
                />
                <StatCard
                  label={t('boq.import_preview.stats_currency', { defaultValue: 'Currency' })}
                  value={preview.currency || '-'}
                />
                <StatCard
                  label={t('boq.import_preview.stats_format', { defaultValue: 'Format' })}
                  value={preview.source_format || fileFormat}
                />
                {(preview.metadata?.measurement_rows ?? 0) > 0 && (
                  <StatCard
                    label={t('boq.import_preview.stats_measurement_rows', { defaultValue: 'Measurement rows' })}
                    value={String(preview.metadata?.measurement_rows)}
                  />
                )}
              </div>

              {/* Column mapping */}
              {preview.metadata?.original_columns && preview.metadata.original_columns.length > 0 && (
                <div className="rounded-lg border border-border-light overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setMappingExpanded((v) => !v)}
                    className="flex items-center gap-2 w-full px-3 py-2 text-xs font-medium text-content-secondary hover:bg-surface-secondary/30"
                  >
                    {mappingExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                    {t('boq.import_preview.column_mapping', {
                      defaultValue: 'Column mapping ({{mapped}} of {{total}} mapped)',
                      mapped: Object.values(columnMapping).filter(Boolean).length,
                      total: preview.metadata.original_columns.length,
                    })}
                  </button>
                  {mappingExpanded && (
                    <div className="px-3 pb-3 grid grid-cols-2 gap-2">
                      {preview.metadata.original_columns.map((col, idx) => (
                        <div key={idx} className="flex items-center gap-2">
                          <span className="text-2xs text-content-tertiary truncate w-28 shrink-0" title={col}>
                            {col || `Column ${idx + 1}`}
                          </span>
                          <select
                            className="flex-1 h-7 rounded border border-border-light bg-surface-primary px-2 text-2xs focus:outline-none focus:border-oe-blue"
                            value={columnMapping[String(idx)] ?? ''}
                            aria-label={col || `Column ${idx + 1}`}
                            onChange={(e) => {
                              const target = e.target.value;
                              setColumnMapping((m) => chooseColumn(readMapping, m, String(idx), target));
                            }}
                          >
                            {CANONICAL_FIELDS.map((f) => (
                              <option key={f.value} value={f.value}>
                                {f.value ? t(`boq.import_preview.field_${f.value}`, { defaultValue: f.label }) : t('boq.import_preview.field_skip', { defaultValue: 'Skip' })}
                              </option>
                            ))}
                          </select>
                        </div>
                      ))}
                    </div>
                  )}
                  {file && mappingPending && (
                    <div className="px-3 pb-3">
                      <button
                        type="button"
                        data-testid="import-preview-apply-mapping"
                        disabled={parsing}
                        onClick={() => handleFile(file, columnMappingField(readMapping, columnMapping), true)}
                        className="px-3 py-1 text-2xs font-medium rounded border border-oe-blue text-oe-blue hover:bg-oe-blue/10 disabled:opacity-50 flex items-center gap-1.5"
                      >
                        {parsing && <Loader2 size={10} className="animate-spin" />}
                        {t('boq.import_preview.apply_mapping', { defaultValue: 'Preview with this mapping' })}
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* What the bill will not take from the file */}
              {preview.fidelity && preview.fidelity.summary.total > 0 && (
                <div className="rounded-lg border border-border-light overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setFidelityExpanded((v) => !v)}
                    className="flex items-center gap-2 w-full px-3 py-2 text-xs text-content-primary font-medium"
                    data-testid="import-fidelity-toggle"
                  >
                    {fidelityExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                    <AlertTriangle size={12} />
                    {t('boq.fidelity.import_title', {
                      defaultValue: 'Not carried into the bill: {{errors}} critical, {{warnings}} warnings, {{notes}} notes',
                      errors: preview.fidelity.summary.by_severity.error ?? 0,
                      warnings: preview.fidelity.summary.by_severity.warning ?? 0,
                      notes: preview.fidelity.summary.by_severity.info ?? 0,
                    })}
                  </button>
                  {fidelityExpanded && (
                    <div className="px-3 pb-3">
                      <FidelityReportView report={preview.fidelity} initialRows={50} />
                    </div>
                  )}
                </div>
              )}

              {/* Warnings */}
              {preview.warnings.length > 0 && (
                <div className="rounded-lg border border-semantic-warning/30 bg-semantic-warning-bg overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setWarningsExpanded((v) => !v)}
                    className="flex items-center gap-2 w-full px-3 py-2 text-xs text-semantic-warning font-medium"
                  >
                    {warningsExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                    <AlertTriangle size={12} />
                    {t('boq.import_preview.warnings_title', {
                      defaultValue: '{{count}} warning(s)',
                      count: preview.warnings.length,
                    })}
                  </button>
                  {warningsExpanded && (
                    <div className="px-3 pb-2 space-y-1">
                      {preview.warnings.map((w, i) => (
                        <p key={i} className="text-2xs text-semantic-warning">
                          {importIssueText(w, t, fmtNumber)}
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Errors */}
              {preview.errors.length > 0 && (
                <div className="rounded-lg border border-semantic-error/30 bg-semantic-error-bg overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setErrorsExpanded((v) => !v)}
                    className="flex items-center gap-2 w-full px-3 py-2 text-xs text-semantic-error font-medium"
                  >
                    {errorsExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                    <AlertTriangle size={12} />
                    {t('boq.import_preview.errors_title', {
                      defaultValue: '{{count}} error(s)',
                      count: preview.errors.length,
                    })}
                  </button>
                  {errorsExpanded && (
                    <div className="px-3 pb-2 space-y-1">
                      {preview.errors.map((e, i) => (
                        <p key={i} className="text-2xs text-semantic-error">
                          {importIssueText(e, t, fmtNumber)}
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Skipped */}
              {preview.skipped > 0 && (
                <p className="text-2xs text-content-tertiary">
                  {t('boq.import_preview.skipped_count', {
                    defaultValue: '{{count}} row(s) skipped (empty or unreadable)',
                    count: preview.skipped,
                  })}
                </p>
              )}

              {/* Preview table */}
              <div className="rounded-lg border border-border-light overflow-hidden">
                <div className="overflow-x-auto max-h-[40vh]">
                  <table className="oe-table-compact w-full">
                    <thead className="sticky top-0">
                      <tr>
                        <th>
                          {t('boq.import_preview.col_ordinal', { defaultValue: 'Pos. / Code' })}
                        </th>
                        <th>
                          {t('boq.import_preview.col_description', { defaultValue: 'Description' })}
                        </th>
                        <th>
                          {t('boq.import_preview.col_unit', { defaultValue: 'Unit' })}
                        </th>
                        <th className="text-right">
                          {t('boq.import_preview.col_quantity', { defaultValue: 'Qty' })}
                        </th>
                        <th className="text-right">
                          {t('boq.import_preview.col_unit_rate', { defaultValue: 'Unit Rate' })}
                        </th>
                        <th className="text-right">
                          {t('boq.import_preview.col_total', { defaultValue: 'Total' })}
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleRows.map((pos, i) => (
                        <tr
                          key={i}
                          className={
                            pos.is_section
                              ? 'bg-surface-secondary/60'
                              : ''
                          }
                        >
                          <td className={`px-3 py-1.5 whitespace-nowrap ${pos.is_section ? 'font-semibold text-content-primary' : 'text-content-secondary'}`}>
                            {pos.ordinal || pos.code || ''}
                          </td>
                          <td className={`px-3 py-1.5 max-w-xs truncate ${pos.is_section ? 'font-semibold text-content-primary' : 'text-content-primary'}`}>
                            {pos.description}
                          </td>
                          <td className="text-content-secondary whitespace-nowrap">
                            {pos.is_section ? '' : pos.unit}
                          </td>
                          <td className="text-right text-content-secondary tabular-nums whitespace-nowrap">
                            {pos.is_section ? '' : fmtNumber(pos.quantity)}
                          </td>
                          <td className="text-right text-content-secondary tabular-nums whitespace-nowrap">
                            {pos.is_section ? '' : fmtNumber(pos.unit_rate)}
                          </td>
                          <td className="text-right tabular-nums whitespace-nowrap font-medium">
                            {pos.is_section ? '' : fmtNumber(pos.total)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {remaining > 0 && (
                  <div className="px-3 py-2 border-t border-border-light text-2xs text-content-tertiary text-center">
                    {t('boq.import_preview.truncated', {
                      defaultValue: '... and {{count}} more position(s)',
                      count: remaining,
                    })}
                  </div>
                )}
              </div>
            </>
          )}

          {/* Step 3: Confirm */}
          {step === 'confirm' && preview && (
            <div className="space-y-4">
              <p className="text-sm text-content-primary">
                {t('boq.import_preview.confirm_positions', {
                  defaultValue: 'Import {{positions}} positions in {{sections}} sections from {{format}} into "{{boq}}"?',
                  positions: Math.max(0, preview.total_positions - preview.total_sections),
                  sections: preview.total_sections,
                  format: preview.source_format || fileFormat,
                  boq: boqName || t('boq.import_preview.this_boq', { defaultValue: 'this bill' }),
                })}
                {preview.currency ? ` ${t('boq.import_preview.confirm_currency', { defaultValue: 'Currency: {{currency}}.', currency: preview.currency })}` : ''}
              </p>

              {preview.warnings.length > 0 && (
                <div className="flex items-start gap-2 p-3 rounded-lg bg-semantic-warning-bg border border-semantic-warning/30 text-xs text-semantic-warning">
                  <AlertTriangle size={14} className="shrink-0 mt-0.5" />
                  <p>
                    {t('boq.import_preview.confirm_warnings', {
                      defaultValue: '{{count}} warning(s) were detected during parsing. The import will proceed.',
                      count: preview.warnings.length,
                    })}
                  </p>
                </div>
              )}

              {importing && jobProgress && (
                <div className="space-y-1.5" role="status" aria-live="polite">
                  <div className="flex items-center gap-2 text-xs text-content-secondary">
                    <Loader2 size={12} className="animate-spin shrink-0" />
                    <span>{importProgressText(jobProgress, t)}</span>
                  </div>
                  <div className="h-1.5 rounded-full bg-surface-secondary overflow-hidden">
                    <div
                      className="h-full bg-oe-blue transition-all"
                      style={{ width: `${Math.max(0, Math.min(100, jobProgress.percent))}%` }}
                    />
                  </div>
                  <p className="text-2xs text-content-tertiary">
                    {t('boq.import_job_running_hint', {
                      defaultValue: 'Closing this window does not stop the import. Importing the same file again picks up this import instead of starting a second one.',
                    })}
                  </p>
                </div>
              )}

              {error && (
                <div className="flex items-start gap-2 p-2 rounded-lg bg-semantic-error/10 text-semantic-error text-xs">
                  <AlertTriangle size={14} className="shrink-0 mt-0.5" />
                  <p>{error}</p>
                </div>
              )}

              {alreadyDone && (
                <div
                  className="flex items-start gap-2 p-2 rounded-lg bg-semantic-warning/10 text-content-primary text-xs"
                  role="alert"
                >
                  <AlertTriangle size={14} className="shrink-0 mt-0.5 text-semantic-warning" />
                  <div className="space-y-2">
                    <p>{alreadyDone}</p>
                    <button
                      type="button"
                      onClick={() => handleImport(true)}
                      disabled={importing}
                      className="px-3 py-1 text-xs font-medium rounded-lg border border-border bg-surface-primary hover:bg-surface-secondary disabled:opacity-50 transition-colors"
                    >
                      {t('boq.import_again', { defaultValue: 'Import again' })}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* ── Footer ────────────────────────────────────────────────── */}
        <div className="px-5 py-3 border-t border-border-light flex items-center gap-2">
          {step === 'preview' && (
            <button
              type="button"
              onClick={() => { setStep('upload'); setPreview(null); setFile(null); setError(null); }}
              className="px-3 py-1.5 text-xs rounded-lg text-content-secondary hover:bg-surface-secondary transition-colors"
            >
              {t('boq.import_preview.back', { defaultValue: 'Back' })}
            </button>
          )}
          {step === 'confirm' && (
            <button
              type="button"
              onClick={() => setStep('preview')}
              className="px-3 py-1.5 text-xs rounded-lg text-content-secondary hover:bg-surface-secondary transition-colors"
            >
              {t('boq.import_preview.back', { defaultValue: 'Back' })}
            </button>
          )}
          <div className="flex-1" />
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 text-xs rounded-lg text-content-secondary hover:bg-surface-secondary transition-colors"
          >
            {t('boq.import_preview.cancel', { defaultValue: 'Cancel' })}
          </button>
          {step === 'preview' && preview && (
            <button
              type="button"
              onClick={() => setStep('confirm')}
              disabled={preview.total_positions === 0 || mappingPending || parsing}
              className="px-4 py-1.5 text-xs font-medium rounded-lg bg-oe-blue text-white hover:bg-oe-blue/90 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              {t('boq.import_preview.continue', { defaultValue: 'Continue' })}
            </button>
          )}
          {step === 'confirm' && (
            <button
              type="button"
              onClick={() => handleImport()}
              disabled={importing || reviewMutation.isPending}
              className="px-4 py-1.5 text-xs font-medium rounded-lg bg-oe-blue text-white hover:bg-oe-blue/90 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-1.5"
            >
              {(importing || reviewMutation.isPending) && <Loader2 size={12} className="animate-spin" />}
              {t('boq.import_preview.confirm_button', { defaultValue: 'Import' })}
            </button>
          )}
        </div>
        {review && (
          <ExcelReviewDialog
            open
            preview={review}
            applying={importing}
            onCancel={() => setReview(null)}
            onApply={(choices) => {
              setReview(null);
              void handleImport(false, choices);
            }}
          />
        )}
      </div>
    </div>
  );
}

/* ── Internal components ────────────────────────────────────────────── */

function StatCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border-light px-3 py-2">
      <div className="text-2xs uppercase tracking-wide text-content-tertiary">{label}</div>
      <div className="text-sm font-semibold text-content-primary tabular-nums">{value}</div>
    </div>
  );
}
