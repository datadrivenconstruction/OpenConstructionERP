// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useEffect, useRef, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useParams } from 'react-router-dom';
import { ChevronDown, X, FileSpreadsheet, FilePlus2, FileUp, Download } from 'lucide-react';
import { Button, Input } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { fetchProjectList } from '@/shared/lib/projectList';
import { boqApi } from './api';
import { importFailureFromBody } from './importFailureText';
import { ImportJobFailedError, isImportJob, waitForImportJob } from './importJob';
import { useDismiss } from '@/shared/hooks/useDismiss';
import { ImportPreviewDialog } from './ImportPreviewDialog';
import { TradeTemplateDialog } from './TradeTemplateDialog';

interface Project {
  id: string;
  name: string;
  country?: string | null;
}

interface CreateBOQModalProps {
  open: boolean;
  onClose: () => void;
  defaultProjectId?: string;
}

type StartMode = 'empty' | 'import';

/**
 * Accepted import containers in the New BOQ window, grouped by the standard /
 * country they come from. Everything here is dispatched to the backend
 * `/import/auto/` endpoint, which sniffs the file and routes it to the matching
 * native parser (GAEB / FIEBDC-3 / XPWE / Excel) or, for drawings and scans, to the
 * AI takeoff path. The `accept` string is derived from this list so the two can
 * never drift.
 */
const IMPORT_STANDARDS: { regionKey: string; region: string; standard: string; standardKey?: string; exts: string[] }[] = [
  { regionKey: 'boq.import_region_dach', region: 'Germany / Austria / Switzerland', standard: 'GAEB DA XML 3.3 (X81 / X83 / X84 / X86)', exts: ['.x81', '.x83', '.x84', '.x86', '.xml'] },
  { regionKey: 'boq.import_region_es', region: 'Spain / Latin America', standard: 'FIEBDC-3 (BC3)', exts: ['.bc3'] },
  { regionKey: 'boq.import_region_it', region: 'Italy (computo metrico)', standard: 'XPWE / PWE', exts: ['.xpwe', '.pwe', '.dcf'] },
  { regionKey: 'boq.import_region_universal', region: 'United Kingdom / United States / universal', standard: 'Excel or CSV (NRM / MasterFormat / custom columns)', standardKey: 'boq.import_standard_spreadsheet', exts: ['.xlsx', '.xls', '.csv'] },
  { regionKey: 'boq.import_region_ai', region: 'Drawings and scans (AI takeoff)', standard: 'PDF, IFC, DWG, RVT, images', standardKey: 'boq.import_standard_drawings', exts: ['.pdf', '.ifc', '.dwg', '.rvt', '.jpg', '.jpeg', '.png', '.tiff'] },
];

const IMPORT_ACCEPT = Array.from(new Set(IMPORT_STANDARDS.flatMap((s) => s.exts))).join(',');

/**
 * The shapes the server reads a price base or a tax date in: a day, a month, a
 * quarter or a year (`app.modules.boq.base_date`). Mirrored here only so the
 * form can say what is wrong before the round trip; the server stays the judge.
 */
const DATE_SHAPE = /^\d{4}(-\d{2}(-\d{2})?|-[Qq][1-4])?$/;

const isReadableDate = (value: string): boolean => {
  if (value === '') return true;
  if (!DATE_SHAPE.test(value)) return false;
  const year = Number(value.slice(0, 4));
  if (year < 1) return false;
  if (value.length === 4 || /-[Qq]/.test(value)) return true;
  const month = Number(value.slice(5, 7));
  if (month < 1 || month > 12) return false;
  if (value.length === 7) return true;
  const day = Number(value.slice(8, 10));
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day >= 1 && day <= days[month - 1]!;
};

/** The import answered with a reason we can show: refused, or read nothing. */
class ImportFailure extends Error {}

/** The current quarter as the base date shape ``YYYY-Qn``, the hint for a new bill. */
export function currentQuarter(now: Date = new Date()): string {
  return `${now.getFullYear()}-Q${Math.floor(now.getMonth() / 3) + 1}`;
}

export function CreateBOQModal({ open, onClose, defaultProjectId }: CreateBOQModalProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);

  // A caller that names no project gets the one in the top-bar switcher, the
  // project the reader is working in, rather than an empty picker.
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const initialProjectId = defaultProjectId || activeProjectId || '';
  const [selectedProjectId, setSelectedProjectId] = useState(initialProjectId);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  // Blank tax date means "same as the price base": the server stores null
  // and taxes the bill on its base date, so a later change to the base date
  // still moves the tax date of a bill that never chose its own.
  const [baseDate, setBaseDate] = useState('');
  const [taxDate, setTaxDate] = useState('');
  const [startMode, setStartMode] = useState<StartMode>('empty');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // A spreadsheet is previewed with its column mapping in the editor's import
  // dialog; the new bill exists only to receive it and goes away if the user
  // backs out.
  const [mappingFor, setMappingFor] = useState<{ boqId: string; file: File } | null>(null);
  const mappingImported = useRef(false);
  const [tradeOpen, setTradeOpen] = useState(false);

  const { data: projects } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  // Sync default project when modal opens or defaultProjectId changes
  useEffect(() => {
    if (open) {
      setSelectedProjectId(initialProjectId);
      setName('');
      setDescription('');
      setBaseDate('');
      setTaxDate('');
      setStartMode('empty');
      setFile(null);
      setBusy(false);
      setError(null);
      setTouched(false);
    }
  }, [open, initialProjectId]);

  const stripExt = (filename: string): string => filename.replace(/\.[^./\\]+$/, '');

  // When importing, a missing name defaults to the file name so the user
  // does not have to type one just to get going.
  const effectiveName =
    name.trim() || (startMode === 'import' && file ? stripExt(file.name) : '');

  const projectError =
    touched && !selectedProjectId
      ? t('validation.required', { defaultValue: 'This field is required' })
      : undefined;
  const nameError =
    touched && !effectiveName
      ? t('validation.required', { defaultValue: 'This field is required' })
      : undefined;
  const fileError =
    touched && startMode === 'import' && !file
      ? t('boq.import_needs_file', { defaultValue: 'Choose a file to import, or switch to an empty BOQ.' })
      : undefined;
  const dateShapeError = t('boq.date_shape_error', {
    defaultValue: 'Use a day, a month, a quarter or a year: 2026-03-15, 2026-03, 2026-Q1 or 2026',
  });
  const baseDateError = isReadableDate(baseDate.trim()) ? undefined : dateShapeError;
  const taxDateError = isReadableDate(taxDate.trim()) ? undefined : dateShapeError;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError(null);
    setTouched(true);

    if (!selectedProjectId || !effectiveName) return;
    if (startMode === 'import' && !file) return;
    if (baseDateError || taxDateError) return;

    setBusy(true);
    try {
      const boq = await boqApi.create({
        project_id: selectedProjectId,
        name: effectiveName,
        description,
        base_date: baseDate.trim() || null,
        tax_date: taxDate.trim() || null,
      });

      if (startMode === 'import' && file && /\.(xlsx|xls|csv)$/i.test(file.name)) {
        mappingImported.current = false;
        setMappingFor({ boqId: boq.id, file });
        return;
      }

      if (startMode === 'import' && file) {
        addToast({
          type: 'info',
          title: t('boq.import_started', { defaultValue: 'Importing {{name}}…', name: file.name }),
          message: t('boq.import_started_hint', {
            defaultValue: 'Large files (PDF / CAD / 1000+ rows) may take up to 60 seconds.',
          }),
        });

        const token = useAuthStore.getState().accessToken;
        const form = new FormData();
        form.append('file', file);

        // The auto dispatcher sniffs the file and routes it to the native
        // GAEB / FIEBDC-3 / Excel parser, or to the AI path for drawings, so
        // every supported country standard lands on a real parser rather than
        // a generic guess. 90s ceiling so a hung upload cannot freeze the UI.
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 90_000);
        try {
          const res = await fetch(`/api/v1/boq/boqs/${boq.id}/import/auto/`, {
            method: 'POST',
            headers: token ? { Authorization: `Bearer ${token}` } : {},
            body: form,
            signal: controller.signal,
          });
          clearTimeout(timeoutId);
          if (!res.ok) {
            const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
            const failed = t('boq.import_failed', { defaultValue: 'Import failed' });
            throw new ImportFailure(
              importFailureFromBody(body, t, failed) ?? (typeof body.detail === 'string' ? body.detail : failed),
            );
          }
          // A large file is imported in the background: the POST answers with
          // a job, and the counts arrive only once the job is done. Reading the
          // job itself as the result made a file with no items look like a
          // finished import.
          let answer: unknown = await res.json();
          if (isImportJob(answer)) {
            answer = await waitForImportJob({
              boqId: boq.id,
              jobId: answer.job_id,
              headers: token ? { Authorization: `Bearer ${token}` } : {},
              t,
            });
          }
          const result = answer as {
            imported: number;
            skipped?: number;
            total_items?: number;
            errors?: unknown[];
            source_format?: string;
            format_id?: string;
            currency?: string;
          };
          const denominator = result.total_items ?? result.imported + (result.skipped ?? 0);
          const fmtLabel = result.source_format ? ` (${result.source_format}${result.currency ? `, ${result.currency}` : ''})` : '';
          const errCount = Array.isArray(result.errors) ? result.errors.length : 0;
          if (!(typeof result.imported === 'number' && result.imported > 0)) {
            // Nothing landed, so the BOQ we just made would be an empty orphan.
            throw new ImportFailure(
              t('boq.import_nothing_read', {
                defaultValue: 'No positions could be read from {{name}}. Check the file and try again.',
                name: file.name,
              }),
            );
          }
          addToast({
            type: 'success',
            title: t('boq.import_done', {
              defaultValue: 'Imported {{n}} of {{total}} positions{{label}}',
              n: result.imported,
              total: denominator,
              label: fmtLabel,
            }),
            message: errCount > 0 ? t('boq.import_errors', { defaultValue: '{{n}} row(s) could not be read', n: errCount }) : undefined,
          });
        } catch (importErr) {
          clearTimeout(timeoutId);
          const isTimeout = importErr instanceof DOMException && importErr.name === 'AbortError';
          const reason = isTimeout
            ? t('boq.import_timeout', { defaultValue: 'Server did not respond within 90 seconds. Try a smaller file.' })
            : importErr instanceof ImportFailure || importErr instanceof ImportJobFailedError
              ? importErr.message
              : t('boq.import_failed', { defaultValue: 'Import failed' });
          // The BOQ only existed to receive this import. Remove it so a failed
          // import leaves no empty estimate behind, and keep the window open
          // with the file selected so the user can fix it and retry.
          const removed = await boqApi.deleteBoq(boq.id).then(
            () => true,
            () => false,
          );
          if (removed) {
            queryClient.invalidateQueries({ queryKey: ['boqs', selectedProjectId] });
            queryClient.invalidateQueries({ queryKey: ['all-boqs'] });
            setError(reason);
            return;
          }
          // Could not remove it (for example no delete permission): fall back
          // to opening the empty BOQ so the user can retry the import there.
          addToast({
            type: 'error',
            title: t('boq.import_failed', { defaultValue: 'Import failed' }),
            message: reason,
          });
        }
      } else {
        addToast({ type: 'success', title: t('toasts.boq_created', { defaultValue: 'Bill of Quantities created successfully' }) });
      }

      queryClient.invalidateQueries({ queryKey: ['boqs', selectedProjectId] });
      queryClient.invalidateQueries({ queryKey: ['all-boqs'] });
      onClose();
      navigate(`/boq/${boq.id}`);
    } catch (createErr) {
      setError(createErr instanceof Error ? createErr.message : t('toasts.boq_create_failed', { defaultValue: 'Failed to create Bill of Quantities' }));
    } finally {
      setBusy(false);
    }
  };

  const dismiss = useDismiss({ onClose, busy, enabled: open && !mappingFor });
  if (!open) return null;

  const mappingImportDone = () => {
    mappingImported.current = true;
    queryClient.invalidateQueries({ queryKey: ['boqs', selectedProjectId] });
    queryClient.invalidateQueries({ queryKey: ['all-boqs'] });
    const id = mappingFor?.boqId;
    setMappingFor(null);
    onClose();
    if (id) navigate(`/boq/${id}`);
  };

  const mappingDialogClosed = async () => {
    if (mappingImported.current || !mappingFor) return;
    // Backed out before importing: remove the bill made for it, keep the form.
    const { boqId } = mappingFor;
    setMappingFor(null);
    await boqApi.deleteBoq(boqId).catch(() => undefined);
    queryClient.invalidateQueries({ queryKey: ['boqs', selectedProjectId] });
    queryClient.invalidateQueries({ queryKey: ['all-boqs'] });
  };

  const submitLabel =
    startMode === 'import'
      ? t('boq.create_and_import', { defaultValue: 'Create and import' })
      : t('boq.create_boq', { defaultValue: 'Create BOQ' });

  if (mappingFor) {
    return (
      <ImportPreviewDialog
        open
        onClose={mappingDialogClosed}
        boqId={mappingFor.boqId}
        initialFile={mappingFor.file}
        onImported={mappingImportDone}
      />
    );
  }

  return (
    <div {...dismiss} className="fixed inset-0 z-modal flex items-center justify-center">
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/70 backdrop-blur-lg animate-fade-in" onClick={busy ? undefined : onClose} />

      {/* Modal */}
      <div className="relative w-full max-w-lg mx-4 rounded-2xl bg-surface-elevated border border-border-light shadow-2xl animate-fade-in max-h-[90vh] overflow-y-auto overscroll-contain">
        {/* Header */}
        <div className="flex items-center justify-between px-6 pt-6 pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-oe-blue/10">
              <FileSpreadsheet size={20} className="text-oe-blue" />
            </div>
            <div>
              <h2 className="oe-section-title">
                {t('projects.new_boq', { defaultValue: 'New BOQ' })}
              </h2>
              <p className="text-xs text-content-tertiary">
                {t('boq.create_subtitle', { defaultValue: 'Create a new bill of quantities' })}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={busy}
            aria-label={t('common.close', { defaultValue: 'Close' })}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary hover:text-content-primary hover:bg-surface-secondary transition-colors disabled:opacity-50"
          >
            <X size={20} />
          </button>
        </div>

        {/* Body */}
        <form onSubmit={handleSubmit} className="px-6 pb-6 space-y-4">
          {/* Project selector */}
          <div>
            <label className="oe-label">
              {t('common.project')}
              <span aria-hidden="true" className="ml-1 text-semantic-error">*</span>
            </label>
            <div className="relative">
              <select
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
                className={`w-full h-10 appearance-none rounded-lg border px-3 pr-9 text-sm text-content-primary bg-surface-primary focus:outline-none focus:ring-2 focus:border-transparent transition-all duration-fast ease-oe ${
                  projectError
                    ? 'border-semantic-error focus:ring-semantic-error/30'
                    : 'border-border focus:ring-oe-blue hover:border-content-tertiary'
                }`}
                required aria-required="true"
                aria-invalid={Boolean(projectError)}
              >
                <option value="" disabled>
                  {t('boq.select_project', { defaultValue: 'Select Project' })}
                </option>
                {projects?.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              <ChevronDown size={14} className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-content-tertiary" />
            </div>
            {projectError && (
              <p className="mt-1 text-xs text-semantic-error" role="alert">{projectError}</p>
            )}
          </div>

          {/* Start mode: empty vs import */}
          <div>
            <label className="oe-label">
              {t('boq.start_from', { defaultValue: 'Start from' })}
            </label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setStartMode('empty')}
                className={`flex items-center gap-2 rounded-lg border px-3 py-2.5 text-sm transition-colors ${
                  startMode === 'empty'
                    ? 'border-oe-blue bg-oe-blue/5 text-content-primary'
                    : 'border-border text-content-secondary hover:border-content-tertiary'
                }`}
                aria-pressed={startMode === 'empty'}
              >
                <FilePlus2 size={16} className={startMode === 'empty' ? 'text-oe-blue' : 'text-content-tertiary'} />
                {t('boq.start_empty', { defaultValue: 'Empty BOQ' })}
              </button>
              <button
                type="button"
                onClick={() => setStartMode('import')}
                className={`flex items-center gap-2 rounded-lg border px-3 py-2.5 text-sm transition-colors ${
                  startMode === 'import'
                    ? 'border-oe-blue bg-oe-blue/5 text-content-primary'
                    : 'border-border text-content-secondary hover:border-content-tertiary'
                }`}
                aria-pressed={startMode === 'import'}
                data-testid="create-boq-import-mode"
              >
                <Download size={16} className={startMode === 'import' ? 'text-oe-blue' : 'text-content-tertiary'} />
                {t('boq.start_import', { defaultValue: 'Import a file' })}
              </button>
            </div>
          </div>

          {/* Import file picker + supported standards */}
          {startMode === 'import' && (
            <div className="space-y-3">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className={`flex w-full items-center gap-3 rounded-lg border border-dashed px-3 py-3 text-left text-sm transition-colors ${
                  fileError
                    ? 'border-semantic-error'
                    : 'border-border hover:border-oe-blue hover:bg-oe-blue/5'
                }`}
                data-testid="create-boq-file-picker"
              >
                <FileUp size={20} className="shrink-0 text-content-tertiary" />
                {file ? (
                  <span className="truncate text-content-primary">{file.name}</span>
                ) : (
                  <span className="text-content-tertiary">
                    {t('boq.import_choose_file', { defaultValue: 'Choose a file to import' })}
                  </span>
                )}
              </button>
              {fileError && (
                <p className="text-xs text-semantic-error" role="alert">{fileError}</p>
              )}
              <input
                ref={fileInputRef}
                type="file"
                accept={IMPORT_ACCEPT}
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0] ?? null;
                  setFile(f);
                  if (f && !name.trim()) setName(stripExt(f.name));
                  e.target.value = '';
                }}
                aria-label={t('boq.import_choose_file', { defaultValue: 'Choose a file to import' })}
              />

              <div className="rounded-lg bg-surface-secondary/60 px-3 py-2.5">
                <p className="text-xs font-medium text-content-secondary mb-1.5">
                  {t('boq.import_supported', { defaultValue: 'Supported standards' })}
                </p>
                <ul className="space-y-1">
                  {IMPORT_STANDARDS.map((s) => (
                    <li key={s.standard} className="flex flex-col text-xs leading-tight">
                      <span className="text-content-primary">{s.standardKey ? t(s.standardKey, { defaultValue: s.standard }) : s.standard}</span>
                      <span className="text-content-tertiary">{t(s.regionKey, { defaultValue: s.region })}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          {/* Name */}
          <Input
            label={t('boq.name_label', { defaultValue: 'BOQ Name' })}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('boq.name_placeholder', {
              defaultValue: 'e.g. Main Building - Structural Works',
            })}
            required={startMode === 'empty'}
            aria-required={startMode === 'empty'}
            error={nameError}
            autoFocus
          />

          {/* Description */}
          <div>
            <label className="oe-label">
              {t('common.description')}
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={t('boq.scope_placeholder', { defaultValue: 'Scope of this BOQ...' })}
              rows={2}
              className="oe-textarea-lg w-full resize-none"
            />
          </div>

          {/* Price base date and tax date. Two days, not one: a bill priced at
              last year's rates for works carried out this year is taxed at
              this year's rate. Blank tax date follows the price base. */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 sm:items-start">
            <Input
              label={t('boq.base_date_label', { defaultValue: 'Price base date' })}
              value={baseDate}
              onChange={(e) => setBaseDate(e.target.value)}
              placeholder={currentQuarter()}
              maxLength={20}
              error={baseDateError}
              data-testid="create-boq-base-date"
            />
            <Input
              label={t('boq.tax_date_label', { defaultValue: 'Tax date' })}
              value={taxDate}
              onChange={(e) => setTaxDate(e.target.value)}
              placeholder={baseDate.trim() || t('boq.tax_date_placeholder', { defaultValue: 'Same as price base date' })}
              maxLength={20}
              error={taxDateError}
              hint={t('boq.tax_date_hint', {
                defaultValue: 'VAT is charged at the rate in force on this date. Leave it empty to use the price base date.',
              })}
              data-testid="create-boq-tax-date"
            />
          </div>

          {/* Error */}
          {error && (
            <div className="rounded-lg bg-semantic-error-bg px-3 py-2 text-sm text-semantic-error">
              {error}
            </div>
          )}

          {/* Actions */}
          {/* Pinned: with the import panel open the form is taller than a
              768px window and the submit row sat below the fold. */}
          <div
            data-testid="create-boq-actions"
            className="sticky bottom-0 -mx-6 -mb-6 flex items-center justify-end gap-3 border-t border-border-light bg-surface-elevated px-6 pb-6 pt-3"
          >
            <Button
              variant="ghost"
              type="button"
              className="mr-auto"
              disabled={busy || !selectedProjectId}
              onClick={() => setTradeOpen(true)}
            >
              {t('boq.tools.trade_title', { defaultValue: 'Start from a trade template' })}
            </Button>
            <Button variant="secondary" type="button" onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </Button>
            <Button variant="primary" type="submit" loading={busy}>
              {submitLabel}
            </Button>
          </div>
        </form>
      </div>
      {tradeOpen && (
        <TradeTemplateDialog
          projectId={selectedProjectId}
          country={projects?.find((p) => p.id === selectedProjectId)?.country ?? null}
          onClose={() => setTradeOpen(false)}
        />
      )}
    </div>
  );
}

// Route compat — redirects to /boq and opens modal
export function CreateBOQPage() {
  const navigate = useNavigate();
  const { projectId } = useParams<{ projectId: string }>();

  useEffect(() => {
    navigate('/boq', { state: { openCreateModal: true, projectId }, replace: true });
  }, [navigate, projectId]);

  return null;
}
