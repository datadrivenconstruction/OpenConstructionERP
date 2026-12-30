// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useCallback, useRef, useMemo, useEffect, useId, lazy, Suspense } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams, useNavigate, Link } from 'react-router-dom';
import { useQuery, useMutation } from '@tanstack/react-query';
import clsx from 'clsx';
import {
  FileSearch,
  Upload,
  FileUp,
  FileText,
  Sparkles,
  Table2,
  Plus,
  CheckCircle2,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Loader2,
  X,
  Ruler,
  Box,
  Link2,
  ArrowLeft,
  ArrowRight,
  Pin,
  PinOff,
  GitCompare,
  FolderOpen,
  ListChecks,
  RotateCw,
  Scan,
} from 'lucide-react';

import { ProcessingBadge } from '@/shared/ui/ProcessingBadge';
import { Button, Card, Badge, Input, Skeleton, DismissibleInfo, IntroRichText, Breadcrumb, ModuleGuideButton, ProjectFilePicker, TabBar, tabIds, ErrorState, EmptyState, ConfirmDialog, type PickedProjectFile } from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { PageHeader } from '@/shared/ui/PageHeader';
import { TakeoffIoMenu } from './components/io/TakeoffIoMenu';
import { PDF_TAKEOFF_FORMATS } from '@/shared/lib/projectFileFormats';
import type { FileKind } from '@/features/file-manager/types';
import { PdfCompareDrawer } from './PdfCompareDrawer';
import { ScopePanel } from './components/ScopePanel';
import { ProjectFilesRail, type ProjectFileItem } from '@/shared/ui/ProjectFilesRail';
import { useOtherProjectDrawings } from './hooks/useOtherProjectDrawings';
import { takeoffGuide } from './takeoffGuide';
import { apiGet, apiPost } from '@/shared/lib/api';
import { fetchProjectList } from '@/shared/lib/projectList';
import { fmtList, formatFileSize } from '@/shared/lib/formatters';
import { isTauri } from '@/shared/lib/desktop';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { takeoffApi, type TakeoffDocumentResponse } from './api';
import { canonicalizeUnit } from './lib/units';
import { aiApi } from '@/features/ai/api';
import { hasLlmKey } from '@/features/ai-estimator/useAiReadiness';
import { compareNames } from '@/shared/lib/collator';
import { DesignOffer } from '@/modules/design/DesignOffer';

const TakeoffViewerModule = lazy(() => import('@/modules/pdf-takeoff/TakeoffViewerModule'));

/** The module's own file store, listed in the picker beside the project's
 *  documents area. Module scope, so a stable reference the picker can key its
 *  query on rather than a fresh array every render. */
const TAKEOFF_PICKER_KINDS: readonly FileKind[] = ['takeoff'];

/* ── Types ─────────────────────────────────────────────────────────────── */

interface Project {
  id: string;
  name: string;
  description: string;
  classification_standard: string;
}

interface BOQ {
  id: string;
  project_id: string;
  name: string;
  description: string;
  status: string;
}

interface ExtractedElement {
  id: string;
  category: string;
  description: string;
  quantity: number;
  unit: string;
  confidence: number;
  selected: boolean;
}

interface AnalysisResult {
  elements: ExtractedElement[];
  summary: {
    total_elements: number;
    categories: Record<string, { count: number; total_quantity: number; unit: string }>;
  };
  /** Drawing sheets Extract Tables could not read. */
  unread_pages?: number[];
}

interface UploadedDocument {
  id: string;
  filename: string;
  pages: number;
  size_bytes: number;
  uploaded_at: string;
  analysis: AnalysisResult | null;
  analyzing: boolean;
  extractingTables: boolean;
  uploadError?: string;
  uploading?: boolean;
  /** Server-side status; `needs_ocr` marks a scanned set with no text layer. */
  status?: string;
  /** Server stage while status is `processing`, and why a failed document failed. */
  stage?: string | null;
  processingStartedAt?: string | null;
  /** Parses ahead of this one while it waits on a one-parse-at-a-time server. */
  queueAhead?: number | null;
  errorCode?: string | null;
}

interface QuickMeasurement {
  description: string;
  value: string;
  unit: string;
}

type UnitOption =
  | 'm'
  | 'm2'
  | 'm3'
  | 'kg'
  | 'pcs'
  | 'lsum'
  | 't'
  | 'l'
  // US construction trade units (GitHub #320). A metric measurement links into
  // a position priced in one of these and is converted on link (GitHub #319).
  | 'ft'
  | 'ft2'
  | 'ft3'
  | 'yd'
  | 'cy'
  | 'bdft'
  | 'sq';

/* ── Constants ─────────────────────────────────────────────────────────── */

const UNIT_OPTIONS: UnitOption[] = [
  'm',
  'm2',
  'm3',
  'kg',
  'pcs',
  'lsum',
  't',
  'l',
  'ft',
  'ft2',
  'ft3',
  'yd',
  'cy',
  'bdft',
  'sq',
];

// The server decides: an administrator sets the upload limit and a 413 names it.
const MAX_FILE_SIZE_BYTES = Number.POSITIVE_INFINITY;

/* ── Helpers ───────────────────────────────────────────────────────────── */

// `formatFileSize` lives in `@/shared/lib/formatters` — same implementation,
// shared with the AI and Costs surfaces. Imported above.

function formatTimeAgo(isoDate: string, t: (key: string, fallback: string) => string): string {
  const diff = Date.now() - new Date(isoDate).getTime();
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return t('takeoff.just_now', 'Just now');
  if (minutes < 60) {
    return t('takeoff.minutes_ago', '{{count}} min ago').replace('{{count}}', String(minutes));
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return t('takeoff.hours_ago', '{{count}}h ago').replace('{{count}}', String(hours));
  }
  const days = Math.floor(hours / 24);
  return t('takeoff.days_ago', '{{count}}d ago').replace('{{count}}', String(days));
}

function getConfidenceVariant(confidence: number): 'success' | 'warning' | 'error' {
  if (confidence >= 0.8) return 'success';
  if (confidence >= 0.5) return 'warning';
  return 'error';
}

/* ── Sub-components ────────────────────────────────────────────────────── */

function SelectDropdown({
  label,
  value,
  onChange,
  options,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  placeholder: string;
}) {
  // Stable, label-derived id so axe can match the <label> to the <select>.
  const selectId = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label
        htmlFor={selectId}
        className="oe-label"
      >
        {label}
      </label>
      <select
        id={selectId}
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={clsx('oe-select w-full', !value ? 'text-content-tertiary' : 'text-content-primary')}
      >
        <option value="">{placeholder}</option>
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
    </div>
  );
}

function DropZone({
  onFilesSelected,
  disabled,
}: {
  onFilesSelected: (files: File[]) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setIsDragOver(false);
      if (disabled) return;

      const files = Array.from(e.dataTransfer.files).filter(
        (f) =>
          (f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf')) &&
          f.size <= MAX_FILE_SIZE_BYTES,
      );
      if (files.length > 0) {
        onFilesSelected(files);
      }
    },
    [disabled, onFilesSelected],
  );

  const handleClick = useCallback(() => {
    if (!disabled) {
      fileInputRef.current?.click();
    }
  }, [disabled]);

  const handleFileChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files || []).filter(
        (f) =>
          (f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf')) &&
          f.size <= MAX_FILE_SIZE_BYTES,
      );
      if (files.length > 0) {
        onFilesSelected(files);
      }
      // Reset so the same file can be selected again
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    },
    [onFilesSelected],
  );

  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={t('takeoff.upload_aria', { defaultValue: 'Upload PDF takeoff file' })}
      onClick={handleClick}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          handleClick();
        }
      }}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      data-testid="takeoff-dropzone"
      data-dragover={isDragOver || undefined}
      className={clsx(
        'group flex cursor-pointer flex-col items-center gap-3 rounded-xl border-2 border-dashed px-5 py-6 text-center transition-colors',
        'sm:flex-row sm:text-start',
        disabled && 'pointer-events-none opacity-40',
        isDragOver
          ? 'border-oe-blue bg-oe-blue-subtle'
          : 'border-border bg-surface-primary hover:border-oe-blue/60 hover:bg-surface-secondary/60',
      )}
    >
      <span
        className={clsx(
          'flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition-colors',
          isDragOver ? 'bg-oe-blue text-content-inverse' : 'bg-oe-blue-subtle text-oe-blue-text',
        )}
        aria-hidden
      >
        <FileUp size={20} strokeWidth={1.75} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-base font-semibold text-content-primary">
          {isDragOver
            ? t('takeoff.drop_release', { defaultValue: 'Release to upload' })
            : t('takeoff.drop_file_here', 'Drop your PDF here')}
        </span>
        <span className="mt-0.5 block text-sm text-content-tertiary">
          {t('takeoff.drop_hint', {
            defaultValue: 'Vector plans, sections and scans. Several files at once are fine.',
          })}
        </span>
      </span>
      <span className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-border bg-surface-primary px-3 text-sm font-medium text-content-primary transition-colors group-hover:border-oe-blue/60">
        <Upload size={16} aria-hidden />
        {t('takeoff.browse_files', { defaultValue: 'Browse files' })}
      </span>
      <input
        ref={fileInputRef}
        type="file"
        accept="application/pdf,.pdf"
        multiple
        onChange={handleFileChange}
        className="hidden"
        aria-label={t('takeoff.upload_pdf', 'Upload PDF')}
      />
    </div>
  );
}

function ElementRow({
  element,
  onToggleSelect,
}: {
  element: ExtractedElement;
  onToggleSelect: (id: string) => void;
}) {
  return (
    <div className="flex items-center gap-3 rounded-lg px-3 py-2 hover:bg-surface-secondary/50 transition-colors duration-fast">
      <input
        type="checkbox"
        checked={element.selected}
        onChange={() => onToggleSelect(element.id)}
        className="h-4 w-4 rounded border-border text-oe-blue focus:ring-oe-blue/30 cursor-pointer"
      />
      <div className="min-w-0 flex-1">
        <span className="text-sm text-content-primary">{element.description}</span>
      </div>
      <span className="text-sm font-medium tabular-nums text-content-primary">
        {element.quantity}
      </span>
      <Badge variant="neutral" size="sm">
        {element.unit}
      </Badge>
      <Badge variant={getConfidenceVariant(element.confidence)} size="sm">
        {Math.round(element.confidence * 100)}%
      </Badge>
    </div>
  );
}

function DocumentCard({
  doc,
  active,
  onAnalyze,
  onExtractTables,
  onRemove,
  onRetry,
  onToggleElement,
  onSelectAll,
  onDeselectAll,
  onAddToBOQ,
  onView,
  boqSelected,
  aiConnected,
}: {
  doc: UploadedDocument;
  active: boolean;
  onAnalyze: (id: string) => void;
  onExtractTables: (id: string) => void;
  onRemove: (id: string) => void;
  onRetry?: (id: string) => void;
  onToggleElement: (docId: string, elementId: string) => void;
  onSelectAll: (docId: string) => void;
  onDeselectAll: (docId: string) => void;
  onAddToBOQ: (docId: string) => void;
  onView: (docId: string) => void;
  boqSelected: boolean;
  aiConnected: boolean;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(true);

  const selectedCount = doc.analysis
    ? doc.analysis.elements.filter((el) => el.selected).length
    : 0;
  const totalCount = doc.analysis ? doc.analysis.elements.length : 0;

  const serverFailed = doc.status === 'error';
  const serverProcessing = doc.status === 'processing';
  const hasError = !!doc.uploadError || serverFailed;
  const isUploading = !!doc.uploading || serverProcessing;
  const needsOcr = doc.status === 'needs_ocr';
  const busy = doc.analyzing || doc.extractingTables;
  const ready = !isUploading && !hasError;

  return (
    <li
      className={clsx(
        'rounded-xl border bg-surface-primary transition-colors',
        hasError
          ? 'border-semantic-error/30'
          : active
            ? 'border-oe-blue/50'
            : 'border-border-light',
      )}
      data-testid="takeoff-document-row"
      data-state={hasError ? 'error' : isUploading ? 'uploading' : busy ? 'busy' : 'ready'}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
        <span
          className={clsx(
            'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg',
            hasError
              ? 'bg-semantic-error-bg text-semantic-error'
              : isUploading || busy
                ? 'bg-oe-blue-subtle text-oe-blue-text'
                : doc.analysis
                  ? 'bg-semantic-success-bg text-semantic-success'
                  : 'bg-surface-secondary text-content-tertiary',
          )}
          aria-hidden
        >
          {isUploading || busy ? (
            <Loader2 size={16} className="animate-spin" />
          ) : hasError ? (
            <AlertTriangle size={16} />
          ) : (
            <FileText size={16} />
          )}
        </span>
        <div className="min-w-0 flex-1 basis-40">
          <div className="flex min-w-0 items-center gap-2">
            <h3 className="truncate text-sm font-medium text-content-primary" title={doc.filename}>
              {doc.filename}
            </h3>
            {needsOcr && ready && (
              <Badge variant="warning" size="sm">
                {t('takeoff.needs_ocr_badge', { defaultValue: 'Scanned' })}
              </Badge>
            )}
            {doc.analysis && (
              <Badge variant="success" size="sm">
                {t('takeoff.found_elements', '{{count}} elements found').replace(
                  '{{count}}',
                  String(doc.analysis.summary.total_elements),
                )}
              </Badge>
            )}
          </div>
          <p
            className={clsx(
              'mt-0.5 truncate text-xs tabular-nums',
              hasError ? 'text-semantic-error' : 'text-content-tertiary',
            )}
            role={hasError || isUploading ? 'status' : undefined}
          >
            {serverFailed || serverProcessing
              ? null
              : hasError
              ? `${t('takeoff.upload_failed', 'Upload failed')}: ${doc.uploadError}`
              : isUploading
                ? t('takeoff.uploading_reading', { defaultValue: 'Uploading and reading pages...' })
                : doc.analyzing
                  ? t('takeoff.analyzing_document', 'Analyzing document with AI...')
                  : doc.extractingTables
                    ? t('takeoff.extracting', 'Extracting...')
                    : [
                        doc.pages > 0 ? `${doc.pages} ${t('takeoff.pages_short', { defaultValue: 'p' })}` : null,
                        doc.size_bytes > 0 ? formatFileSize(doc.size_bytes) : null,
                        formatTimeAgo(doc.uploaded_at, t),
                      ]
                        .filter(Boolean)
                        .join(' · ')}
          </p>
          {(serverFailed || serverProcessing) && (
            <div className="mt-1">
              <ProcessingBadge
                state={serverFailed ? 'error' : doc.stage === 'queued' ? 'queued' : 'processing'}
                stage={doc.stage}
                startedAt={doc.processingStartedAt}
                queueAhead={doc.queueAhead}
                errorCode={doc.errorCode}
                onRetry={serverFailed && onRetry ? () => onRetry(doc.id) : undefined}
              />
            </div>
          )}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {hasError && onRetry && (
            <Button
              variant="secondary"
              size="sm"
              icon={<RotateCw size={14} />}
              onClick={() => onRetry(doc.id)}
              data-testid="takeoff-retry-upload"
            >
              {t('common.retry', { defaultValue: 'Retry' })}
            </Button>
          )}
          {ready && (
            <>
              <Button
                variant="ghost"
                size="sm"
                icon={<Sparkles size={14} />}
                disabled={busy}
                onClick={() => onAnalyze(doc.id)}
                aria-label={t('takeoff.analyze_with_ai', 'Analyze with AI')}
                title={
                  aiConnected
                    ? t('takeoff.analyze_with_ai', 'Analyze with AI')
                    : t('takeoff.ai_not_connected_hint', { defaultValue: 'Analyze with AI needs an AI provider connected.' })
                }
              >
                <span className="hidden xl:inline">{t('takeoff.analyze_with_ai', 'Analyze with AI')}</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<Table2 size={14} />}
                disabled={busy}
                onClick={() => onExtractTables(doc.id)}
                aria-label={t('takeoff.extract_tables', 'Extract Tables')}
                title={t('takeoff.extract_tables', 'Extract Tables')}
              >
                <span className="hidden xl:inline">{t('takeoff.extract_tables', 'Extract Tables')}</span>
              </Button>
              <Button
                variant={active ? 'primary' : 'secondary'}
                size="sm"
                icon={<Ruler size={14} />}
                aria-label={t('takeoff.view_aria', {
                  defaultValue: 'View {{name}}',
                  name: doc.filename,
                })}
                onClick={() => onView(doc.id)}
              >
                {t('takeoff.measure', { defaultValue: 'Measure' })}
              </Button>
            </>
          )}
          <button
            type="button"
            onClick={() => onRemove(doc.id)}
            className="flex h-7 w-7 items-center justify-center rounded-lg text-content-tertiary transition-colors hover:bg-semantic-error-bg hover:text-semantic-error"
            title={t('common.delete', 'Delete')}
            aria-label={t('common.delete', 'Delete')}
          >
            <X size={14} />
          </button>
        </div>
      </div>

      {/* Upload and AI calls report no byte count, so the bar is indeterminate:
          it says "working", never a made-up percentage. */}
      {(isUploading || busy) && (
        <div className="mx-3 mb-2.5 h-1 overflow-hidden rounded-full bg-surface-secondary" aria-hidden>
          <div className="h-full w-1/3 animate-pulse rounded-full bg-oe-blue" />
        </div>
      )}

      {needsOcr && ready && !doc.analysis && (
        <p className="mx-3 mb-2.5 flex items-start gap-1.5 rounded-lg bg-semantic-warning-bg px-2.5 py-1.5 text-xs text-semantic-warning">
          <Scan size={14} className="mt-px shrink-0" aria-hidden />
          {t('takeoff.needs_ocr_hint', {
            defaultValue: 'No text layer found. You can still measure by hand; text search and AI reading need OCR first.',
          })}
        </p>
      )}

      {/* Analysis results */}
      {doc.analysis && (
        <div className="border-t border-border-light px-3 py-2.5 animate-fade-in">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="flex w-full items-center gap-2 text-left"
            aria-expanded={expanded}
          >
            <span className="text-content-tertiary">
              {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </span>
            <CheckCircle2 size={14} className="text-semantic-success" />
            <span className="text-sm font-medium text-content-primary">
              {t('takeoff.ai_analysis_results', 'AI Analysis Results')}
            </span>
            <span className="ml-auto text-xs tabular-nums text-content-tertiary">
              {selectedCount}/{totalCount} {t('takeoff.selected', 'selected')}
            </span>
          </button>

          {!!doc.analysis.unread_pages?.length && (
            <p role="status" className="mt-1.5 text-xs text-semantic-warning">
              {t('takeoff_schedules.pages_unread', {
                defaultValue:
                  'Tables were not read on these sheets, they are too heavy: {{pages}}. Export the schedule from your CAD program on a sheet of its own and upload that file.',
                pages: fmtList(doc.analysis.unread_pages.map(String)),
              })}
            </p>
          )}

          {expanded && (
            <div className="mt-2 space-y-2 animate-fade-in">
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(doc.analysis.summary.categories).map(([cat, info]) => (
                  <span key={cat} className="inline-flex items-center gap-1 rounded-full bg-surface-secondary px-2 py-0.5 text-xs text-content-secondary">
                    <span className="font-medium text-content-primary">{info.count}</span> {cat}
                    <span className="tabular-nums text-content-tertiary">
                      ({t('takeoff.total_quantity', 'total')}: {info.total_quantity} {info.unit})
                    </span>
                  </span>
                ))}
              </div>
              <div className="flex items-center justify-end gap-2 px-1">
                <button type="button" onClick={() => onSelectAll(doc.id)} className="text-xs font-medium text-oe-blue-text hover:underline">
                  {t('takeoff.select_all', 'Select all')}
                </button>
                <span className="text-content-quaternary" aria-hidden>|</span>
                <button type="button" onClick={() => onDeselectAll(doc.id)} className="text-xs text-content-tertiary hover:text-content-secondary hover:underline">
                  {t('takeoff.deselect_all', 'Deselect all')}
                </button>
              </div>
              <div className="max-h-64 overflow-y-auto">
                {doc.analysis.elements.map((el) => (
                  <ElementRow
                    key={el.id}
                    element={el}
                    onToggleSelect={(elId) => onToggleElement(doc.id, elId)}
                  />
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-2 border-t border-border-light pt-2.5">
                <Button
                  variant="primary"
                  size="sm"
                  icon={<Plus size={14} />}
                  disabled={selectedCount === 0}
                  onClick={() => onAddToBOQ(doc.id)}
                >
                  {t('takeoff.add_selected_to_boq', 'Add {{count}} to BOQ').replace(
                    '{{count}}',
                    String(selectedCount),
                  )}
                </Button>
                {!boqSelected && (
                  <span className="flex items-center gap-1.5 text-xs font-medium text-semantic-warning">
                    <AlertTriangle size={14} className="shrink-0" />
                    {t('takeoff.select_boq_warning', 'Select a project & BOQ above to add items')}
                  </span>
                )}
                <span className="flex-1" />
                <a
                  href="/bim"
                  className="inline-flex h-7 items-center gap-1.5 rounded-lg px-2 text-xs text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary"
                >
                  <Box size={14} />
                  {t('takeoff.open_in_bim', 'Open in BIM Viewer')}
                </a>
                <a
                  href="/boq"
                  className="inline-flex h-7 items-center gap-1.5 rounded-lg px-2 text-xs text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary"
                >
                  <Link2 size={14} />
                  {t('takeoff.link_to_boq', 'Link to BOQ')}
                </a>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Analyzing skeleton */}
      {doc.analyzing && !doc.analysis && (
        <div className="space-y-2 border-t border-border-light px-3 py-2.5">
          <Skeleton height={14} className="w-3/4" rounded="md" />
          <Skeleton height={14} className="w-1/2" rounded="md" />
        </div>
      )}
    </li>
  );
}

function QuickMeasurementForm({
  onAdd,
  disabled,
}: {
  onAdd: (measurement: QuickMeasurement) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [description, setDescription] = useState('');
  const [value, setValue] = useState('');
  const [unit, setUnit] = useState<string>('m2');
  const unitSelectId = useId();

  const handleSubmit = useCallback(() => {
    if (!description.trim() || !value.trim()) return;
    onAdd({ description: description.trim(), value: value.trim(), unit });
    setDescription('');
    setValue('');
  }, [description, value, unit, onAdd]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        handleSubmit();
      }
    },
    [handleSubmit],
  );

  return (
    <div className="space-y-2">
      <Input
        label={t('takeoff.description', 'Description')}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={t('takeoff.description_placeholder', 'e.g., External wall area')}
        disabled={disabled}
      />
      <div className="flex items-end gap-2">
        <div className="min-w-0 flex-1">
          <Input
            label={t('takeoff.value', 'Value')}
            type="number"
            step="any"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="0.00"
            disabled={disabled}
          />
        </div>
        <div className="w-24 shrink-0">
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor={unitSelectId}
              className="oe-label"
            >
              {t('takeoff.unit', 'Unit')}
            </label>
            <select
              id={unitSelectId}
              aria-label={t('a11y.takeoff.unit_select', { defaultValue: 'Unit' })}
              value={unit}
              onChange={(e) => setUnit(e.target.value)}
              disabled={disabled}
              className={clsx('oe-select', disabled && 'opacity-40 cursor-not-allowed')}
            >
              {UNIT_OPTIONS.map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </select>
          </div>
        </div>
        <Button
          variant="primary"
          size="md"
          icon={<Plus size={16} />}
          disabled={disabled || !description.trim() || !value.trim()}
          onClick={handleSubmit}
        >
          {t('takeoff.add_to_boq', 'Add to BOQ')}
        </Button>
      </div>
    </div>
  );
}

/* ── Document Filmstrip ─────────────────────────────────────────────── */

type FilmstripSort = 'recent' | 'name' | 'size';

const PINNED_LS_KEY = 'oe-takeoff-pinned-docs';

function readPinned(): Set<string> {
  try {
    const raw = window.localStorage.getItem(PINNED_LS_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw) as string[];
    return new Set(Array.isArray(parsed) ? parsed : []);
  } catch {
    return new Set();
  }
}

function writePinned(ids: Set<string>): void {
  try {
    window.localStorage.setItem(PINNED_LS_KEY, JSON.stringify(Array.from(ids)));
  } catch {
    /* localStorage may be unavailable (private mode); silently ignore. */
  }
}

/** Document switcher for the measuring toolbar: the open drawing's name, and a
 *  popover listing every takeoff PDF of the project (pin, sort, delete, upload). */
function TakeoffDocSwitcher({
  documents,
  activeDocId,
  isLoading,
  onSelectDoc,
  onDeleteDoc,
  onUploadNew,
  onOpenProjectFiles,
}: {
  documents: UploadedDocument[];
  activeDocId: string | null;
  isLoading?: boolean;
  onSelectDoc: (id: string) => void;
  onDeleteDoc: (id: string) => void;
  onUploadNew: () => void;
  onOpenProjectFiles?: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [sortBy, setSortBy] = useState<FilmstripSort>('recent');
  const [pinned, setPinned] = useState<Set<string>>(() => readPinned());
  const rootRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  const togglePin = useCallback((id: string) => {
    setPinned((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      writePinned(next);
      return next;
    });
  }, []);

  const sortedDocs = useMemo(() => {
    const arr = [...documents];
    arr.sort((a, b) => {
      // Pinned docs always come first.
      const aPin = pinned.has(a.id) ? 1 : 0;
      const bPin = pinned.has(b.id) ? 1 : 0;
      if (aPin !== bPin) return bPin - aPin;
      if (sortBy === 'name') return compareNames(a.filename, b.filename);
      if (sortBy === 'size') return b.size_bytes - a.size_bytes;
      // 'recent' — newest uploaded_at first.
      const at = new Date(a.uploaded_at || 0).getTime();
      const bt = new Date(b.uploaded_at || 0).getTime();
      return bt - at;
    });
    return arr;
  }, [documents, sortBy, pinned]);

  const active = documents.find((d) => d.id === activeDocId) ?? null;

  return (
    <div ref={rootRef} className="relative shrink-0" data-testid="takeoff-doc-switcher">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        className="inline-flex h-8 max-w-[260px] items-center gap-2 rounded-lg px-2 text-sm transition-colors hover:bg-surface-secondary"
        title={active?.filename}
      >
        <FileText size={16} className="shrink-0 text-content-tertiary" aria-hidden />
        <span className="truncate font-medium text-content-primary">
          {active?.filename ?? t('takeoff.switcher_choose', { defaultValue: 'Choose a drawing' })}
        </span>
        {documents.length > 1 && (
          <span className="shrink-0 rounded-sm bg-surface-secondary px-1 text-2xs font-semibold tabular-nums text-content-secondary">
            {documents.length}
          </span>
        )}
        <ChevronDown size={14} className={clsx('shrink-0 text-content-tertiary transition-transform', open && 'rotate-180')} aria-hidden />
      </button>

      {open && (
        <div
          className="absolute left-0 top-full z-dropdown mt-1 w-80 overflow-hidden rounded-xl border border-border-light bg-surface-elevated shadow-md animate-fade-in"
        >
          <div className="flex items-center gap-2 border-b border-border-light px-3 py-2">
            <span className="oe-overline flex-1">
              {t('takeoff.documents_panel', { defaultValue: 'Documents' })}{' '}
              <span className="tabular-nums text-content-quaternary">{documents.length}</span>
            </span>
            {documents.length > 1 && (
              <label className="flex items-center gap-1 text-2xs text-content-tertiary">
                <span className="sr-only">
                  {t('takeoff.sort_by', { defaultValue: 'Sort by' })}
                </span>
                <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value as FilmstripSort)}
                  aria-label={t('takeoff.sort_by', { defaultValue: 'Sort by' })}
                  className="oe-select oe-input-sm"
                  data-testid="takeoff-filmstrip-sort"
                >
                  <option value="recent">
                    {t('takeoff.sort_recent', { defaultValue: 'Recent' })}
                  </option>
                  <option value="name">
                    {t('takeoff.sort_name', { defaultValue: 'Name' })}
                  </option>
                  <option value="size">
                    {t('takeoff.sort_size', { defaultValue: 'Size' })}
                  </option>
                </select>
              </label>
            )}
          </div>
          <ul id={listId} role="listbox" aria-label={t('takeoff.documents_panel', { defaultValue: 'Documents' })} className="max-h-72 overflow-y-auto p-1">
            {isLoading && documents.length === 0 ? (
              <li className="space-y-1.5 p-2" aria-hidden>
                <Skeleton height={28} className="w-full" rounded="md" />
                <Skeleton height={28} className="w-full" rounded="md" />
              </li>
            ) : documents.length === 0 ? (
              <li className="px-2 py-3 text-center text-xs text-content-tertiary">
                {t('takeoff.no_documents_filmstrip', { defaultValue: 'No documents uploaded yet' })}
              </li>
            ) : (
              sortedDocs.map((doc) => {
                const isActive = doc.id === activeDocId;
                const hasError = !!doc.uploadError;
                const isUploading = !!doc.uploading;
                const isPinned = pinned.has(doc.id);
                return (
                  <li key={doc.id} role="option" aria-selected={isActive} className="group relative">
                    <button
                      type="button"
                      onClick={() => {
                        onSelectDoc(doc.id);
                        setOpen(false);
                      }}
                      disabled={isUploading || hasError}
                      aria-label={t('takeoff.open_doc_aria', {
                        defaultValue: 'Open {{name}}',
                        name: doc.filename,
                      })}
                      className={clsx(
                        'flex w-full items-center gap-2.5 rounded-lg py-1.5 pl-2 pr-16 text-left transition-colors',
                        isActive ? 'bg-oe-blue-subtle' : 'hover:bg-surface-secondary',
                        (isUploading || hasError) && 'cursor-not-allowed opacity-60',
                      )}
                    >
                      {isUploading ? (
                        <Loader2 size={14} className="shrink-0 animate-spin text-oe-blue" />
                      ) : hasError ? (
                        <AlertTriangle size={14} className="shrink-0 text-semantic-error" />
                      ) : (
                        <FileText size={14} className={clsx('shrink-0', isActive ? 'text-oe-blue-text' : 'text-content-tertiary')} />
                      )}
                      <span className="min-w-0 flex-1">
                        <span className={clsx('block truncate text-sm', isActive ? 'font-medium text-oe-blue-text' : 'text-content-primary')}>
                          {doc.filename}
                        </span>
                        <span className="block truncate text-2xs tabular-nums text-content-tertiary">
                          {[
                            doc.pages > 0 ? `${doc.pages} ${t('takeoff.pages_short', { defaultValue: 'p' })}` : null,
                            doc.size_bytes > 0 ? formatFileSize(doc.size_bytes) : null,
                            doc.uploaded_at ? formatTimeAgo(doc.uploaded_at, t) : null,
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </span>
                    </button>
                    <span className="absolute right-1 top-1/2 flex -translate-y-1/2 items-center gap-0.5">
                      <button
                        type="button"
                        onClick={() => togglePin(doc.id)}
                        className={clsx(
                          'flex h-6 w-6 items-center justify-center rounded-sm transition-colors',
                          isPinned
                            ? 'text-oe-blue-text'
                            : 'text-content-quaternary opacity-0 hover:text-oe-blue-text focus-visible:opacity-100 group-hover:opacity-100',
                        )}
                        title={isPinned ? t('takeoff.unpin', { defaultValue: 'Unpin' }) : t('takeoff.pin', { defaultValue: 'Pin to top' })}
                        aria-label={isPinned ? t('takeoff.unpin', { defaultValue: 'Unpin' }) : t('takeoff.pin', { defaultValue: 'Pin to top' })}
                      >
                        {isPinned ? <PinOff size={12} /> : <Pin size={12} />}
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteDoc(doc.id)}
                        className="flex h-6 w-6 items-center justify-center rounded-sm text-content-quaternary opacity-0 transition-colors hover:bg-semantic-error-bg hover:text-semantic-error focus-visible:opacity-100 group-hover:opacity-100"
                        title={t('common.delete', 'Delete')}
                        aria-label={t('common.delete', 'Delete')}
                      >
                        <X size={12} />
                      </button>
                    </span>
                  </li>
                );
              })
            )}
          </ul>
          <div className="flex items-center gap-1 border-t border-border-light p-1">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onUploadNew();
              }}
              className="flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg text-sm font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary"
            >
              <Upload size={14} />
              {t('takeoff.upload_pdf', 'Upload PDF')}
            </button>
            {onOpenProjectFiles && (
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onOpenProjectFiles();
                }}
                className="flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg text-sm font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary"
              >
                <FolderOpen size={14} />
                {t('takeoff.switcher_project_files', { defaultValue: 'Project files' })}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/* ── Main Page ─────────────────────────────────────────────────────────── */

type TakeoffTab = 'documents' | 'measurements' | 'scope';

function isTakeoffTab(tab: string | null): tab is TakeoffTab {
  return tab === 'measurements' || tab === 'documents' || tab === 'scope';
}

/* ── AI setup notice ───────────────────────────────────────────────────── */

/**
 * AI readiness for the Documents & AI tab. Without a provider it says in one
 * card that AI takeoff needs one and links to the AI settings; once connected
 * it shrinks to a one-line confirmation so the working UI is never blocked.
 */
function AiTakeoffNotice({ connected }: { connected: boolean }) {
  const { t } = useTranslation();

  if (connected) {
    return (
      <div
        data-testid="takeoff-ai-setup-notice"
        className="flex items-start gap-2.5 rounded-xl border border-border-light bg-surface-primary px-3 py-2.5"
      >
        <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-semantic-success" aria-hidden />
        <div className="min-w-0">
          <p className="text-sm font-medium text-content-primary">
            {t('takeoff.ai_setup.ready_title', { defaultValue: 'AI provider connected' })}
          </p>
          <p className="mt-0.5 text-xs text-content-tertiary">
            {t('takeoff.ai_setup.ready_body', {
              defaultValue: 'Upload a PDF below and AI will extract elements with quantities for you to review.',
            })}
          </p>
        </div>
      </div>
    );
  }

  const steps = [
    t('takeoff.ai_setup.step_connect', {
      defaultValue: 'Connect an AI provider in settings (use any supported provider and your own API key).',
    }),
    t('takeoff.ai_setup.step_upload', { defaultValue: 'Upload a PDF drawing below.' }),
    t('takeoff.ai_setup.step_review', {
      defaultValue: 'Review the AI suggestions, confirm the ones you want, and send them to your BOQ.',
    }),
  ];

  return (
    <div
      data-testid="takeoff-ai-setup-notice"
      className="rounded-xl border border-border-light bg-surface-primary p-3"
    >
      <div className="flex items-start gap-2.5">
        <Sparkles size={16} className="mt-0.5 shrink-0 text-oe-purple-text" aria-hidden />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium text-content-primary">
            {t('takeoff.ai_setup.title', { defaultValue: 'Connect an AI provider to use AI takeoff' })}
          </h3>
          <p className="mt-0.5 text-xs text-content-tertiary">
            {t('takeoff.ai_setup.body', {
              defaultValue:
                'AI takeoff reads your drawings and suggests elements with quantities. It needs an AI provider connected first. You can still measure by hand and use Quick Measurements without it.',
            })}
          </p>
          <ol className="mt-2 space-y-1">
            {steps.map((step, i) => (
              <li key={i} className="flex items-start gap-2 text-xs text-content-secondary">
                <span className="w-3 shrink-0 tabular-nums text-content-tertiary">{i + 1}</span>
                <span>{step}</span>
              </li>
            ))}
          </ol>
          <Link
            to="/settings?tab=ai"
            data-testid="takeoff-connect-ai"
            className="mt-2.5 inline-flex h-7 items-center gap-1.5 rounded-lg border border-border bg-surface-primary px-2.5 text-xs font-medium text-content-primary transition-colors hover:bg-surface-secondary"
          >
            {t('takeoff.ai_setup.connect_cta', { defaultValue: 'Connect an AI provider' })}
            <ArrowRight size={14} className="rtl:rotate-180" aria-hidden />
          </Link>
        </div>
      </div>
    </div>
  );
}

export function TakeoffPage() {
  const { t } = useTranslation();
  const { confirm, ...confirmProps } = useConfirm();

  /* ── Tab state (synced with ?tab= query parameter from sidebar) ──── */

  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabFromUrl = searchParams.get('tab');
  const initialTab: TakeoffTab =
    isTakeoffTab(tabFromUrl) ? tabFromUrl : 'documents';
  const [activeTab, setActiveTab] = useState<TakeoffTab>(initialTab);

  // Keep tab in sync when navigating via sidebar links
  useEffect(() => {
    if (isTakeoffTab(tabFromUrl)) {
      setActiveTab(tabFromUrl);
    }
  }, [tabFromUrl]);

  /* ── State ──────────────────────────────────────────────────────────── */

  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const selectedProjectId = activeProjectId ?? '';
  const [selectedBoqId, setSelectedBoqId] = useState('');
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [activeDocId, setActiveDocId] = useState<string | null>(null);
  const [addToBOQSuccess, setAddToBOQSuccess] = useState<string | null>(null);
  const [uploadErrorToast, setUploadErrorToast] = useState<string | null>(null);
  const filmstripUploadRef = useRef<HTMLInputElement>(null);
  /** Files of failed uploads, kept so the row can retry without a new pick. */
  const retryFilesRef = useRef(new Map<string, File>());

  /** Currently opened document in the Measurements viewer. ``id`` is the
   *  stable document UUID (takeoff doc PK or Project Files doc PK); it keys
   *  measurement identity instead of the filename (issue #238). */
  const [viewerDoc, setViewerDoc] = useState<{ url: string; name: string; id: string } | null>(
    null,
  );

  /** Revision compare drawer (Item 17) — diffs two takeoff PDFs. */
  const [showCompare, setShowCompare] = useState(false);

  /** Set when a deep-link references a measurement so the viewer can
   *  select + scroll-to it after the document and measurement list load. */
  const [initialMeasurementId, setInitialMeasurementId] = useState<string | null>(
    () => searchParams.get('measurementId'),
  );

  /** Set when the URL carries a `?page=` deep-link so the viewer can restore
   *  it after the document loads, instead of always landing on page 1
   *  (issue #386). Read once from the initial URL, mirroring
   *  `initialMeasurementId` above. */
  const [initialPage] = useState<number | null>(() => {
    const raw = searchParams.get('page');
    const parsed = raw ? parseInt(raw, 10) : NaN;
    return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
  });

  /** The document id deep-linked at mount (`?doc=` or `?docId=`), if any.
   *  `initialPage` only makes sense for THIS document - the viewer is keyed
   *  by document id and remounts on document switch, so an unscoped
   *  `initialPage` would leak onto the next document opened in the same
   *  session. Captured once via a ref (mirrors `deepLinkConsumedRef` in the
   *  viewer). The only later write is the `?source=document` branch below,
   *  which swaps in the takeoff id that find-or-create resolved the deep-link
   *  to - still the same deep link, just under the id the viewer is keyed by. */
  const deepLinkedDocIdRef = useRef<string | null>(
    searchParams.get('doc') || searchParams.get('docId') || null,
  );

  /** True when a `?docId=` deep-link couldn't be resolved against either
   *  the takeoff documents catalogue or the project documents module —
   *  drives a friendly empty-state with a "back to /markups" link instead
   *  of a blank viewer. Reset every time the docId param changes. */
  const [deepLinkNotFound, setDeepLinkNotFound] = useState(false);

  /* ── AI provider readiness ─────────────────────────────────────────────
   * AI takeoff (Analyze with AI / Extract Tables) calls an LLM provider, so
   * the Documents & AI tab tells the user up front whether one is connected
   * and links to the AI settings tab when it is not. Errors degrade to
   * "not connected" so the guidance shows instead of an error. */
  const aiSettingsQuery = useQuery({
    queryKey: ['ai-settings'],
    queryFn: aiApi.getSettings,
    staleTime: 60_000,
    retry: false,
  });
  const aiConnected = hasLlmKey(aiSettingsQuery.data);

  /* ── Handle ?doc= / ?name= deep link from Documents / BOQ link icon ─ */

  useEffect(() => {
    const docId = searchParams.get('doc');
    const docName = searchParams.get('name');
    const tab = searchParams.get('tab');
    if (!docId) return;
    // Track the doc as active regardless of which tab the user landed on.
    setActiveDocId(docId);
    // On Measurements tab, rely on filmstripDocuments (hydrated from the
    // server) — inserting a placeholder here would duplicate the entry until
    // refetch and confuses the filmstrip. On Documents tab we need a
    // placeholder so the user sees a card immediately.
    if (tab !== 'measurements') {
      setDocuments((prev) => {
        if (prev.some((d) => d.id === docId)) return prev;
        return [
          ...prev,
          {
            id: docId,
            filename: docName
              ? decodeURIComponent(docName)
              : t('takeoff.document_placeholder', { defaultValue: 'Document' }),
            pages: 0,
            size_bytes: 0,
            uploaded_at: new Date().toISOString(),
            analysis: null,
            analyzing: false,
            extractingTables: false,
          },
        ];
      });
      setActiveTab('documents');
    }
  }, [searchParams]);

  /* ── Open linked PDF by filename — moved below serverDocuments query */

  /* ── Queries ────────────────────────────────────────────────────────── */

  const { data: projects, isLoading: projectsLoading } = useQuery({
    queryKey: ['projects'],
    queryFn: () => fetchProjectList<Project[]>(),
    staleTime: 5 * 60_000,
  });

  const { data: boqs, isLoading: boqsLoading } = useQuery({
    queryKey: ['boqs', selectedProjectId],
    queryFn: () => apiGet<BOQ[]>(`/v1/boq/boqs/?project_id=${selectedProjectId}`),
    enabled: !!selectedProjectId,
  });

  /** Server-side list of previously uploaded takeoff documents for the active project. */
  const {
    data: serverDocuments,
    isLoading: serverDocumentsLoading,
    isError: serverDocumentsError,
    refetch: refetchServerDocuments,
  } = useQuery({
    queryKey: ['takeoff-documents', selectedProjectId],
    queryFn: () => takeoffApi.listDocuments(selectedProjectId || undefined),
    staleTime: 30_000,
  });

  /* ── Open linked PDF by filename (from BOQ link icon) ─────────────── */
  useEffect(() => {
    const docName = searchParams.get('name');
    const tab = searchParams.get('tab');
    if (!docName || tab !== 'measurements' || searchParams.get('doc')) return;
    if (!serverDocuments || serverDocuments.length === 0) return;
    const target = decodeURIComponent(docName).toLowerCase();
    const match = serverDocuments.find(
      (d) =>
        d.filename.toLowerCase() === target ||
        d.filename.toLowerCase() === target.replace(/\.[^.]+$/, ''),
    );
    if (!match) return;
    setActiveDocId(match.id);
    setViewerDoc({
      url: `/api/v1/takeoff/documents/${match.id}/download/`,
      name: match.filename,
      id: match.id,
    });
    setActiveTab('measurements');
    const next = new URLSearchParams(searchParams);
    next.delete('name');
    next.delete('page');
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, serverDocuments]);

  /* ── Restore viewer on reload when ?doc=X&tab=measurements ────────── */
  useEffect(() => {
    const docId = searchParams.get('doc');
    const tab = searchParams.get('tab');
    if (!docId || tab !== 'measurements') return;
    if (viewerDoc) return; // already open
    if (!serverDocuments || serverDocuments.length === 0) return;
    const match = serverDocuments.find((d) => d.id === docId);
    if (!match) return;
    setViewerDoc({
      url: `/api/v1/takeoff/documents/${docId}/download/`,
      name: match.filename,
      id: docId,
    });
    setActiveTab('measurements');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverDocuments, searchParams]);

  /* ── Cross-module open: ?doc=X&source=document ─────────────────────────
   * The unified /files page links a documents-module PDF here so the user
   * can start measuring without re-uploading. The `doc` id is the documents
   * table PK, NOT a takeoff_document id - so the viewer's own calls
   * (detect-scale, page-scales, measurements) used to 404 against it and
   * measurements got filed under the wrong id. We now ask the backend to
   * find-or-create a REAL takeoff_document for this source (idempotent, so a
   * second open reuses the same row) and drive the viewer entirely off THAT
   * takeoff id. The fallback display name is read from the optional `?name=`
   * param so the header isn't empty during the fetch.                    */
  useEffect(() => {
    const docId = searchParams.get('doc');
    const source = searchParams.get('source');
    if (!docId || source !== 'document') return;
    if (viewerDoc) return;
    let cancelled = false;
    (async () => {
      try {
        const takeoff = await apiPost<{ id: string; filename?: string; status?: string }>(
          `/v1/takeoff/documents/from-source/${encodeURIComponent(docId)}`,
        );
        if (cancelled) return;
        const displayName =
          takeoff.filename ||
          searchParams.get('name') ||
          t('takeoff.document_placeholder', { defaultValue: 'Document' });
        // Use the takeoff_document id everywhere from here on so scale-detect,
        // page-scales and measurements all resolve against takeoff_documents.
        setActiveDocId(takeoff.id);
        // Re-point the deep-link ref at the id the viewer will actually be
        // keyed by. `initialPage` is gated on `viewerDoc.id === ref`, and the
        // ref was captured at mount from `?doc=`, which on this path is the
        // documents-module id, not the takeoff id we just resolved. Without
        // this the two never match and a `?page=` alongside `?source=document`
        // is silently dropped, landing the user on page 1 of the right set -
        // which is what the sheet register's "measure this sheet" link needs.
        deepLinkedDocIdRef.current = takeoff.id;
        setViewerDoc({
          url: `/api/v1/takeoff/documents/${encodeURIComponent(takeoff.id)}/download/`,
          name: displayName,
          id: takeoff.id,
        });
        setActiveTab('measurements');
      } catch {
        if (cancelled) return;
        // The find-or-create failed (e.g. access denied, the source blob is
        // missing, or the file is not a PDF). Surface it instead of leaving a
        // silently empty page.
        useToastStore.getState().addToast({
          type: 'error',
          title: t('takeoff.open_failed_title', { defaultValue: 'Could not open file' }),
          message: t('takeoff.open_failed_msg', {
            defaultValue:
              'This file could not be opened in the takeoff viewer. It may have been moved, or you may not have access to it.',
          }),
        });
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  /* ── /markups deep-link: ?docId=<uuid|filename>&measurementId=<uuid> ───
   *
   * The unified Markups hub builds deep-links from `measurement.document_id`.
   * Since issue #238 a measurement's document_id is the stable document UUID,
   * so `docId` is usually a UUID; legacy rows written by older builds still
   * carry a filename. We handle both: a UUID id match against the takeoff
   * docs catalogue first, then a filename match as the legacy fallback.
   *
   * On hit: open the PDF in the Measurements viewer (passing the resolved
   * document UUID) and stash the measurementId so TakeoffViewerModule can
   * select + scroll-to it once the persistence hook has loaded the list.
   *
   * On miss: surface a "document not found" empty state with a back link
   * to /markups — far less confusing than the previous silent blank page.
   */
  useEffect(() => {
    const docId = searchParams.get('docId');
    const measurementId = searchParams.get('measurementId');
    const tab = searchParams.get('tab');
    // Track the measurementId param so the viewer can act on it once the
    // measurement list lands (the viewer fetches its own measurement list
    // keyed by the document UUID).
    setInitialMeasurementId(measurementId);

    if (!docId) {
      setDeepLinkNotFound(false);
      return;
    }
    if (tab === 'measurements') {
      setActiveTab('measurements');
    }
    if (viewerDoc) return; // already opened from a prior effect
    if (!serverDocuments) return; // wait for the catalogue to load

    const decodedDocId = decodeURIComponent(docId);
    const lowered = decodedDocId.toLowerCase();
    // Try UUID id match first (the hub now stores the document UUID), then
    // fall back to a filename match for legacy filename-keyed deeplinks.
    const match =
      serverDocuments.find((d) => d.id === decodedDocId) ??
      serverDocuments.find(
        (d) =>
          d.filename.toLowerCase() === lowered ||
          d.filename.toLowerCase() === lowered.replace(/\.[^.]+$/, ''),
      );

    if (match) {
      setDeepLinkNotFound(false);
      setActiveDocId(match.id);
      setViewerDoc({
        url: `/api/v1/takeoff/documents/${match.id}/download/`,
        name: match.filename,
        id: match.id,
      });
      setActiveTab('measurements');
    } else if (serverDocuments.length >= 0) {
      // Catalogue is loaded but no row matches — surface a friendly miss.
      setDeepLinkNotFound(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, serverDocuments]);

  /* ── Mutations ──────────────────────────────────────────────────────── */

  const uploadMutation = useMutation({
    mutationFn: async (file: File) => {
      const formData = new FormData();
      formData.append('file', file);

      const token = useAuthStore.getState().accessToken;
      const headers: HeadersInit = {};
      if (token) {
        headers['Authorization'] = `Bearer ${token}`;
      }

      // Attach the active project so the document is stored under it (#242).
      // Without this the row saved with project_id=NULL and the
      // project-filtered reload (listDocuments(selectedProjectId)) dropped it,
      // so an uploaded PDF vanished on refresh. The backend verifies access to
      // the project before any write.
      const uploadUrl = selectedProjectId
        ? `/api/v1/takeoff/documents/upload/?project_id=${encodeURIComponent(selectedProjectId)}`
        : `/api/v1/takeoff/documents/upload/`;
      const response = await fetch(uploadUrl, {
        method: 'POST',
        headers,
        body: formData,
      });

      if (!response.ok) {
        // Surface the server's structured error message (FastAPI returns
        // {"detail": "..."}) instead of the generic HTTP status text so the
        // user sees the real reason (e.g. "File does not appear to be a valid
        // PDF", "This PDF is password-protected", "Too many uploads"). Falls
        // back to statusText when the response body is not JSON or has no
        // detail field (D-TKC-UP01).
        let detail = response.statusText;
        try {
          const body = await response.json() as { detail?: string };
          if (typeof body?.detail === 'string' && body.detail) {
            detail = body.detail;
          }
        } catch {
          // non-JSON body — keep statusText
        }
        throw new Error(detail);
      }

      return (await response.json()) as {
        id: string;
        filename: string;
        pages: number;
        size_bytes: number;
      };
    },
    // NOTE: onSuccess/onError handled per-call in handleFilesSelected
  });

  const analyzeMutation = useMutation({
    mutationFn: async (docId: string) => {
      // longRunning: the analysis waits for an AI provider (issue #499).
      return apiPost<AnalysisResult>(`/v1/takeoff/documents/${docId}/analyze/`, undefined, { longRunning: true });
    },
    onMutate: (docId) => {
      setDocuments((prev) =>
        prev.map((d) => (d.id === docId ? { ...d, analyzing: true } : d)),
      );
    },
    onSuccess: (data, docId) => {
      const elements = data.elements.map((el) => ({ ...el, selected: true }));
      setDocuments((prev) =>
        prev.map((d) =>
          d.id === docId
            ? {
                ...d,
                analyzing: false,
                analysis: { ...data, elements },
              }
            : d,
        ),
      );
    },
    onError: (_err, docId) => {
      setDocuments((prev) =>
        prev.map((d) => (d.id === docId ? { ...d, analyzing: false } : d)),
      );
    },
  });

  const extractTablesMutation = useMutation({
    mutationFn: async (docId: string) => {
      return apiPost<AnalysisResult>(`/v1/takeoff/documents/${docId}/extract-tables/`);
    },
    onMutate: (docId) => {
      setDocuments((prev) =>
        prev.map((d) => (d.id === docId ? { ...d, extractingTables: true } : d)),
      );
    },
    onSuccess: (data, docId) => {
      const elements = data.elements.map((el) => ({ ...el, selected: true }));
      setDocuments((prev) =>
        prev.map((d) =>
          d.id === docId
            ? {
                ...d,
                extractingTables: false,
                analysis: { ...data, elements },
              }
            : d,
        ),
      );
    },
    onError: (_err, docId) => {
      setDocuments((prev) =>
        prev.map((d) => (d.id === docId ? { ...d, extractingTables: false } : d)),
      );
    },
  });

  const addToBOQMutation = useMutation({
    mutationFn: async (
      items: {
        description: string;
        quantity: number;
        unit: string;
        source?: string;
        metadata?: Record<string, unknown>;
      }[],
    ) => {
      if (!selectedBoqId) {
        throw new Error(t('takeoff.no_boq_selected', 'Please select a project and BOQ first'));
      }
      return apiPost(`/v1/boq/boqs/${selectedBoqId}/positions/bulk/`, { items });
    },
    onSuccess: (_data, variables) => {
      const msg = t('takeoff.added_to_boq_success_count', '{{count}} items added to BOQ successfully').replace(
        '{{count}}',
        String(variables.length),
      );
      setAddToBOQSuccess(msg);
      useToastStore.getState().addToast({ type: 'success', title: t('takeoff.added_title', 'Added to BOQ'), message: msg });
      setTimeout(() => setAddToBOQSuccess(null), 5000);
    },
    onError: (err: Error) => {
      const msg = err.message || t('takeoff.add_to_boq_failed', 'Failed to add items to BOQ');
      setUploadErrorToast(msg);
      useToastStore.getState().addToast({ type: 'error', title: t('takeoff.error_title', 'Error'), message: msg });
      setTimeout(() => setUploadErrorToast(null), 5000);
    },
  });

  /* ── Callbacks ──────────────────────────────────────────────────────── */

  const handleProjectChange = useCallback(
    (projectId: string) => {
      const name = (projects || []).find((p) => p.id === projectId)?.name ?? '';
      if (projectId) {
        useProjectContextStore.getState().setActiveProject(projectId, name);
      } else {
        useProjectContextStore.getState().clearProject();
      }
      setSelectedBoqId('');
    },
    [projects],
  );

  const handleBoqChange = useCallback((boqId: string) => {
    setSelectedBoqId(boqId);
  }, []);

  // BUG-DUAL-UPLOAD-PDF — the takeoff upload mutation already persists
  // the PDF on the server.  An earlier helper (``createDocumentRecord``)
  // re-uploaded the same file to ``/api/v1/documents/upload`` for
  // "cross-referencing", which doubled the bytes-on-disk and showed two
  // identical entries in the Documents module.  Removed.  If a takeoff
  // doc needs to surface in the Documents module, do it backend-side at
  // upload time via FK, not by sending the file twice.

  const handleFilesSelected = useCallback(
    (files: File[]) => {
      // Clear any previous upload error toast so stale errors don't linger on retry
      setUploadErrorToast(null);
      for (const file of files) {
        // Create an optimistic local entry immediately
        const tempId = `temp-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
        const localDoc: UploadedDocument = {
          id: tempId,
          filename: file.name,
          pages: 0,
          size_bytes: file.size,
          uploaded_at: new Date().toISOString(),
          analysis: null,
          analyzing: false,
          extractingTables: false,
          uploading: true,
        };
        setDocuments((prev) => [...prev, localDoc]);
        retryFilesRef.current.set(tempId, file);

        // Attempt to upload; on success replace the temp entry
        uploadMutation.mutate(file, {
          onSuccess: (data) => {
            retryFilesRef.current.delete(tempId);
            setDocuments((prev) =>
              prev.map((d) =>
                d.id === tempId
                  ? {
                      ...d,
                      id: data.id,
                      pages: data.pages || d.pages,
                      size_bytes: data.size_bytes || d.size_bytes,
                      filename: data.filename || d.filename,
                      uploading: false,
                    }
                  : d,
              ),
            );
            setActiveDocId(data.id);
            // Persist the newly-opened document in the URL so reload keeps
            // it mounted (prevents the "uploaded project disappears on
            // refresh" bug — backend persistence was already fine).
            setSearchParams(
              (prev) => {
                const next = new URLSearchParams(prev);
                next.set('doc', data.id);
                return next;
              },
              { replace: true },
            );
            // Refresh server-side document list (fire-and-forget).
            // The dual ``createDocumentRecord`` upload that used to live
            // here was removed — see BUG-DUAL-UPLOAD-PDF comment above.
            refetchServerDocuments();
          },
          onError: (err) => {
            // Keep the entry visible with error state instead of removing it;
            // the refetch shows the server row when the parse is still running.
            const msg = err instanceof Error ? err.message : 'Upload failed';
            refetchServerDocuments();
            setDocuments((prev) =>
              prev.map((d) =>
                d.id === tempId ? { ...d, uploading: false, uploadError: msg } : d,
              ),
            );
            setUploadErrorToast(msg);
          },
        });
      }
    },
    [uploadMutation, refetchServerDocuments],
  );

  /** Retry a failed upload with the file the user already picked. */
  const handleRetryUpload = useCallback(
    (docId: string) => {
      const file = retryFilesRef.current.get(docId);
      if (!file) return;
      retryFilesRef.current.delete(docId);
      setDocuments((prev) => prev.filter((d) => d.id !== docId));
      handleFilesSelected([file]);
    },
    [handleFilesSelected],
  );

  const [showProjectFilePicker, setShowProjectFilePicker] = useState(false);
  const [pickingFileId, setPickingFileId] = useState<string | null>(null);

  // Open a PDF that is already in the project instead of asking the user to
  // find it on their own disk again.
  //
  // The picker federates two stores, so a pick arrives in one of three states.
  //
  //  * A takeoff document (kind `takeoff`): it already exists with its
  //    measurements and page scales, so it just opens. No request at all.
  //  * A project file the module has already been given (`takeoff_document_id`
  //    set): same thing - open the takeoff document that exists rather than
  //    asking for another one.
  //  * A project file seen for the first time: ask the backend to
  //    find-or-create the takeoff_document behind it, exactly like the
  //    `?doc=X&source=document` deep-link above.
  //
  // This never re-uploads the bytes. Downloading the blob and pushing it back
  // through the upload path would leave a second copy of the same drawing
  // under a new id every time the user picked it. And a takeoff document owns
  // the page rasters, annotations and AI recognition state that scale-detect,
  // recognize and table-extract are keyed by, so the viewer needs a real
  // takeoff id - handing it the CDE document id would render the sheet and
  // then 404 every AI call on it.
  //
  // The endpoint is idempotent, so picking the same file twice reopens the
  // same takeoff document with its measurements intact.
  const openTakeoffDocument = useCallback(
    (id: string, name: string) => {
      setShowProjectFilePicker(false);
      setActiveDocId(id);
      setViewerDoc({
        url: `/api/v1/takeoff/documents/${encodeURIComponent(id)}/download/`,
        name,
        id,
      });
      setActiveTab('measurements');
    },
    [],
  );

  const handlePickProjectFile = useCallback(
    async (file: PickedProjectFile) => {
      if (file.kind === 'takeoff') {
        openTakeoffDocument(file.id, file.name);
        return;
      }
      if (file.takeoff_document_id) {
        openTakeoffDocument(file.takeoff_document_id, file.name);
        void refetchServerDocuments();
        return;
      }
      setPickingFileId(file.id);
      try {
        const takeoff = await apiPost<{ id: string; filename?: string; status?: string }>(
          `/v1/takeoff/documents/from-source/${encodeURIComponent(file.id)}`,
        );
        openTakeoffDocument(takeoff.id, takeoff.filename || file.name);
        // The catalogue now holds one more takeoff document, so refresh it or
        // the sidebar list stays a step behind what the viewer is showing.
        void refetchServerDocuments();
      } catch (err) {
        useToastStore.getState().addToast({
          type: 'error',
          title: t('project_files.pick_failed_title', {
            defaultValue: 'Could not open that file',
          }),
          message:
            err instanceof Error
              ? err.message
              : t('project_files.pick_failed_msg', {
                  defaultValue: 'The file could not be read from the project. Try again.',
                }),
        });
      } finally {
        setPickingFileId(null);
      }
    },
    [openTakeoffDocument, refetchServerDocuments, t],
  );

  const dropDocumentLocally = useCallback(
    (docId: string) => {
      setDocuments((prev) => prev.filter((d) => d.id !== docId));
      setActiveDocId((prev) => (prev === docId ? null : prev));
      // Close the viewer if it was showing the deleted doc. Match on the
      // stable document id (issue #238) rather than a URL substring, which
      // could false-match a docId that is a substring of another.
      setViewerDoc((prev) => (prev && prev.id === docId ? null : prev));
      // Drop the doc param if it matched, so a reload doesn't revive the
      // deleted entry as a placeholder via the initial-read effect.
      setSearchParams(
        (prev) => {
          if (prev.get('doc') !== docId) return prev;
          const next = new URLSearchParams(prev);
          next.delete('doc');
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  const handleRemoveDocument = useCallback(
    async (docId: string) => {
      // An upload that never reached the server exists only in this list.
      if (docId.startsWith('temp-')) {
        dropDocumentLocally(docId);
        return;
      }
      // Removing a server document deletes the PDF and its takeoff for the
      // whole team, so it is asked first and only dropped once the server agrees.
      const ok = await confirm({
        title: t('takeoff.delete_document_title', { defaultValue: 'Delete this document?' }),
        message: t('takeoff.delete_document_message', {
          defaultValue: 'The PDF and its measurements are deleted on the server for everyone on the project.',
        }),
        confirmLabel: t('common.delete', { defaultValue: 'Delete' }),
        variant: 'danger',
      });
      if (!ok) return;
      try {
        await takeoffApi.deleteDocument(docId);
      } catch (err) {
        useToastStore.getState().addToast({
          type: 'error',
          title: t('takeoff.delete_document_failed', { defaultValue: 'The document was not deleted' }),
          message: err instanceof Error ? err.message : String(err),
        });
        return;
      }
      dropDocumentLocally(docId);
      void refetchServerDocuments();
    },
    [confirm, dropDocumentLocally, refetchServerDocuments, t],
  );

  const handleAnalyze = useCallback(
    (docId: string) => {
      analyzeMutation.mutate(docId);
    },
    [analyzeMutation],
  );

  const handleExtractTables = useCallback(
    (docId: string) => {
      extractTablesMutation.mutate(docId);
    },
    [extractTablesMutation],
  );

  const handleToggleElement = useCallback((docId: string, elementId: string) => {
    setDocuments((prev) =>
      prev.map((d) => {
        if (d.id !== docId || !d.analysis) return d;
        return {
          ...d,
          analysis: {
            ...d.analysis,
            elements: d.analysis.elements.map((el) =>
              el.id === elementId ? { ...el, selected: !el.selected } : el,
            ),
          },
        };
      }),
    );
  }, []);

  const handleSelectAll = useCallback((docId: string) => {
    setDocuments((prev) =>
      prev.map((d) => {
        if (d.id !== docId || !d.analysis) return d;
        return {
          ...d,
          analysis: {
            ...d.analysis,
            elements: d.analysis.elements.map((el) => ({ ...el, selected: true })),
          },
        };
      }),
    );
  }, []);

  const handleDeselectAll = useCallback((docId: string) => {
    setDocuments((prev) =>
      prev.map((d) => {
        if (d.id !== docId || !d.analysis) return d;
        return {
          ...d,
          analysis: {
            ...d.analysis,
            elements: d.analysis.elements.map((el) => ({ ...el, selected: false })),
          },
        };
      }),
    );
  }, []);

  const handleAddToBOQ = useCallback(
    (docId: string) => {
      if (!selectedBoqId) {
        setUploadErrorToast(t('takeoff.no_boq_selected', 'Please select a project and BOQ first'));
        setTimeout(() => setUploadErrorToast(null), 5000);
        return;
      }
      // Analysis state lives only on the local `documents` list — server
      // docs are plain metadata until the user clicks Analyze.
      const doc = documents.find((d) => d.id === docId);
      if (!doc?.analysis) return;

      const selectedItems = doc.analysis.elements
        .filter((el) => el.selected)
        .map((el) => ({
          description: el.description,
          quantity: el.quantity,
          // Canonicalize the (often German / raw-OCR) extracted unit so
          // BOQ validation + cost matching can see the row (D-TKC-021).
          unit: canonicalizeUnit(el.unit),
          source: 'takeoff',
          metadata: { takeoff_raw_unit: el.unit },
        }));

      if (selectedItems.length > 0) {
        addToBOQMutation.mutate(selectedItems);
      }
    },
    [selectedBoqId, documents, addToBOQMutation, t],
  );

  const handleQuickMeasurement = useCallback(
    (measurement: QuickMeasurement) => {
      if (!selectedBoqId) {
        setUploadErrorToast(t('takeoff.no_boq_selected', 'Please select a project and BOQ first'));
        setTimeout(() => setUploadErrorToast(null), 5000);
        return;
      }
      addToBOQMutation.mutate([
        {
          description: measurement.description,
          quantity: parseFloat(measurement.value) || 0,
          unit: canonicalizeUnit(measurement.unit),
          source: 'takeoff',
          metadata: { takeoff_raw_unit: measurement.unit },
        },
      ]);
    },
    [selectedBoqId, addToBOQMutation, t],
  );

  /* ── Derived ────────────────────────────────────────────────────────── */

  const projectOptions = useMemo(
    () => (projects || []).map((p) => ({ value: p.id, label: p.name })),
    [projects],
  );

  const boqOptions = useMemo(
    () => (boqs || []).map((b) => ({ value: b.id, label: b.name })),
    [boqs],
  );

  const hasBoqSelected = !!selectedBoqId;

  /**
   * Merged list of documents for the filmstrip: server-side uploads (from /v1/takeoff/documents/)
   * unioned with locally-tracked ones (in-progress uploads, errors, fresh uploads not yet refetched).
   * Local entries take precedence when IDs collide (they have upload/analysis state).
   */
  const filmstripDocuments: UploadedDocument[] = useMemo(() => {
    const byId = new Map<string, UploadedDocument>();
    (serverDocuments ?? []).forEach((d: TakeoffDocumentResponse) => {
      byId.set(d.id, {
        id: d.id,
        filename: d.filename,
        pages: d.pages,
        size_bytes: d.size_bytes,
        uploaded_at: d.uploaded_at ?? new Date().toISOString(),
        status: d.status,
        stage: d.stage,
        processingStartedAt: d.processing_started_at,
        queueAhead: d.queue_ahead ?? null,
        errorCode: d.error_code,
        analysis: null,
        analyzing: false,
        extractingTables: false,
      });
    });
    // A request that died at a proxy while the server kept parsing is not a failed upload:
    // the server row (processing or ready) is the truth for that file.
    const onServer = (d: UploadedDocument) =>
      (serverDocuments ?? []).some(
        (s: TakeoffDocumentResponse) => s.filename === d.filename && s.size_bytes === d.size_bytes && s.status !== 'error',
      );
    documents.forEach((d) => {
      if (d.uploadError && onServer(d)) return;
      byId.set(d.id, d);
    });
    return Array.from(byId.values());
  }, [serverDocuments, documents]);

  /* ── Project files rail: this project's PDFs, then its DWG drawings and models ── */
  const otherDrawings = useOtherProjectDrawings(selectedProjectId);
  const railFiles = useMemo<ProjectFileItem[]>(() => {
    const pdfs = filmstripDocuments.map((d): ProjectFileItem => {
      const failed = !!d.uploadError || d.status === 'failed' || d.status === 'error';
      const busy = !!d.uploading || d.status === 'processing';
      const ocr = d.status === 'needs_ocr';
      return {
        id: d.id,
        name: d.filename,
        format: 'pdf',
        facts: [
          d.pages > 0 ? `${d.pages} ${t('takeoff.pages_short', { defaultValue: 'p' })}` : null,
          d.size_bytes > 0 ? formatFileSize(d.size_bytes) : null,
          d.uploaded_at ? formatTimeAgo(d.uploaded_at, t) : null,
        ].filter((x): x is string => !!x),
        status: failed ? 'failed' : busy ? 'processing' : ocr ? 'attention' : 'ready',
        statusLabel: failed
          ? (d.uploadError ?? t('project_files.status_failed', { defaultValue: 'Conversion failed' }))
          : busy
            ? t('project_files.status_processing', { defaultValue: 'Processing' })
            : ocr
              ? t('project_files.status_needs_ocr', { defaultValue: 'Scanned sheets, text needs OCR' })
              : undefined,
      };
    });
    return [...pdfs, ...otherDrawings.items];
  }, [filmstripDocuments, otherDrawings.items, t]);

  /** Open a server-side document in the Measurements viewer. */
  const handleOpenDocInViewer = useCallback(
    (docId: string) => {
      const doc = filmstripDocuments.find((d) => d.id === docId);
      if (!doc) return;
      // Local-only (not yet uploaded or failed) docs can't be opened via URL
      if (doc.uploading || doc.uploadError || docId.startsWith('temp-')) {
        setUploadErrorToast(
          t(
            'takeoff.doc_not_ready',
            { defaultValue: 'Document is not ready to open yet.' },
          ),
        );
        setTimeout(() => setUploadErrorToast(null), 4000);
        return;
      }
      setActiveDocId(docId);
      setViewerDoc({
        url: `/api/v1/takeoff/documents/${docId}/download/`,
        name: doc.filename,
        id: docId,
      });
      setActiveTab('measurements');
      // Pin the current doc to the URL so reload restores the viewer.
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set('doc', docId);
          next.set('tab', 'measurements');
          return next;
        },
        { replace: true },
      );
    },
    [filmstripDocuments, t, setSearchParams],
  );

  /** Mirror the viewer's current page into the URL (issue #386) so a sheet
   *  can be bookmarked/shared and reopening the document restores it. Page 1
   *  keeps a clean URL (param dropped); any other page is written in. */
  const handleViewerPageChange = useCallback(
    (page: number) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (page > 1) {
            next.set('page', String(page));
          } else {
            next.delete('page');
          }
          return next;
        },
        { replace: true },
      );
    },
    [setSearchParams],
  );

  /* ── Render ─────────────────────────────────────────────────────────── */

  const tabPanelIds = tabIds('takeoff');
  const workflowSteps = [
    { num: '1', label: t('takeoff.step_upload', 'Upload PDF'), done: filmstripDocuments.some((d) => !d.uploading && !d.uploadError) },
    { num: '2', label: t('takeoff.step_analyze', 'AI Analysis'), done: documents.some((d) => d.analysis) },
    { num: '3', label: t('takeoff.step_review', 'Review & Select'), done: documents.some((d) => d.analysis?.elements.some((e) => e.selected)) },
    { num: '4', label: t('takeoff.step_add', 'Add to BOQ'), done: !!addToBOQSuccess },
  ];

  return (
    <div
      className={clsx(
        'relative flex min-h-0 w-full flex-col overflow-x-hidden animate-fade-in',
        // Definite-height column so each tab panel fills the space with flex
        // instead of a hardcoded height (#341). Budget = viewport minus the
        // sticky app header (--oe-header-height) and the <main> vertical
        // padding (pt-4 + pb-6 = 2.5rem). In the desktop (Tauri) shell a 36px
        // DesktopToolbar (h-9) sits above the header, so subtract it there too.
        isTauri
          ? 'h-[calc(100vh-2.25rem-var(--oe-header-height,52px)-2.5rem)]'
          : 'h-[calc(100vh-var(--oe-header-height,52px)-2.5rem)]',
      )}
    >
      {/* Header zone: breadcrumb > header > info > tabs in the shared rhythm. */}
      <div className="shrink-0 space-y-5">
      <Breadcrumb
        items={[
          ...(() => {
            const sel = projects?.find((p) => p.id === selectedProjectId);
            return sel ? [{ label: sel.name, to: `/projects/${sel.id}` }] : [];
          })(),
          { label: t('nav.pdf_measurements', 'PDF Measurements') },
        ]}
      />
      <PageHeader
        srTitle={t('nav.pdf_measurements', 'PDF Measurements')}
        subtitle={t('howto.takeoff.summary', { defaultValue: 'Measure lengths, areas and counts directly on a PDF drawing.' })}
        actions={
          <>
            <Button
              variant="secondary"
              icon={<GitCompare size={16} />}
              onClick={() => setShowCompare(true)}
              disabled={(serverDocuments?.length ?? 0) < 2}
              data-testid="takeoff-compare-button"
              title={t('takeoff_compare.compare_revisions', {
                defaultValue: 'Compare two takeoff PDFs with cost delta',
              })}
            >
              {t('takeoff_compare.compare_short', { defaultValue: 'Compare' })}
            </Button>
            <TakeoffIoMenu
              projectId={selectedProjectId}
              documents={serverDocuments ?? []}
              currentDocumentId={activeDocId}
              onChanged={() => void refetchServerDocuments()}
            />
            <ModuleGuideButton content={takeoffGuide} onCta={() => setActiveTab('documents')} />
          </>
        }
      />

      <DismissibleInfo
        storageKey="takeoff"
        title={t('takeoff.intro_title', { defaultValue: 'Measure straight off the drawing' })}
        more={
          t('takeoff.intro_more', { defaultValue: '' })
            ? <IntroRichText text={t('takeoff.intro_more')} />
            : undefined
        }
        links={[
          { label: t('nav.boq', { defaultValue: 'Bill of Quantities' }), onClick: () => navigate('/boq') },
          { label: t('nav.quantities', { defaultValue: 'Quantity Takeoff' }), onClick: () => navigate('/quantities') },
        ]}
      >
        {t('takeoff.intro_body', {
          defaultValue:
            'Upload PDF drawings to measure areas, lengths and counts by hand, or let AI extract elements with quantities. Selected measurements flow straight into your BOQ and stay linked to the project cost and schedule.',
        })}
      </DismissibleInfo>

      <TabBar
        idPrefix="takeoff"
        ariaLabel={t('takeoff.tabs_aria', { defaultValue: 'Takeoff sections' })}
        activeId={activeTab}
        onChange={setActiveTab}
        tabs={[
          {
            id: 'measurements',
            label: t('takeoff.tab_measurements', 'Measurements'),
            icon: <Ruler size={16} aria-hidden />,
          },
          {
            id: 'documents',
            label: t('takeoff.tab_documents', 'Documents & AI'),
            icon: <Sparkles size={16} aria-hidden />,
            badge: filmstripDocuments.length > 0 ? (
              <Badge variant={activeTab === 'documents' ? 'blue' : 'neutral'} size="sm">
                {filmstripDocuments.length}
              </Badge>
            ) : undefined,
          },
          {
            id: 'scope',
            label: t('takeoff.scope.tab', { defaultValue: 'Scope list' }),
            icon: <ListChecks size={16} aria-hidden />,
          },
        ]}
      />
      </div>

      {/* Tab content */}
      {activeTab === 'scope' ? (
        <div
          role="tabpanel"
          id={tabPanelIds.panelId('scope')}
          aria-labelledby={tabPanelIds.tabId('scope')}
          className="mt-4 flex-1 min-h-0 overflow-y-auto overflow-x-hidden"
        >
          <ScopePanel projectId={selectedProjectId} />
        </div>
      ) : activeTab === 'documents' ? (
        <div
          role="tabpanel"
          id={tabPanelIds.panelId('documents')}
          aria-labelledby={tabPanelIds.tabId('documents')}
          className="mt-4 flex-1 min-h-0 overflow-y-auto overflow-x-hidden"
        >
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
            {/* Left: get drawings in, then the list of what is here. */}
            <div className="min-w-0 space-y-4">
              {/* Where the work stands, as one compact stepper. */}
              <ol className="flex flex-wrap items-center gap-x-1.5 gap-y-2" aria-label={t('takeoff.steps_aria', { defaultValue: 'Takeoff steps' })}>
                {workflowSteps.map((step, i) => (
                  <li key={step.num} className="flex items-center gap-1.5">
                    <span
                      className={clsx(
                        'inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium',
                        step.done
                          ? 'border-semantic-success/30 bg-semantic-success-bg text-semantic-success'
                          : 'border-border-light bg-surface-primary text-content-secondary',
                      )}
                    >
                      {step.done ? (
                        <CheckCircle2 size={14} aria-hidden />
                      ) : (
                        <span className="tabular-nums text-content-tertiary">{step.num}</span>
                      )}
                      {step.label}
                    </span>
                    {i < workflowSteps.length - 1 && (
                      <ChevronRight size={14} className="text-content-quaternary rtl:rotate-180" aria-hidden />
                    )}
                  </li>
                ))}
              </ol>

              {addToBOQSuccess && (
                <div className="flex items-center gap-2 rounded-xl border border-semantic-success/30 bg-semantic-success-bg px-3 py-2 animate-fade-in" role="status">
                  <CheckCircle2 size={16} className="shrink-0 text-semantic-success" />
                  <p className="text-sm font-medium text-semantic-success">{addToBOQSuccess}</p>
                </div>
              )}
              {uploadErrorToast && (
                <div className="flex items-center gap-2 rounded-xl border border-semantic-error/30 bg-semantic-error-bg px-3 py-2 animate-fade-in" role="alert">
                  <AlertTriangle size={16} className="shrink-0 text-semantic-error" />
                  <p className="flex-1 text-sm font-medium text-semantic-error">{uploadErrorToast}</p>
                  <button
                    type="button"
                    aria-label={t('common.dismiss', { defaultValue: 'Dismiss' })}
                    onClick={() => setUploadErrorToast(null)}
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded-sm text-semantic-error transition-colors hover:bg-surface-primary/60"
                  >
                    <X size={14} />
                  </button>
                </div>
              )}

              {/* Upload area */}
              <div className="space-y-2" data-guide="takeoff-upload">
                <DropZone onFilesSelected={handleFilesSelected} disabled={false} />
                {selectedProjectId && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      icon={<FolderOpen size={14} />}
                      onClick={() => setShowProjectFilePicker(true)}
                      data-testid="takeoff-open-from-project-files"
                    >
                      {t('project_files.open_from_project', {
                        defaultValue: 'Open from project files',
                      })}
                    </Button>
                    <span className="text-xs text-content-tertiary">
                      {t('takeoff.project_files_hint', { defaultValue: 'Reuse a drawing already in this project, no second upload.' })}
                    </span>
                  </div>
                )}
                <DesignOffer variant="drawings" />
              </div>

              <ProjectFilePicker
                open={showProjectFilePicker}
                onClose={() => setShowProjectFilePicker(false)}
                projectId={selectedProjectId}
                accepted={PDF_TAKEOFF_FORMATS}
                // Takeoff keeps its own sheets, so "project files" has to mean both
                // stores here or the dialog cannot find the plan this very module
                // has open.
                moduleKinds={TAKEOFF_PICKER_KINDS}
                onPick={handlePickProjectFile}
                busyId={pickingFileId}
              />

              {/* Uploaded documents: server list merged with local uploads, so
                  an upload survives a reload and a failed one keeps its retry. */}
              <section aria-labelledby="takeoff-docs-heading">
                <div className="mb-2 flex h-8 items-center gap-2">
                  <h2 id="takeoff-docs-heading" className="oe-section-title">
                    {t('takeoff.uploaded_documents', 'Uploaded Documents')}
                  </h2>
                  {filmstripDocuments.length > 0 && (
                    <span className="text-sm tabular-nums text-content-tertiary">{filmstripDocuments.length}</span>
                  )}
                </div>
                {serverDocumentsError && filmstripDocuments.length === 0 ? (
                  <ErrorState
                    compact
                    title={t('takeoff.documents_load_failed', { defaultValue: 'Could not load the drawings of this project.' })}
                    hint={t('takeoff.documents_load_failed_hint', { defaultValue: 'Check the connection and try again.' })}
                    onRetry={() => void refetchServerDocuments()}
                  />
                ) : serverDocumentsLoading && filmstripDocuments.length === 0 ? (
                  <div className="space-y-2" aria-busy="true">
                    {[0, 1, 2].map((i) => (
                      <Skeleton key={i} height={56} className="w-full" rounded="lg" />
                    ))}
                  </div>
                ) : filmstripDocuments.length === 0 ? (
                  <div className="flex items-start gap-3 rounded-xl border border-border-light bg-surface-primary px-4 py-3">
                    <FileSearch size={16} className="mt-0.5 shrink-0 text-content-tertiary" aria-hidden />
                    <div>
                      <p className="text-sm font-medium text-content-primary">
                        {t('takeoff.no_documents', 'No documents uploaded')}
                      </p>
                      <p className="mt-0.5 text-xs text-content-tertiary">
                        {t('takeoff.no_documents_description', 'Upload PDF construction drawings above. AI will extract walls, slabs, doors, and other elements with quantities.')}
                      </p>
                    </div>
                  </div>
                ) : (
                  <ul className="space-y-2">
                    {filmstripDocuments.map((doc) => (
                      <DocumentCard
                        key={doc.id}
                        doc={doc}
                        active={doc.id === activeDocId}
                        onAnalyze={handleAnalyze}
                        onExtractTables={handleExtractTables}
                        onRemove={handleRemoveDocument}
                        onRetry={retryFilesRef.current.has(doc.id) ? handleRetryUpload : undefined}
                        onToggleElement={handleToggleElement}
                        onSelectAll={handleSelectAll}
                        onDeselectAll={handleDeselectAll}
                        onAddToBOQ={handleAddToBOQ}
                        onView={handleOpenDocInViewer}
                        boqSelected={hasBoqSelected}
                        aiConnected={aiConnected}
                      />
                    ))}
                  </ul>
                )}
              </section>
            </div>

            {/* Right: where results go, AI readiness, manual entry. */}
            <aside className="min-w-0 space-y-4">
              {/* AI provider readiness: hidden while the settings query loads so
                  it never flashes "connect" at someone who already has a key. */}
              {!aiSettingsQuery.isLoading && <AiTakeoffNotice connected={aiConnected} />}

              <Card padding="sm" className="space-y-3">
                <h2 className="oe-overline">
                  {t('takeoff.target_title', { defaultValue: 'Send quantities to' })}
                </h2>
                {projectsLoading ? (
                  <Skeleton height={32} className="w-full" rounded="md" />
                ) : (
                  <SelectDropdown
                    label={t('takeoff.select_project', 'Project')}
                    value={selectedProjectId}
                    onChange={handleProjectChange}
                    options={projectOptions}
                    placeholder={t('takeoff.select_project_placeholder', 'Choose a project...')}
                  />
                )}
                {boqsLoading ? (
                  <Skeleton height={32} className="w-full" rounded="md" />
                ) : (
                  <SelectDropdown
                    label={t('takeoff.select_boq', 'Bill of Quantities')}
                    value={selectedBoqId}
                    onChange={handleBoqChange}
                    options={boqOptions}
                    placeholder={
                      selectedProjectId
                        ? t('takeoff.select_boq_placeholder', 'Choose a BOQ...')
                        : t('takeoff.select_project_first', 'Select a project first')
                    }
                  />
                )}
                {!hasBoqSelected && (
                  <p className="text-xs text-content-tertiary">
                    {t('takeoff.boq_hint', 'Select to add items to BOQ')}
                  </p>
                )}
              </Card>

              <Card padding="sm" className="space-y-3">
                <div>
                  <h2 className="oe-card-title">
                    {t('takeoff.quick_measurements', 'Quick Measurements')}
                  </h2>
                  <p className="mt-0.5 text-xs text-content-tertiary">
                    {t('takeoff.quick_measurements_desc', 'Add quantities manually without PDF')}
                  </p>
                </div>
                <QuickMeasurementForm onAdd={handleQuickMeasurement} disabled={!hasBoqSelected} />
                {!hasBoqSelected && (
                  <p className="flex items-center gap-1.5 text-xs text-content-tertiary">
                    <AlertTriangle size={12} className="shrink-0" />
                    {t(
                      'takeoff.select_boq_to_add',
                      'Select a project and BOQ above to add measurements.',
                    )}
                  </p>
                )}
              </Card>
            </aside>
          </div>
        </div>
      ) : (
        // Measurements tab panel. The page root is a definite-height flex
        // column, so this panel claims the leftover height with `flex-1 min-h-0`
        // and the viewer fills and scrolls internally (#341).
        <div
          className="mt-4 flex flex-1 min-h-0 flex-col overflow-x-hidden"
          role="tabpanel"
          id={tabPanelIds.panelId('measurements')}
          aria-labelledby={tabPanelIds.tabId('measurements')}
        >
            {deepLinkNotFound && !viewerDoc ? (
              <div
                className="flex flex-1 items-start justify-center rounded-xl border border-border-light bg-surface-primary"
                data-testid="takeoff-deeplink-not-found"
              >
                <EmptyState
                  icon={<AlertTriangle size={24} className="text-semantic-warning" strokeWidth={1.75} />}
                  title={t('takeoff.deeplink_not_found_title', { defaultValue: 'Document not found' })}
                  description={t('takeoff.deeplink_not_found_desc', {
                    defaultValue:
                      "The annotation references a document that isn't in this project's takeoff library. It may have been deleted or belong to a different project.",
                  })}
                  action={
                    <Button variant="secondary" icon={<ArrowLeft size={16} aria-hidden />} onClick={() => navigate('/markups')}>
                      {t('takeoff.back_to_markups', { defaultValue: 'Back to Markups' })}
                    </Button>
                  }
                />
              </div>
            ) : (
              <Suspense
                fallback={
                  <div className="flex flex-1 min-h-[320px] flex-col overflow-hidden rounded-xl border border-border-light bg-surface-primary" aria-busy="true">
                    <div className="flex h-11 items-center gap-2 border-b border-border-light px-2">
                      <Skeleton height={28} className="w-48" rounded="md" />
                      <Skeleton height={28} className="w-52" rounded="md" />
                    </div>
                    <div className="flex-1 bg-surface-secondary" />
                  </div>
                }
              >
                <div className="flex flex-1 min-h-0 gap-3">
                <ProjectFilesRail
                  files={railFiles}
                  activeId={viewerDoc?.id ?? activeDocId}
                  isLoading={serverDocumentsLoading || otherDrawings.isLoading}
                  storageKey="oe_takeoff_files_rail_collapsed"
                  onOpen={(f) => {
                    const other = otherDrawings.items.find((o) => o.id === f.id);
                    if (other) navigate(other.href);
                    else handleOpenDocInViewer(f.id);
                  }}
                  onUpload={() => filmstripUploadRef.current?.click()}
                  uploadLabel={t('takeoff.upload_pdf', 'Upload PDF')}
                  onBrowseProjectFiles={selectedProjectId ? () => setShowProjectFilePicker(true) : undefined}
                />
                <div className="flex min-w-0 flex-1 min-h-0 flex-col">
                <TakeoffViewerModule
                  // Key by the open document id so switching documents REMOUNTS
                  // the viewer (issue #281). Without this the component instance
                  // is reused and the previous document's in-memory measurements
                  // bleed onto the newly opened one. The unmount runs the
                  // persistence hook's teardown flush, so the document being left
                  // is saved before the new one loads.
                  key={viewerDoc?.id ?? 'no-doc'}
                  initialPdfUrl={viewerDoc?.url}
                  initialPdfName={viewerDoc?.name}
                  initialDocumentId={viewerDoc?.id}
                  initialMeasurementId={initialMeasurementId}
                  // Scoped to the document deep-linked at mount only - the
                  // viewer remounts (new `key`) on document switch, so an
                  // unscoped page would otherwise leak onto the next
                  // document opened in this session (issue #386).
                  initialPage={
                    viewerDoc && viewerDoc.id === deepLinkedDocIdRef.current
                      ? (initialPage ?? undefined)
                      : undefined
                  }
                  onPageChange={handleViewerPageChange}
                  recentDocuments={serverDocuments}
                  onOpenRecentDocument={handleOpenDocInViewer}
                  documentSwitcher={
                    <TakeoffDocSwitcher
                      documents={filmstripDocuments}
                      activeDocId={activeDocId}
                      isLoading={serverDocumentsLoading}
                      onSelectDoc={handleOpenDocInViewer}
                      onDeleteDoc={handleRemoveDocument}
                      onUploadNew={() => filmstripUploadRef.current?.click()}
                      onOpenProjectFiles={selectedProjectId ? () => setShowProjectFilePicker(true) : undefined}
                    />
                  }
                />
                </div>
                </div>
              </Suspense>
            )}

          {/* Hidden file input behind the switcher's Upload PDF. */}
          <input
            ref={filmstripUploadRef}
            type="file"
            accept="application/pdf,.pdf"
            multiple
            className="hidden"
            onChange={(e) => {
              const files = Array.from(e.target.files || []).filter(
                (f) =>
                  (f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf')) &&
                  f.size <= MAX_FILE_SIZE_BYTES,
              );
              if (files.length > 0) handleFilesSelected(files);
              if (filmstripUploadRef.current) filmstripUploadRef.current.value = '';
            }}
          />
          {activeTab === 'measurements' && (
            <ProjectFilePicker
              open={showProjectFilePicker}
              onClose={() => setShowProjectFilePicker(false)}
              projectId={selectedProjectId}
              accepted={PDF_TAKEOFF_FORMATS}
              moduleKinds={TAKEOFF_PICKER_KINDS}
              onPick={handlePickProjectFile}
              busyId={pickingFileId}
            />
          )}
        </div>
      )}

      {/* Revision compare with cost delta (Item 17) */}
      {selectedProjectId && (
        <PdfCompareDrawer
          open={showCompare}
          onClose={() => setShowCompare(false)}
          projectId={selectedProjectId}
          documents={serverDocuments ?? []}
          currentDocumentId={activeDocId}
        />
      )}
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}
