// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useCallback, useRef, useEffect, useMemo } from 'react';
import { NamingRefusalNotice } from '@/features/cde/NamingRefusalNotice';
import { namingRefusalFrom, renamedFile, type NamingRefusal } from '@/features/cde/naming';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Upload, FileText, Image, FileSpreadsheet, File, Trash2, Download,
  Search, X, Loader2, FolderOpen, ChevronDown, HardDrive, Eye,
  MoreHorizontal, Pencil, Tag, Ruler, Send, GitBranch, Table2,
} from 'lucide-react';
import { Button, Badge, EmptyState, Breadcrumb, RecoveryCard, ViewInBIMButton, ModuleGuideButton, TabBar } from '@/shared/ui';
import { RequiresProject } from '@/shared/auth/RequiresProject';
import SimilarItemsPanel from '@/shared/ui/SimilarItemsPanel';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { apiGet, apiDelete, apiPatch, downloadWithAuth, isTruncated, type Page } from '@/shared/lib/api';
import { downloadDocumentBlob } from './api';
import { DocumentRevisionsDialog } from './DocumentRevisionsDialog';
import { DocumentTablesPanel } from '../document-tables/DocumentTablesPanel';
import { isTableSource } from '../document-tables/mapping';
import { TruncationNotice } from '@/shared/ui/TruncationNotice';
import { uuid } from '@/shared/lib/browser';
import { useToastStore } from '@/stores/useToastStore';
import { useAuthStore } from '@/stores/useAuthStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useUploadQueueStore } from '@/stores/useUploadQueueStore';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { listSessions } from '../cad-explorer/api';
import { fetchBIMModels } from '../bim/api';
import { fetchDrawings } from '../dwg-takeoff/api';
import { takeoffApi } from '../takeoff/api';
import { documentsGuide } from './documentsGuide';
import { fmtFixed } from '@/shared/lib/formatters';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { useNameCollator } from '@/shared/lib/collator';
import { PageHeader } from '@/shared/ui/PageHeader';
import { DocumentChatPanel } from '@/features/erp-chat/DocumentChat/DocumentChatPanel';

/* ── Types ───────────────────────────────────────────────────────────── */

interface DocItem {
  id: string;
  name: string;
  description: string;
  category: string;
  file_size: number;
  mime_type: string;
  version: number;
  uploaded_by: string;
  tags: string[];
  created_at: string;
  revision_code?: string | null;
  is_current_revision?: boolean | null;
  drawing_number?: string | null;
  cde_state?: 'wip' | 'shared' | 'published' | 'archived' | null;
  suitability_code?: string | null;
  metadata?: {
    source_module?: string;
    source_id?: string;
    [key: string]: unknown;
  };
}

type SortField = 'date' | 'name' | 'size';

const CATEGORIES = ['all', 'drawing', 'contract', 'specification', 'photo', 'correspondence', 'reality_capture', 'other'] as const;

const CDE_STATE_COLORS: Record<string, 'warning' | 'blue' | 'success' | 'neutral'> = {
  wip: 'warning',
  shared: 'blue',
  published: 'success',
  archived: 'neutral',
};

/* ── Helpers ─────────────────────────────────────────────────────────── */

/**
 * Map a raw backend error message for a blocked ISO 19650 CDE transition
 * onto a clear, translatable i18n key.
 *
 * The Documents PATCH path enforces the same forward-only lifecycle and
 * role/signature gates as the dedicated CDE-container endpoint, so a
 * promotion that the rules reject comes back as an English ``detail``
 * string ("Invalid CDE state transition: ...", "Insufficient role: ...",
 * "Gate B (SHARED -> PUBLISHED) requires approver_signature",
 * "Suitability code 'A1' is not allowed in state 'shared' ..."). Rather
 * than dump that raw string in a toast, classify it so the user sees a
 * localized, actionable message. Returns ``null`` when the error is not a
 * CDE-transition error so the caller can fall back to the generic toast.
 */
function cdeTransitionErrorKey(message: string): string | null {
  const m = message.toLowerCase();
  if (m.includes('not allowed in state') || m.includes('suitability code')) {
    return 'documents.cde_suitability_invalid';
  }
  if (m.includes('requires approver_signature') || m.includes('approver signature')) {
    return 'documents.cde_signature_required';
  }
  if (m.includes('insufficient role') || m.includes('cannot pass gate')) {
    return 'documents.cde_role_denied';
  }
  if (m.includes('invalid cde state transition') || m.includes('is not allowed. allowed')) {
    return 'documents.cde_transition_blocked';
  }
  return null;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${fmtFixed(bytes / 1024, 1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${fmtFixed(bytes / (1024 * 1024), 1)} MB`;
  return `${fmtFixed(bytes / (1024 * 1024 * 1024), 2)} GB`;
}

/**
 * Returns an icon + background wrapper class tuned per file type so cards
 * have visually consistent, color-coded file-type chips (matches the
 * pattern used on the BIM landing + Data Explorer pages).
 */
function fileIcon(mime: string, name?: string) {
  const lower = (name ?? '').toLowerCase();
  if (mime.includes('pdf') || lower.endsWith('.pdf')) {
    return <FileText size={16} className="text-semantic-error" />;
  }
  if (mime.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|tiff?)$/.test(lower)) {
    return <Image size={16} className="text-semantic-success" />;
  }
  if (mime.includes('sheet') || mime.includes('excel') || mime.includes('csv') || /\.(xlsx?|csv)$/.test(lower)) {
    return <FileSpreadsheet size={16} className="text-semantic-success" />;
  }
  if (/\.(dwg|dxf)$/.test(lower)) {
    return <File size={16} className="text-orange-500" />;
  }
  if (/\.(rvt|ifc|nwd|nwc)$/.test(lower)) {
    return <File size={16} className="text-blue-500" />;
  }
  return <File size={16} className="text-content-tertiary" />;
}

/** Tailwind background class for a file-type badge/avatar, paired with the icon. */
function fileIconBg(mime: string, name?: string): string {
  const lower = (name ?? '').toLowerCase();
  if (mime.includes('pdf') || lower.endsWith('.pdf')) return 'bg-semantic-error-bg';
  if (mime.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|tiff?)$/.test(lower)) return 'bg-semantic-success-bg';
  if (mime.includes('sheet') || mime.includes('excel') || mime.includes('csv') || /\.(xlsx?|csv)$/.test(lower)) return 'bg-semantic-success-bg';
  if (/\.(dwg|dxf)$/.test(lower)) return 'bg-orange-50 dark:bg-orange-950/20';
  if (/\.(rvt|ifc|nwd|nwc)$/.test(lower)) return 'bg-blue-50 dark:bg-blue-950/20';
  return 'bg-surface-secondary';
}

function isPreviewable(mime: string): 'pdf' | 'image' | 'video' | 'audio' | null {
  if (mime.includes('pdf')) return 'pdf';
  if (mime.startsWith('image/')) return 'image';
  if (mime.startsWith('video/')) return 'video';
  if (mime.startsWith('audio/')) return 'audio';
  return null;
}

/** Returns true when a document card should be clickable (previewable OR CAD/BIM navigable). */
function isCardClickable(doc: DocItem): boolean {
  if (isPreviewable(doc.mime_type)) return true;
  const sourceModule = doc.metadata?.source_module;
  if (
    sourceModule === 'bim_hub' ||
    sourceModule === 'dwg_takeoff' ||
    sourceModule === 'takeoff'
  ) {
    return true;
  }
  const lower = doc.name.toLowerCase();
  return (
    lower.endsWith('.dwg') || lower.endsWith('.dxf') ||
    lower.endsWith('.rvt') || lower.endsWith('.ifc') ||
    lower.endsWith('.nwd') || lower.endsWith('.nwc')
  );
}

/** Returns the target module route for a document.
 *
 * Prefers ``metadata.source_module`` (set by cross-linking uploads in
 * BIM/DWG/Takeoff modules) over the filename extension. Falls back to
 * extension matching for legacy rows without source metadata.
 */
function routeForDocument(doc: DocItem): { path: string; module: 'takeoff' | 'dwg-takeoff' | 'bim' | 'preview' | 'download' } {
  const sourceModule = doc.metadata?.source_module;
  if (sourceModule === 'bim_hub') {
    return {
      path: `/bim?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`,
      module: 'bim',
    };
  }
  if (sourceModule === 'dwg_takeoff') {
    return {
      path: `/dwg-takeoff?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`,
      module: 'dwg-takeoff',
    };
  }
  if (sourceModule === 'takeoff') {
    return {
      path: `/takeoff?doc=${encodeURIComponent(doc.id)}&name=${encodeURIComponent(doc.name)}`,
      module: 'takeoff',
    };
  }

  const lower = doc.name.toLowerCase();
  if (lower.endsWith('.dwg') || lower.endsWith('.dxf')) {
    return {
      path: `/dwg-takeoff?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`,
      module: 'dwg-takeoff',
    };
  }
  if (lower.endsWith('.rvt') || lower.endsWith('.ifc') || lower.endsWith('.nwd') || lower.endsWith('.nwc')) {
    return {
      path: `/bim?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`,
      module: 'bim',
    };
  }
  if (doc.mime_type.includes('pdf') || lower.endsWith('.pdf')) {
    return { path: '', module: 'preview' };
  }
  // Images, video and audio open in the in-app preview modal (which renders
  // <img>/<video controls>/<audio controls>). Without this, a video card fell
  // through to a full-page navigation to the download endpoint, which serves
  // the file as an attachment - so the video downloaded instead of playing.
  if (isPreviewable(doc.mime_type)) {
    return { path: '', module: 'preview' };
  }
  return { path: `/api/v1/documents/${doc.id}/download`, module: 'download' };
}

function useDebounce<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

/* ── Inline BIM link icon for document cards ────────────────────────── */

/**
 * Lazily fetches BIM links for a single document and renders a compact
 * ViewInBIMButton when at least one link exists.  React Query caching
 * prevents redundant requests when the list re-renders.
 */
function DocBIMIcon({ docId }: { docId: string }) {
  const { data } = useQuery({
    queryKey: ['document-bim-links', docId],
    queryFn: () =>
      apiGet<{ items: Array<{ id: string; bim_element_id: string; document_id: string }> }>(
        `/v1/documents/bim-links/?document_id=${encodeURIComponent(docId)}`,
      ).catch(() => ({ items: [] })),
    enabled: !!docId,
    staleTime: 60_000,
  });

  const elementIds = useMemo(
    () => (data?.items ?? []).map((l) => l.bim_element_id),
    [data],
  );

  if (!elementIds.length) return null;

  return (
    <ViewInBIMButton
      elementIds={elementIds}
      iconSize={10}
      label=""
      className="inline-flex items-center gap-0.5 text-2xs text-oe-blue hover:text-oe-blue-text transition-colors"
    />
  );
}

/* ── Preview Modal ───────────────────────────────────────────────────── */

function PreviewModal({
  doc,
  onClose,
  projectId,
  initialTab,
}: {
  doc: DocItem;
  onClose: () => void;
  projectId?: string | null;
  initialTab?: 'preview' | 'tables';
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const kind = isPreviewable(doc.mime_type);
  const hasTables = !!projectId && isTableSource(doc.name, doc.mime_type);
  const [tab, setTab] = useState<'preview' | 'tables'>(initialTab ?? (kind ? 'preview' : 'tables'));

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [onClose]);

  // GET /documents/{id}/download reads only the bearer header, and an <img>,
  // <iframe>, <video> or <audio> fetching its src never sends one. Fetch the
  // bytes with the token and hand the element an object URL instead.
  const { data: previewUrl, isError: previewFailed } = useQuery({
    queryKey: ['document-preview-blob', doc.id],
    queryFn: async () => URL.createObjectURL(await downloadDocumentBlob(doc.id)),
    enabled: !!kind && tab === 'preview',
    staleTime: Infinity,
    gcTime: 0,
  });
  useEffect(
    () => () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    },
    [previewUrl],
  );

  // Reverse-direction lookup: every BIM element this document is linked to.
  // The endpoint may not exist on older deployments — we tolerate a 404 by
  // showing nothing instead of throwing.  Lazy-loaded only when the modal
  // is open so we don't hammer the API on every documents-list render.
  const { data: linkedElements } = useQuery({
    queryKey: ['document-bim-links', doc.id],
    queryFn: () =>
      apiGet<{ items: Array<{ id: string; bim_element_id: string; document_id: string }> }>(
        `/v1/documents/bim-links/?document_id=${encodeURIComponent(doc.id)}`,
      ).catch(() => ({ items: [] })),
    enabled: !!doc.id,
    staleTime: 30_000,
  });

  return (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/70 backdrop-blur-lg animate-fade-in"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={t('documents.preview_title', { defaultValue: 'Document preview' })}
    >
      <div
        className="relative w-full max-w-4xl max-h-[90vh] mx-4 rounded-xl bg-surface-elevated shadow-xl border border-border-light overflow-hidden flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3 border-b border-border-light bg-surface-primary">
          <div className="flex items-center gap-3 min-w-0">
            {fileIcon(doc.mime_type)}
            <h3 className="oe-card-title truncate">{doc.name}</h3>
            <span className="text-xs text-content-tertiary shrink-0">{formatSize(doc.file_size)}</span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => {
                downloadWithAuth(`/api/v1/documents/${doc.id}/download`, doc.name).catch(() => {});
              }}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary hover:text-oe-blue transition-colors"
              aria-label={t('documents.download', { defaultValue: 'Download' })}
            >
              <Download size={16} />
            </button>
            <button
              onClick={onClose}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary hover:text-content-primary transition-colors"
              aria-label={t('common.close', { defaultValue: 'Close' })}
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {hasTables && (
          <TabBar
            tabs={[
              ...(kind ? [{ id: 'preview' as const, label: t('documents.preview', { defaultValue: 'Preview' }) }] : []),
              { id: 'tables' as const, label: t('document_tables.tab', { defaultValue: 'Tables' }) },
            ]}
            activeId={tab}
            onChange={setTab}
            ariaLabel={t('documents.preview_title', { defaultValue: 'Document preview' })}
            className="px-5 bg-surface-primary"
          />
        )}

        {/* Content */}
        {tab === 'tables' && hasTables ? (
          <div className="flex-1 overflow-auto p-5 min-h-[400px]">
            <DocumentTablesPanel documentId={doc.id} projectId={projectId as string} />
          </div>
        ) : (
        <div className="flex-1 overflow-auto flex items-center justify-center bg-black/5 min-h-[400px]">
          {kind && !previewUrl ? (
            previewFailed ? (
              <p className="text-sm text-content-tertiary">
                {t('common.download_failed', { defaultValue: 'Download failed' })}
              </p>
            ) : (
              <Loader2 size={24} className="animate-spin text-content-tertiary" />
            )
          ) : kind === 'pdf' ? (
            <iframe
              src={previewUrl}
              title={doc.name}
              className="w-full h-[80vh]"
            />
          ) : kind === 'image' ? (
            <img
              src={previewUrl}
              alt={doc.name}
              className="max-w-full max-h-[80vh] object-contain"
            />
          ) : kind === 'video' ? (
            <video
              src={previewUrl}
              controls
              autoPlay
              className="max-w-full max-h-[80vh] bg-black"
            >
              {t('documents.video_unsupported', {
                defaultValue: 'Your browser cannot play this video.',
              })}
            </video>
          ) : kind === 'audio' ? (
            <audio
              src={previewUrl}
              controls
              className="w-full max-w-xl"
            >
              {t('documents.audio_unsupported', {
                defaultValue: 'Your browser cannot play this audio file.',
              })}
            </audio>
          ) : null}
        </div>
        )}

        {/* Semantic similarity — finds documents with related content
            across all projects (drawings about the same scope, RFIs on
            the same trade, etc.).  Cross-project default is on so the
            estimator gets cross-pollination from past work. */}
        <div className="border-t border-border-light px-5 py-3 bg-surface-primary shrink-0">
          <SimilarItemsPanel module="documents" id={doc.id} crossProject limit={5} />
        </div>

        {/* Linked BIM elements — appears at the bottom of the preview when
            this document has any DocumentBIMLink rows.  Click → opens the
            BIM viewer with the element preselected. */}
        {linkedElements && linkedElements.items.length > 0 && (
          <div className="border-t border-border-light px-5 py-3 bg-surface-primary shrink-0">
            <h4 className="oe-overline mb-2">
              {t('documents.linked_bim_elements', {
                defaultValue: 'Linked BIM elements',
              })}
              <span className="ms-2 text-content-quaternary normal-case font-normal">
                ({linkedElements.items.length})
              </span>
            </h4>
            <div className="flex flex-wrap gap-1">
              {linkedElements.items.slice(0, 12).map((link) => (
                <button
                  key={link.id}
                  type="button"
                  onClick={() => {
                    navigate(`/bim?element=${encodeURIComponent(link.bim_element_id)}`);
                    onClose();
                  }}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border-light text-2xs text-content-secondary hover:text-oe-blue hover:bg-oe-blue/5"
                  title={link.bim_element_id}
                >
                  <span className="font-mono text-2xs">
                    {link.bim_element_id.slice(0, 8)}
                  </span>
                </button>
              ))}
              {linkedElements.items.length > 12 && (
                <span className="text-2xs text-content-tertiary">
                  + {linkedElements.items.length - 12} more
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/* ── Sort Dropdown ───────────────────────────────────────────────────── */

function SortDropdown({
  value,
  onChange,
}: {
  value: SortField;
  onChange: (v: SortField) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  const labels: Record<SortField, string> = {
    date: t('documents.sort_date', { defaultValue: 'Date' }),
    name: t('documents.sort_name', { defaultValue: 'Name' }),
    size: t('documents.sort_size', { defaultValue: 'Size' }),
  };

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((p) => !p)}
        className="flex items-center gap-1.5 h-10 px-3 text-xs font-medium rounded-lg border border-border-light text-content-secondary hover:bg-surface-secondary transition-colors"
        aria-label={t('documents.sort_by', { defaultValue: 'Sort by' })}
        aria-expanded={open}
        aria-haspopup="listbox"
      >
        {t('documents.sort_by', { defaultValue: 'Sort by' })}: {labels[value]}
        <ChevronDown size={14} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div
          className="absolute right-0 top-full mt-1 w-36 rounded-lg border border-border-light bg-surface-elevated shadow-lg z-10 overflow-hidden"
          role="listbox"
          aria-label={t('documents.sort_options', { defaultValue: 'Sort options' })}
        >
          {(['date', 'name', 'size'] as SortField[]).map((field) => (
            <button
              key={field}
              role="option"
              aria-selected={value === field}
              onClick={() => { onChange(field); setOpen(false); }}
              className={`w-full text-left px-3 py-2 text-xs transition-colors ${
                value === field
                  ? 'bg-oe-blue-subtle/30 text-oe-blue-text font-medium'
                  : 'text-content-secondary hover:bg-surface-secondary'
              }`}
            >
              {labels[field]}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* ── Main Component ──────────────────────────────────────────────────── */

const INITIAL_EDIT_DOC_FORM = { category: '', description: '', tagInput: '', tags: [] as string[] };

export function DocumentsPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const activeProjectName = useProjectContextStore((s) => s.activeProjectName);

  const [query, setQuery] = useState('');
  const debouncedQuery = useDebounce(query, 300);
  const [category, setCategory] = useState('all');
  const [sortBy, setSortBy] = useState<SortField>('date');
  const [fileTypeFilter, setFileTypeFilter] = useState<'all' | 'pdf' | 'dwg' | 'ifc' | 'rvt' | 'other'>('all');
  const [revisionFilter, setRevisionFilter] = useState<'all' | 'latest' | 'versioned'>('all');
  const [dragOver, setDragOver] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<DocItem | null>(null);
  const [previewTab, setPreviewTab] = useState<'preview' | 'tables' | undefined>(undefined);
  const [revisionsDoc, setRevisionsDoc] = useState<DocItem | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [renameDoc, setRenameDoc] = useState<{ id: string; name: string } | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [editDoc, setEditDoc] = useState<DocItem | null>(null);
  const [editForm, setEditForm] = useState(INITIAL_EDIT_DOC_FORM);
  const menuRef = useRef<HTMLDivElement>(null);

  // Upload state (progress shown in FloatingQueuePanel)

  const fileInputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const projectId = activeProjectId;

  /* ── Deep-link auto-preview ─────────────────────────────────────────────
   * Cmd+Shift+K global semantic search and other deep links land here
   * with `?id=<document_id>` — open the matching document in the preview
   * modal as soon as it loads.  Cleans up the param afterwards so a
   * page refresh doesn't keep re-opening the modal. */
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkDocId = searchParams.get('id');

  /* ── Data fetching ──────────────────────────────────────────────────── */

  const { data: documentPage, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['documents', projectId, category, debouncedQuery],
    queryFn: () => {
      const params = new URLSearchParams();
      if (projectId) params.set('project_id', projectId);
      if (category !== 'all') params.set('category', category);
      if (debouncedQuery.trim()) params.set('search', debouncedQuery.trim());
      return apiGet<Page<DocItem>>(`/v1/documents/?${params.toString()}`);
    },
    enabled: !!projectId,
  });
  // The server page. Everything below reads the rows; the register itself
  // reads `documentPage` so the count it prints is the register's, not the
  // page's.
  const documents = documentPage?.items;

  // Open the deep-linked document in the preview modal as soon as it
  // appears in the list.  We clear the `?id=` query param immediately
  // afterwards so a refresh doesn't keep re-opening the modal.
  useEffect(() => {
    if (!deepLinkDocId || !documents) return;
    const target = documents.find((d) => d.id === deepLinkDocId);
    if (target) {
      setPreviewDoc(target);
      const next = new URLSearchParams(searchParams);
      next.delete('id');
      setSearchParams(next, { replace: true });
    }
  }, [deepLinkDocId, documents, searchParams, setSearchParams]);

  /* ── CAD/BIM models (saved sessions) ─────────────────────────────────── */

  // Show ALL CAD sessions (including ones without project_id)
  const { data: cadSessions = [] } = useQuery({
    queryKey: ['cad-saved-sessions'],
    queryFn: () => listSessions(),
  });

  /* ── Cross-module project files ──────────────────────────────────────
   * Documents module mirrors files uploaded via other modules so the
   * user has a single "everything for this project" view.  Each card
   * deep-links back to its native module on click. */
  const { data: bimModelsData } = useQuery({
    queryKey: ['bim-models', projectId],
    queryFn: () => fetchBIMModels(projectId ?? ''),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const bimModels = bimModelsData?.items ?? [];
  const { data: dwgDrawings = [] } = useQuery({
    queryKey: ['dwg-drawings', projectId],
    queryFn: () => fetchDrawings(projectId ?? ''),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const { data: takeoffDocs = [] } = useQuery({
    queryKey: ['takeoff-documents', projectId],
    queryFn: () => takeoffApi.listDocuments(projectId ?? undefined),
    enabled: !!projectId,
    staleTime: 60_000,
  });

  /* ── Sorted documents ───────────────────────────────────────────────── */

  /**
   * Classify a document into a file-type bucket used by the client-side
   * type filter.  Works off both MIME and filename extension for reliability
   * against documents with generic application/octet-stream mime types.
   */
  const classifyFileType = useCallback(
    (doc: DocItem): 'pdf' | 'dwg' | 'ifc' | 'rvt' | 'other' => {
      const mime = doc.mime_type.toLowerCase();
      const lower = doc.name.toLowerCase();
      if (mime.includes('pdf') || lower.endsWith('.pdf')) return 'pdf';
      if (/\.(dwg|dxf)$/.test(lower)) return 'dwg';
      if (lower.endsWith('.ifc')) return 'ifc';
      if (lower.endsWith('.rvt')) return 'rvt';
      return 'other';
    },
    [],
  );

  const compareNames = useNameCollator();

  const sortedDocuments = useMemo(() => {
    const docs = documents ?? [];
    // Group by name to compute version counts for the revision filter
    const versionCountByName = new Map<string, number>();
    for (const d of docs) {
      versionCountByName.set(d.name, (versionCountByName.get(d.name) ?? 0) + 1);
    }
    // Track latest document per name (highest version, tie-break by most recent created_at)
    const latestByName = new Map<string, DocItem>();
    for (const d of docs) {
      const current = latestByName.get(d.name);
      if (!current) {
        latestByName.set(d.name, d);
        continue;
      }
      if (
        d.version > current.version ||
        (d.version === current.version &&
          new Date(d.created_at).getTime() > new Date(current.created_at).getTime())
      ) {
        latestByName.set(d.name, d);
      }
    }

    const filtered = docs.filter((d) => {
      if (fileTypeFilter !== 'all' && classifyFileType(d) !== fileTypeFilter) return false;
      if (revisionFilter === 'latest' && latestByName.get(d.name)?.id !== d.id) return false;
      if (revisionFilter === 'versioned' && (versionCountByName.get(d.name) ?? 1) < 2) return false;
      return true;
    });

    return filtered.sort((a, b) => {
      switch (sortBy) {
        case 'name':
          return compareNames(a.name, b.name);
        case 'size':
          return b.file_size - a.file_size;
        case 'date':
        default:
          return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
      }
    });
  }, [documents, sortBy, fileTypeFilter, revisionFilter, classifyFileType, compareNames]);

  /* ── Stats ──────────────────────────────────────────────────────────── */

  const stats = useMemo(() => {
    const docs = documents ?? [];
    // `count` is the register's, from the server. `totalSize` can only be
    // summed over the rows we hold, so it is rendered only when this page is
    // the whole register - a byte total that silently means "of the first 50"
    // is worse than no byte total.
    const totalSize = docs.reduce((sum, d) => sum + d.file_size, 0);
    return { count: documentPage?.total ?? docs.length, totalSize };
  }, [documents, documentPage]);

  /* ── Delete mutation ────────────────────────────────────────────────── */

  const deleteMutation = useMutation({
    mutationFn: (id: string) => apiDelete(`/v1/documents/${id}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['documents'] });
      addToast({ type: 'success', title: t('documents.deleted', { defaultValue: 'Document deleted successfully' }) });
      setConfirmDeleteId(null);
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('documents.delete_failed', { defaultValue: 'Failed to delete document' }), message: err.message });
      setConfirmDeleteId(null);
    },
  });

  /* ── Upload handler (background queue) ───────────────────────────────── */

  const addQueueTask = useUploadQueueStore((s) => s.addTask);
  const updateQueueTask = useUploadQueueStore((s) => s.updateTask);

  // Files the naming mask refused, kept so the user can retry under the suggested name.
  const [namingRefusals, setNamingRefusals] = useState<{ id: string; file: File; refusal: NamingRefusal }[]>([]);

  const handleUpload = useCallback(async (files: FileList | File[]) => {
    if (!projectId) {
      addToast({
        type: 'error',
        title: t('requiresProject.title'),
        message: t('documents.select_project_first', { defaultValue: 'Please select a project first before uploading.' }),
      });
      return;
    }

    const fileArray = Array.from(files);
    if (fileArray.length === 0) return;

    // No client-side size cap.
    const validFiles = fileArray;
    if (validFiles.length === 0) return;

    const token = useAuthStore.getState().accessToken;
    const cat = category === 'all' ? 'other' : category;

    // Add each file to the global queue and upload in background
    for (const file of validFiles) {
      const taskId = uuid();

      addQueueTask({
        id: taskId,
        type: 'file_upload',
        filename: file.name,
        status: 'processing',
        progress: 0,
        message: t('documents.uploading', { defaultValue: 'Uploading...' }),
      });

      // Fire-and-forget: upload runs in background
      (async () => {
        try {
          const formData = new FormData();
          formData.append('file', file);

          const headers: Record<string, string> = { 'X-DDC-Client': 'OE/1.0' };
          if (token) headers['Authorization'] = `Bearer ${token}`;

          // Simulate progress based on file size
          const estimatedMs = Math.max(2000, (file.size / (1024 * 1024)) * 500);
          const progressTimer = setInterval(() => {
            const task = useUploadQueueStore.getState().tasks.find((t) => t.id === taskId);
            if (task && task.status === 'processing' && task.progress < 90) {
              updateQueueTask(taskId, { progress: task.progress + 5 });
            }
          }, estimatedMs / 18);

          const response = await fetch(
            `/api/v1/documents/upload/?project_id=${projectId}&category=${cat}`,
            { method: 'POST', headers, body: formData },
          );

          clearInterval(progressTimer);

          if (!response.ok) {
            let detail = file.name;
            let body: unknown = null;
            try { body = await response.json(); } catch { /* */ }
            const refusal = namingRefusalFrom(body);
            if (refusal) {
              detail = t('cde.naming.refused', {
                defaultValue: '"{{name}}" does not follow the naming mask.',
                name: file.name,
              });
              setNamingRefusals((prev) => [...prev, { id: taskId, file, refusal }]);
            } else {
              const d = (body as { detail?: unknown } | null)?.detail;
              if (typeof d === 'string' && d) detail = d;
            }
            updateQueueTask(taskId, { status: 'error', error: detail, completedAt: Date.now() });
          } else {
            updateQueueTask(taskId, {
              status: 'completed',
              progress: 100,
              message: t('documents.uploaded', { defaultValue: 'Uploaded' }),
              completedAt: Date.now(),
            });
            queryClient.invalidateQueries({ queryKey: ['documents'] });
          }
        } catch (err) {
          updateQueueTask(taskId, {
            status: 'error',
            error: err instanceof Error ? err.message : 'Upload failed',
            completedAt: Date.now(),
          });
        }
      })();
    }

    addToast({
      type: 'info',
      title: t('documents.upload_queued', { defaultValue: '{{count}} file(s) queued for upload', count: validFiles.length }),
    });

    // Reset input so re-selecting the same file works
    if (fileInputRef.current) fileInputRef.current.value = '';
  }, [projectId, category, addToast, t, queryClient, addQueueTask, updateQueueTask]);

  /* ── Drag & Drop ────────────────────────────────────────────────────── */

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
  }, []);

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    if (e.dataTransfer.files.length > 0) handleUpload(e.dataTransfer.files);
  }, [handleUpload]);

  /* ── Card click handler ─────────────────────────────────────────────── */

  const handleCardClick = useCallback((doc: DocItem) => {
    const route = routeForDocument(doc);
    if (route.module === 'dwg-takeoff' || route.module === 'bim') {
      navigate(route.path);
      return;
    }
    if (route.module === 'preview') {
      setPreviewDoc(doc);
      return;
    }
    // Fallback — download in-place (same tab preserves auth).
    window.location.href = route.path;
  }, [navigate]);

  /* ── Close preview ──────────────────────────────────────────────────── */

  const handleClosePreview = useCallback(() => {
    setPreviewDoc(null);
    setPreviewTab(undefined);
  }, []);

  // Close dropdown menu on outside click
  useEffect(() => {
    if (!openMenuId) return;
    const handler = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuId(null);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [openMenuId]);

  // Rename mutation
  const renameMutation = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) =>
      apiPatch<unknown, { name: string }>(`/v1/documents/${id}`, { name }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['documents'] });
      addToast({ type: 'success', title: t('documents.renamed', { defaultValue: 'Document renamed successfully' }) });
      setRenameDoc(null);
    },
    onError: (err: Error) => {
      addToast({ type: 'error', title: t('documents.rename_failed', { defaultValue: 'Failed to rename document' }), message: err.message });
    },
  });

  // Edit properties mutation
  const editMutation = useMutation({
    mutationFn: ({ id, ...fields }: { id: string; category?: string; description?: string; tags?: string[]; cde_state?: string; suitability_code?: string }) =>
      apiPatch<unknown, Record<string, unknown>>(`/v1/documents/${id}`, fields),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['documents'] });
      addToast({ type: 'success', title: t('documents.properties_saved', { defaultValue: 'Document properties saved successfully' }) });
      setEditDoc(null);
    },
    onError: (err: Error) => {
      // A rejected ISO 19650 CDE state change (forward-only lifecycle, role
      // gate, signature gate, or out-of-state suitability code) comes back as
      // a 400 with an English detail string. Classify it so the user sees a
      // clear, localized reason instead of the raw backend text.
      const cdeKey = cdeTransitionErrorKey(err.message);
      if (cdeKey) {
        addToast({ type: 'error', title: t('documents.cde_transition_title', { defaultValue: 'Transition not allowed' }), message: t(cdeKey, { defaultValue: err.message }) });
        return;
      }
      addToast({ type: 'error', title: t('documents.save_failed', { defaultValue: 'Failed to save document properties' }), message: err.message });
    },
  });

  const openEditDialog = useCallback((doc: DocItem) => {
    setEditDoc(doc);
    setEditForm({
      category: doc.category,
      description: doc.description || '',
      tagInput: '',
      tags: doc.tags || [],
    });
  }, []);

  const handleAddTag = useCallback(() => {
    const tag = editForm.tagInput.trim();
    if (tag && !editForm.tags.includes(tag)) {
      setEditForm((prev) => ({ ...prev, tags: [...prev.tags, tag], tagInput: '' }));
    }
  }, [editForm.tagInput, editForm.tags]);

  const handleRemoveTag = useCallback((tag: string) => {
    setEditForm((prev) => ({ ...prev, tags: prev.tags.filter((t) => t !== tag) }));
  }, []);

  /* Project gate */

  if (!projectId) {
    return (
      <div className="w-full px-5 py-4 space-y-4 animate-fade-in">
        <Breadcrumb items={[{ label: t('nav.dashboard', 'Dashboard'), to: '/' }, { label: t('nav.documents', 'Documents') }]} />
        <RequiresProject
          emptyHint={t('documents.select_project_hint', { defaultValue: 'Use the project switcher in the header to select a project first.' })}
        >{null}</RequiresProject>
      </div>
    );
  }

  return (
    <div
      className="space-y-5 animate-fade-in"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <Breadcrumb items={[
        { label: t('nav.dashboard', 'Dashboard'), to: '/' },
        { label: t('nav.documents', 'Documents') },
        ...(activeProjectName ? [{ label: activeProjectName }] : []),
      ]} />

      {/* No-project warning removed: the early return above already handles !projectId */}

      {namingRefusals.length > 0 && (
        <div className="space-y-2">
          {namingRefusals.map((r) => (
            <NamingRefusalNotice
              key={r.id}
              refusal={r.refusal}
              onDismiss={() => setNamingRefusals((prev) => prev.filter((x) => x.id !== r.id))}
              onUseSuggestion={(name) => {
                setNamingRefusals((prev) => prev.filter((x) => x.id !== r.id));
                void handleUpload([renamedFile(r.file, name)]);
              }}
            />
          ))}
        </div>
      )}

      {/* ── Header ──────────────────────────────────────────────────────── */}
      <PageHeader
        srTitle={t('documents.title', { defaultValue: 'Documents' })}
        subtitle={t('documents.subtitle', { defaultValue: 'Upload and manage project files - drawings, contracts, specifications' })}
        actions={
          <>
            {!isLoading && documentPage && documentPage.items.length > 0 && (
              <div className="hidden sm:flex items-center gap-3 text-xs text-content-tertiary">
                <span className="flex items-center gap-1.5">
                  <FileText size={14} />
                  {t('documents.total_count', { defaultValue: '{{count}} documents', count: stats.count })}
                </span>
                {!isTruncated(documentPage) && (
                  <span className="flex items-center gap-1.5">
                    <HardDrive size={14} />
                    {t('documents.total_size', { defaultValue: '{{size}} total', size: formatSize(stats.totalSize) })}
                  </span>
                )}
              </div>
            )}
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files) handleUpload(e.target.files);
              }}
              aria-label={t('documents.upload_input', { defaultValue: 'Choose files to upload' })}
            />
            <ModuleGuideButton content={documentsGuide} />
            <Button
              variant="primary"
              size="sm"
              icon={<Upload size={14} />}
              disabled={!projectId}
              onClick={() => fileInputRef.current?.click()}
              title={!projectId ? t('documents.select_project_first', { defaultValue: 'Select a project first' }) : ''}
            >
              {t('documents.upload', { defaultValue: 'Upload Files' })}
            </Button>
          </>
        }
      />

      {/* ── Document flow ──────────────────────────────────────────────── */}
      <div className="flex items-center gap-2 text-2xs text-content-quaternary">
        <span className="text-content-tertiary">
          {t('documents.flow_label', { defaultValue: 'Document flow:' })}
        </span>
        <span className="text-oe-blue font-medium">
          {t('documents.flow_upload', { defaultValue: 'Upload' })}
        </span>
        <span>&#8594;</span>
        <button onClick={() => navigate('/cde')} className="hover:text-oe-blue transition-colors">
          {t('documents.flow_organize', { defaultValue: 'Organize (CDE)' })}
        </button>
        <span>&#8594;</span>
        <button onClick={() => navigate('/transmittals')} className="hover:text-oe-blue transition-colors">
          {t('documents.flow_distribute', { defaultValue: 'Distribute' })}
        </button>
      </div>

      {/* ── Drop zone — matches BIM landing pattern ────────────────────── */}
      <div
        className={`group/drop rounded-2xl border-2 border-dashed p-6 sm:p-8 text-center transition-all duration-200 cursor-pointer ${
          dragOver
            ? 'border-oe-blue bg-oe-blue/5 scale-[1.005] shadow-md'
            : 'border-border-medium bg-gradient-to-br from-blue-50/60 via-white to-violet-50/40 dark:from-blue-950/20 dark:via-gray-800/40 dark:to-violet-950/20 hover:border-oe-blue/50 hover:shadow-sm'
        }`}
        role="region"
        aria-label={t('documents.drop_zone', { defaultValue: 'File drop zone' })}
        onClick={() => { if (projectId) fileInputRef.current?.click(); }}
      >
        <div className={`mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl transition-all ${
          dragOver
            ? 'bg-oe-blue/15'
            : 'bg-gradient-to-br from-oe-blue/10 to-violet-500/10 group-hover/drop:scale-110'
        }`}>
          <Upload size={22} className={dragOver ? 'text-oe-blue' : 'text-oe-blue'} />
        </div>
        <p className="text-sm font-semibold text-content-primary">
          {dragOver
            ? t('documents.drop_now', { defaultValue: 'Drop files to upload' })
            : t('documents.drop_hint', { defaultValue: 'Drag & drop files here' })}
        </p>
        <p className="text-xs text-content-tertiary mt-1">
          {t('documents.supported_types', { defaultValue: 'PDF, images, Excel, DWG, IFC - any file type' })}
        </p>
        <div className="flex items-center justify-center gap-2 mt-3">
          <span className="text-2xs font-mono px-2 py-1 rounded-md bg-semantic-error/10 text-semantic-error border border-semantic-error/15 font-semibold">.pdf</span>
          <span className="text-2xs font-mono px-2 py-1 rounded-md bg-semantic-success/10 text-semantic-success border border-semantic-success/15 font-semibold">.img</span>
          <span className="text-2xs font-mono px-2 py-1 rounded-md bg-semantic-success/10 text-semantic-success border border-semantic-success/15 font-semibold">.xlsx</span>
          <span className="text-2xs font-mono px-2 py-1 rounded-md bg-orange-500/10 text-orange-500 border border-orange-500/15 font-semibold">.dwg</span>
          <span className="text-2xs font-mono px-2 py-1 rounded-md bg-blue-500/10 text-blue-500 border border-blue-500/15 font-semibold">.ifc</span>
        </div>
        <button
          type="button"
          disabled={!projectId}
          onClick={(e) => {
            e.stopPropagation();
            if (projectId) fileInputRef.current?.click();
          }}
          className={`mt-4 inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-semibold transition-all ${
            projectId
              ? 'bg-oe-blue text-white hover:bg-oe-blue-dark shadow-sm hover:shadow active:scale-[0.98]'
              : 'bg-surface-secondary text-content-quaternary cursor-not-allowed'
          }`}
        >
          <Upload size={14} />
          {projectId
            ? t('documents.browse_files', { defaultValue: 'Browse Files' })
            : t('documents.select_project_first', { defaultValue: 'Select a project first' })}
        </button>
      </div>

      {/* ── Filters + Sort ──────────────────────────────────────────────── */}
      <div className="flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search size={16} className="absolute start-3 top-1/2 -translate-y-1/2 text-content-tertiary pointer-events-none" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('documents.search', { defaultValue: 'Search files...' })}
            className="oe-input-lg w-full ps-10 pe-8"
            aria-label={t('documents.search_label', { defaultValue: 'Search documents' })}
          />
          {query && (
            <button
              onClick={() => setQuery('')}
              className="absolute end-3 top-1/2 -translate-y-1/2 text-content-tertiary hover:text-content-primary"
              aria-label={t('common.clear_search', { defaultValue: 'Clear search' })}
            >
              <X size={14} />
            </button>
          )}
        </div>
        <div className="flex gap-1.5 flex-wrap">
          {CATEGORIES.map((c) => (
            <button
              key={c}
              onClick={() => setCategory(c)}
              className={`px-3 py-1.5 text-xs font-medium rounded-lg transition-colors ${
                category === c ? 'bg-oe-blue text-white' : 'text-content-secondary hover:bg-surface-secondary border border-border-light'
              }`}
              aria-label={t('documents.filter_category', {
                defaultValue: 'Filter by {{category}}',
                category: c === 'all' ? 'All' : c,
              })}
              aria-pressed={category === c}
            >
              {t(`documents.cat_${c}`, { defaultValue: c === 'all' ? 'All' : c.charAt(0).toUpperCase() + c.slice(1) })}
            </button>
          ))}
        </div>
        {/* File-type filter (client-side) */}
        <div className="relative">
          <select
            value={fileTypeFilter}
            onChange={(e) =>
              setFileTypeFilter(e.target.value as 'all' | 'pdf' | 'dwg' | 'ifc' | 'rvt' | 'other')
            }
            aria-label={t('documents.filter_file_type', { defaultValue: 'Filter by file type' })}
            className="oe-select-lg ps-3"
          >
            <option value="all">{t('documents.type_all', { defaultValue: 'All types' })}</option>
            <option value="pdf">{t('documents.type_pdf', { defaultValue: 'PDF' })}</option>
            <option value="dwg">{t('documents.type_dwg', { defaultValue: 'DWG' })}</option>
            <option value="ifc">{t('documents.type_ifc', { defaultValue: 'IFC' })}</option>
            <option value="rvt">{t('documents.type_rvt', { defaultValue: 'RVT' })}</option>
            <option value="other">{t('documents.type_other', { defaultValue: 'Other' })}</option>
          </select>
          <div className="pointer-events-none absolute inset-y-0 end-0 flex items-center pe-2.5 text-content-tertiary">
            <ChevronDown size={14} />
          </div>
        </div>
        {/* Revision filter (client-side) */}
        <div className="relative">
          <select
            value={revisionFilter}
            onChange={(e) => setRevisionFilter(e.target.value as 'all' | 'latest' | 'versioned')}
            aria-label={t('documents.filter_revision', { defaultValue: 'Filter by revision' })}
            className="oe-select-lg ps-3"
          >
            <option value="all">{t('documents.rev_all', { defaultValue: 'All revisions' })}</option>
            <option value="latest">{t('documents.rev_latest', { defaultValue: 'Latest only' })}</option>
            <option value="versioned">
              {t('documents.rev_versioned', { defaultValue: 'Has multiple versions' })}
            </option>
          </select>
          <div className="pointer-events-none absolute inset-y-0 end-0 flex items-center pe-2.5 text-content-tertiary">
            <ChevronDown size={14} />
          </div>
        </div>
        <SortDropdown value={sortBy} onChange={setSortBy} />
      </div>

      {/* ── CAD/BIM Models ──────────────────────────────────────────────── */}
      {cadSessions.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="oe-card-title flex items-center gap-1.5">
              <HardDrive size={14} className="text-oe-blue" />
              {t('documents.cad_models', { defaultValue: 'CAD/BIM Models' })}
              <Badge variant="blue" size="sm">{cadSessions.length}</Badge>
            </h3>
            <button onClick={() => navigate('/data-explorer')} className="text-2xs text-oe-blue hover:underline">
              {t('documents.open_explorer', { defaultValue: 'Open Explorer' })}
            </button>
          </div>
          <div className="grid gap-3 md:gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {cadSessions.map((s) => {
              const fmt = (s.file_format || '').toUpperCase();
              const fmtColor: Record<string, string> = {
                RVT: 'bg-blue-50 text-blue-600 dark:bg-blue-950/30 dark:text-blue-400',
                IFC: 'bg-semantic-success-bg text-semantic-success',
                DWG: 'bg-orange-50 text-orange-500 dark:bg-orange-950/30 dark:text-orange-400',
              };
              return (
                <button
                  key={s.session_id}
                  type="button"
                  onClick={() => navigate(`/data-explorer?session=${s.session_id}`)}
                  className="group text-left rounded-xl border border-border-light shadow-sm hover:shadow-md hover:border-oe-blue/30 transition-all bg-surface-primary p-4 flex flex-col"
                >
                  <div className="flex items-start gap-3">
                    <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-oe-blue-subtle shrink-0">
                      <HardDrive size={16} className="text-oe-blue" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium text-content-primary truncate" title={s.display_name}>{s.display_name}</p>
                      <p className="text-2xs text-content-tertiary mt-1 flex items-center gap-1.5">
                        <span className={`px-1.5 py-0.5 rounded font-mono text-2xs font-semibold ${fmtColor[fmt] || 'bg-surface-secondary text-content-tertiary'}`}>{fmt || '—'}</span>
                        <span>{s.element_count.toLocaleString(getNumberLocale())} elements</span>
                      </p>
                    </div>
                  </div>
                  <div className="mt-3 pt-2.5 border-t border-border-light/60 flex items-center justify-between text-2xs text-content-quaternary">
                    <span>{fmtFixed(s.extraction_time, 1)}s</span>
                    {s.created_at && <span><DateDisplay value={s.created_at} /></span>}
                    {s.is_permanent ? (
                      <Badge variant="success" size="sm">{t('documents.saved', { defaultValue: 'Saved' })}</Badge>
                    ) : (
                      <Badge variant="neutral" size="sm">{t('documents.temporary', { defaultValue: '24h' })}</Badge>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* ── Project files mirrored from other modules ───────────────────
           Compact section listing BIM models, DWG drawings, and takeoff
           PDFs uploaded via their native modules.  Clicking a card jumps
           to that module with the right deep-link so the user can pick
           up where they left off. */}
      {(bimModels.length > 0 || dwgDrawings.length > 0 || takeoffDocs.length > 0) && (
        <div className="space-y-3">
          <h3 className="oe-card-title flex items-center gap-1.5">
            <File size={14} className="text-oe-blue" />
            {t('documents.module_files', { defaultValue: 'Module Files' })}
            <Badge variant="blue" size="sm">{bimModels.length + dwgDrawings.length + takeoffDocs.length}</Badge>
          </h3>
          <div className="grid gap-2 md:gap-3 grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {bimModels.map((m) => (
              <button
                key={`bim-${m.id}`}
                type="button"
                onClick={() => navigate(`/bim/${m.id}`)}
                className="group text-left rounded-lg border border-border-light bg-surface-primary px-3 py-2 hover:border-oe-blue/30 hover:shadow-sm transition-all"
                title={m.name}
              >
                <div className="flex items-center gap-2">
                  <div className="flex h-7 w-7 items-center justify-center rounded bg-blue-50 dark:bg-blue-950/30 shrink-0">
                    <File size={14} className="text-blue-500" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium text-content-primary truncate">{m.name}</p>
                    <p className="text-2xs text-content-tertiary">
                      {(m.model_format || m.format || 'BIM').toUpperCase()} &middot; {(m.element_count ?? 0).toLocaleString(getNumberLocale())} elem
                    </p>
                  </div>
                </div>
              </button>
            ))}
            {dwgDrawings.map((d) => (
              <button
                key={`dwg-${d.id}`}
                type="button"
                onClick={() => navigate(`/dwg-takeoff?drawingId=${encodeURIComponent(d.id)}`)}
                className="group text-left rounded-lg border border-border-light bg-surface-primary px-3 py-2 hover:border-oe-blue/30 hover:shadow-sm transition-all"
                title={d.name}
              >
                <div className="flex items-center gap-2">
                  <div className="flex h-7 w-7 items-center justify-center rounded bg-orange-50 dark:bg-orange-950/30 shrink-0">
                    <File size={14} className="text-orange-500" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium text-content-primary truncate">{d.name}</p>
                    <p className="text-2xs text-content-tertiary">
                      DWG &middot; {d.entity_count ?? 0} ent
                    </p>
                  </div>
                </div>
              </button>
            ))}
            {takeoffDocs.map((td) => (
              <button
                key={`tk-${td.id}`}
                type="button"
                onClick={() => navigate(`/takeoff?tab=measurements&doc=${encodeURIComponent(td.id)}&name=${encodeURIComponent(td.filename)}`)}
                className="group text-left rounded-lg border border-border-light bg-surface-primary px-3 py-2 hover:border-oe-blue/30 hover:shadow-sm transition-all"
                title={td.filename}
              >
                <div className="flex items-center gap-2">
                  <div className="flex h-7 w-7 items-center justify-center rounded bg-semantic-error-bg shrink-0">
                    <FileText size={14} className="text-semantic-error" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium text-content-primary truncate">{td.filename}</p>
                    <p className="text-2xs text-content-tertiary">
                      PDF &middot; {td.pages ?? 0} pg
                    </p>
                  </div>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* How much of the register is on screen. Gated on the server page, not
          on the cards below: those are grouped by name so one card can stand
          for several rows, and a count taken from them would be true of
          neither the screen nor the register. Rendered outside the branch
          below on purpose - a filter that matches nothing is exactly when the
          reader has to be told only part of the register was searched. */}
      {!isLoading && !isError && documentPage && (
        <TruncationNotice page={documentPage} />
      )}

      {/* ── Documents grid ──────────────────────────────────────────────── */}
      {isLoading ? (
        <div className="grid gap-3 md:gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="rounded-xl border border-border-light bg-surface-primary p-4 shadow-sm">
              <div className="h-16 animate-pulse bg-surface-secondary rounded" />
            </div>
          ))}
        </div>
      ) : isError ? (
        <RecoveryCard error={error} onRetry={() => refetch()} />
      ) : sortedDocuments.length === 0 ? (
        debouncedQuery.trim() ? (
          <EmptyState
            icon={<Search size={28} strokeWidth={1.5} />}
            title={t('documents.no_results', { defaultValue: 'No results found' })}
            description={t('documents.no_results_hint', {
              defaultValue: 'No documents match "{{query}}". Try a different search term or clear filters.',
              query: debouncedQuery,
            })}
            action={{
              label: t('documents.clear_search', { defaultValue: 'Clear search' }),
              onClick: () => setQuery(''),
            }}
          />
        ) : (
          <EmptyState
            icon={<FolderOpen size={28} strokeWidth={1.5} />}
            title={t('documents.empty', { defaultValue: 'No documents yet' })}
            description={t('documents.empty_hint', { defaultValue: 'Upload your first file - drawings, contracts, photos, or any project document.' })}
          />
        )
      ) : (
        <div className="grid gap-3 md:gap-4 grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {sortedDocuments.map((doc) => {
            const isDeleting = deleteMutation.isPending && deleteMutation.variables === doc.id;
            const isConfirming = confirmDeleteId === doc.id;
            const previewKind = isPreviewable(doc.mime_type);
            const clickable = isCardClickable(doc);

            return (
              <div
                key={doc.id}
                className={`group rounded-xl border border-border-light shadow-sm hover:shadow-md hover:border-oe-blue/30 transition-all bg-surface-primary flex flex-col ${isDeleting ? 'opacity-50 pointer-events-none' : ''}`}
              >
                <div
                  className={`flex items-start gap-3 p-4 flex-1 ${clickable ? 'cursor-pointer' : 'cursor-default'}`}
                  onClick={() => handleCardClick(doc)}
                  role={clickable ? 'button' : undefined}
                  tabIndex={clickable ? 0 : undefined}
                  onKeyDown={(e) => {
                    if (clickable && (e.key === 'Enter' || e.key === ' ')) {
                      e.preventDefault();
                      handleCardClick(doc);
                    }
                  }}
                  aria-label={
                    clickable
                      ? t('documents.click_to_preview', { defaultValue: 'Click to preview {{name}}', name: doc.name })
                      : undefined
                  }
                >
                  <div className={`flex h-9 w-9 items-center justify-center rounded-lg shrink-0 ${fileIconBg(doc.mime_type, doc.name)}`}>
                    {fileIcon(doc.mime_type, doc.name)}
                  </div>
                  <div className="min-w-0 flex-1">
                    <h3 className="oe-card-title truncate" title={doc.name}>{doc.name}</h3>
                    <p className="text-2xs text-content-tertiary mt-1">
                      {formatSize(doc.file_size)}
                      {' \u00B7 '}
                      <DateDisplay value={doc.created_at} />
                    </p>
                    <div className="flex items-center gap-1.5 flex-wrap mt-2">
                      <Badge variant="neutral" size="sm">
                        {t(`documents.cat_${doc.category}`, {
                          defaultValue: doc.category.charAt(0).toUpperCase() + doc.category.slice(1),
                        })}
                      </Badge>
                      {doc.version > 1 && <Badge variant="blue" size="sm">v{doc.version}</Badge>}
                      {doc.revision_code && (
                        <span title={t('documents.revision_code', { defaultValue: 'Revision' })}>
                          <Badge variant="neutral" size="sm">
                            Rev {doc.revision_code}
                          </Badge>
                        </span>
                      )}
                      {doc.is_current_revision === false && (
                        <Badge variant="warning" size="sm">
                          {t('plan_room.revision_superseded', { defaultValue: 'Superseded' })}
                        </Badge>
                      )}
                      {doc.drawing_number && (
                        <span className="text-2xs font-mono text-content-tertiary" title={t('documents.drawing_number', { defaultValue: 'Drawing number' })}>
                          {doc.drawing_number}
                        </span>
                      )}
                      {doc.cde_state && (
                        <Badge variant={CDE_STATE_COLORS[doc.cde_state] ?? 'neutral'} size="sm">
                          {doc.cde_state.toUpperCase()}
                        </Badge>
                      )}
                      {doc.suitability_code && (
                        <span
                          className="inline-flex"
                          title={t('documents.suitability_code_label', {
                            defaultValue: 'ISO 19650 suitability code',
                          })}
                        >
                          <Badge variant="neutral" size="sm">
                            {doc.suitability_code}
                          </Badge>
                        </span>
                      )}
                      {previewKind && (
                        <span className="flex items-center gap-0.5 text-2xs text-oe-blue opacity-0 group-hover:opacity-100 transition-opacity">
                          <Eye size={10} />
                          {t('documents.preview', { defaultValue: 'Preview' })}
                        </span>
                      )}
                      <DocBIMIcon docId={doc.id} />
                    </div>
                    {doc.tags && doc.tags.length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2">
                        {doc.tags.slice(0, 3).map((tag) => (
                          <span key={tag} className="rounded-full bg-content-primary/[0.04] px-2 py-[1px] text-2xs font-medium text-content-tertiary">
                            {tag}
                          </span>
                        ))}
                        {doc.tags.length > 3 && (
                          <span className="text-2xs text-content-quaternary">+{doc.tags.length - 3}</span>
                        )}
                      </div>
                    )}
                  </div>
                  <div
                    className="flex items-center gap-1 shrink-0 relative"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {isDeleting ? (
                      <div className="flex h-7 w-7 items-center justify-center">
                        <Loader2 size={14} className="animate-spin text-content-tertiary" />
                      </div>
                    ) : isConfirming ? (
                      <div className="flex items-center gap-0.5 animate-fade-in">
                        <span className="text-2xs text-semantic-error font-medium mr-0.5">
                          {t('common.confirm_question', { defaultValue: 'Delete?' })}
                        </span>
                        <button
                          onClick={() => deleteMutation.mutate(doc.id)}
                          className="flex h-6 px-1.5 items-center justify-center rounded text-2xs font-medium bg-semantic-error text-content-inverse hover:opacity-90 transition-colors"
                        >
                          {t('common.yes', { defaultValue: 'Yes' })}
                        </button>
                        <button
                          onClick={() => setConfirmDeleteId(null)}
                          className="flex h-6 px-1.5 items-center justify-center rounded text-2xs font-medium text-content-secondary hover:bg-surface-secondary transition-colors"
                        >
                          {t('common.no', { defaultValue: 'No' })}
                        </button>
                      </div>
                    ) : (
                      <>
                        {/* Action menu button — always visible */}
                        <button
                          onClick={() => setOpenMenuId(openMenuId === doc.id ? null : doc.id)}
                          className="flex h-7 w-7 items-center justify-center rounded-md text-content-tertiary hover:bg-surface-secondary hover:text-content-primary transition-colors"
                          aria-label={t('documents.actions', { defaultValue: 'Actions' })}
                          aria-haspopup="menu"
                          aria-expanded={openMenuId === doc.id}
                        >
                          <MoreHorizontal size={16} />
                        </button>

                        {/* Dropdown menu */}
                        {openMenuId === doc.id && (
                          <div
                            ref={menuRef}
                            className="absolute right-0 top-full mt-1 w-44 rounded-lg border border-border-light bg-surface-elevated shadow-xl z-20 py-1 animate-fade-in"
                            role="menu"
                          >
                            <button
                              role="menuitem"
                              onClick={() => { setOpenMenuId(null); setRevisionsDoc(doc); }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                            >
                              <GitBranch size={14} className="text-content-tertiary" />
                              {t('documents.revisions_action', { defaultValue: 'Revisions and links' })}
                            </button>
                            {previewKind && (
                              <button
                                role="menuitem"
                                onClick={() => { setOpenMenuId(null); setPreviewDoc(doc); }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              >
                                <Eye size={14} className="text-content-tertiary" />
                                {t('documents.preview', { defaultValue: 'Preview' })}
                              </button>
                            )}
                            {isTableSource(doc.name, doc.mime_type) && (
                              <button
                                role="menuitem"
                                onClick={() => { setOpenMenuId(null); setPreviewTab('tables'); setPreviewDoc(doc); }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              >
                                <Table2 size={14} className="text-content-tertiary" />
                                {t('document_tables.tab', { defaultValue: 'Tables' })}
                              </button>
                            )}
                            {previewKind === 'pdf' && (
                              <button
                                role="menuitem"
                                onClick={() => { setOpenMenuId(null); navigate(`/takeoff?doc=${doc.id}&name=${encodeURIComponent(doc.name)}`); }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              >
                                <Ruler size={14} className="text-oe-blue" />
                                {t('documents.open_in_takeoff', { defaultValue: 'Measure & Takeoff' })}
                              </button>
                            )}
                            {(doc.name.toLowerCase().endsWith('.dwg') || doc.name.toLowerCase().endsWith('.dxf')) && (
                              <button
                                role="menuitem"
                                onClick={() => { setOpenMenuId(null); navigate(`/dwg-takeoff?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`); }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              >
                                <Ruler size={14} className="text-oe-blue" />
                                {t('documents.open_in_dwg_takeoff', { defaultValue: 'Open in DWG Takeoff' })}
                              </button>
                            )}
                            {(doc.name.toLowerCase().endsWith('.rvt') || doc.name.toLowerCase().endsWith('.ifc') || doc.name.toLowerCase().endsWith('.nwd') || doc.name.toLowerCase().endsWith('.nwc')) && (
                              <button
                                role="menuitem"
                                onClick={() => { setOpenMenuId(null); navigate(`/bim?docId=${encodeURIComponent(doc.id)}&docName=${encodeURIComponent(doc.name)}`); }}
                                className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              >
                                <Ruler size={14} className="text-oe-blue" />
                                {t('documents.open_in_bim', { defaultValue: 'Open in BIM Viewer' })}
                              </button>
                            )}
                            <button
                              type="button"
                              role="menuitem"
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                              onClick={() => {
                                setOpenMenuId(null);
                                // A plain link would open without the bearer header.
                                downloadWithAuth(`/api/v1/documents/${doc.id}/download`, doc.name).catch(() => {});
                              }}
                            >
                              <Download size={14} className="text-content-tertiary" />
                              {t('documents.download', { defaultValue: 'Download' })}
                            </button>
                            <button
                              role="menuitem"
                              onClick={() => {
                                setOpenMenuId(null);
                                setRenameDoc({ id: doc.id, name: doc.name });
                                setRenameValue(doc.name);
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                            >
                              <Pencil size={14} className="text-content-tertiary" />
                              {t('documents.rename', { defaultValue: 'Rename' })}
                            </button>
                            <button
                              role="menuitem"
                              onClick={() => {
                                setOpenMenuId(null);
                                openEditDialog(doc);
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                            >
                              <Tag size={14} className="text-content-tertiary" />
                              {t('documents.properties', { defaultValue: 'Properties' })}
                            </button>
                            <button
                              role="menuitem"
                              onClick={() => {
                                setOpenMenuId(null);
                                navigate('/transmittals?create=true&doc_ids=' + doc.id);
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-content-primary hover:bg-surface-secondary transition-colors"
                            >
                              <Send size={14} className="text-content-tertiary" />
                              {t('documents.send_transmittal', { defaultValue: 'Send via Transmittal' })}
                            </button>
                            <div className="my-1 h-px bg-border-light" />
                            <button
                              role="menuitem"
                              onClick={() => { setOpenMenuId(null); setConfirmDeleteId(doc.id); }}
                              className="flex w-full items-center gap-2 px-3 py-2 text-xs text-semantic-error hover:bg-semantic-error-bg transition-colors"
                            >
                              <Trash2 size={14} />
                              {t('common.delete', { defaultValue: 'Delete' })}
                            </button>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* ── Properties dialog ────────────────────────────────────────── */}
      {editDoc && (
        <div className="fixed inset-0 z-modal flex items-center justify-center bg-black/70 backdrop-blur-lg animate-fade-in" onClick={() => setEditDoc(null)}>
          <div className="relative w-full max-w-md mx-4 rounded-xl bg-surface-elevated shadow-xl border border-border-light overflow-hidden" onClick={(e) => e.stopPropagation()}>
            {/* Header */}
            <div className="flex items-center justify-between px-5 py-3 border-b border-border-light">
              <div className="flex items-center gap-2 min-w-0">
                {fileIcon(editDoc.mime_type)}
                <div className="min-w-0">
                  <h3 className="oe-card-title truncate">{editDoc.name}</h3>
                  <p className="text-2xs text-content-tertiary">{formatSize(editDoc.file_size)} · <DateDisplay value={editDoc.created_at} /></p>
                </div>
              </div>
              <button aria-label={t('common.close', { defaultValue: 'Close' })} onClick={() => setEditDoc(null)} className="p-1.5 rounded-lg text-content-tertiary hover:text-content-primary hover:bg-surface-secondary transition-colors">
                <X size={16} />
              </button>
            </div>

            <div className="px-5 py-4 space-y-4">
              {/* Category */}
              <div>
                <label className="oe-label">
                  {t('documents.category_label', { defaultValue: 'Category' })}
                </label>
                <div className="flex flex-wrap gap-1.5">
                  {CATEGORIES.filter((c) => c !== 'all').map((c) => (
                    <button
                      key={c}
                      onClick={() => setEditForm((prev) => ({ ...prev, category: c }))}
                      className={`px-3 py-1.5 text-xs font-medium rounded-lg transition-colors ${
                        editForm.category === c
                          ? 'bg-oe-blue text-white'
                          : 'text-content-secondary hover:bg-surface-secondary border border-border-light'
                      }`}
                    >
                      {t(`documents.cat_${c}`, { defaultValue: c.charAt(0).toUpperCase() + c.slice(1) })}
                    </button>
                  ))}
                </div>
              </div>

              {/* Description */}
              <div>
                <label className="oe-label">
                  {t('documents.description_label', { defaultValue: 'Description' })}
                </label>
                <textarea
                  value={editForm.description}
                  onChange={(e) => setEditForm((prev) => ({ ...prev, description: e.target.value }))}
                  placeholder={t('documents.description_placeholder', { defaultValue: 'Add notes about this document...' })}
                  rows={3}
                  className="oe-textarea w-full resize-none"
                />
              </div>

              {/* Tags */}
              <div>
                <label className="oe-label">
                  {t('documents.tags_label', { defaultValue: 'Tags' })}
                </label>
                <div className="flex items-center gap-2 mb-2">
                  <input
                    type="text"
                    value={editForm.tagInput}
                    onChange={(e) => setEditForm((prev) => ({ ...prev, tagInput: e.target.value }))}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') { e.preventDefault(); handleAddTag(); }
                    }}
                    placeholder={t('documents.tag_placeholder', { defaultValue: 'Type a tag and press Enter' })}
                    className="oe-input flex-1"
                  />
                  <Button variant="secondary" size="sm" onClick={handleAddTag} disabled={!editForm.tagInput.trim()}>
                    {t('common.add', { defaultValue: 'Add' })}
                  </Button>
                </div>
                {editForm.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {editForm.tags.map((tag) => (
                      <span
                        key={tag}
                        className="inline-flex items-center gap-1 rounded-full bg-oe-blue/[0.08] px-2.5 py-1 text-2xs font-medium text-oe-blue"
                      >
                        {tag}
                        <button
                          onClick={() => handleRemoveTag(tag)}
                          className="hover:text-semantic-error transition-colors"
                          aria-label={`Remove tag ${tag}`}
                        >
                          <X size={10} />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
                {editForm.tags.length === 0 && (
                  <p className="text-2xs text-content-quaternary">
                    {t('documents.no_tags', { defaultValue: 'No tags yet. Tags help organize and find documents faster.' })}
                  </p>
                )}
              </div>
            </div>

            {/* Footer */}
            <div className="flex justify-end gap-2 px-5 py-3 border-t border-border-light bg-surface-primary/50">
              <Button variant="secondary" size="sm" onClick={() => setEditDoc(null)}>
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={editMutation.isPending}
                onClick={() => {
                  editMutation.mutate({
                    id: editDoc.id,
                    category: editForm.category,
                    description: editForm.description,
                    tags: editForm.tags,
                  });
                }}
              >
                {t('common.save', { defaultValue: 'Save' })}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* ── Rename dialog ──────────────────────────────────────────────── */}
      {renameDoc && (
        <div className="fixed inset-0 z-modal flex items-center justify-center bg-black/70 backdrop-blur-lg animate-fade-in" onClick={() => setRenameDoc(null)}>
          <div className="relative w-full max-w-sm mx-4 rounded-xl bg-surface-elevated shadow-xl border border-border-light p-5" onClick={(e) => e.stopPropagation()}>
            <h3 className="oe-card-title mb-3">
              {t('documents.rename', { defaultValue: 'Rename' })}
            </h3>
            <input
              type="text"
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && renameValue.trim()) {
                  renameMutation.mutate({ id: renameDoc.id, name: renameValue.trim() });
                }
                if (e.key === 'Escape') setRenameDoc(null);
              }}
              className="oe-input-lg w-full"
              autoFocus
            />
            <div className="flex justify-end gap-2 mt-4">
              <Button variant="secondary" size="sm" onClick={() => setRenameDoc(null)}>
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={!renameValue.trim() || renameValue.trim() === renameDoc.name || renameMutation.isPending}
                loading={renameMutation.isPending}
                onClick={() => renameMutation.mutate({ id: renameDoc.id, name: renameValue.trim() })}
              >
                {t('common.save', { defaultValue: 'Save' })}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* ── Drag overlay (full-page visual feedback) ────────────────────── */}
      {dragOver && (
        <div className="fixed inset-0 z-modal bg-oe-blue/5 border-4 border-dashed border-oe-blue/40 rounded-xl pointer-events-none flex items-center justify-center">
          <div className="bg-surface-elevated px-6 py-4 rounded-xl shadow-xl border border-border-light text-center">
            <Upload size={32} className="mx-auto text-oe-blue mb-2" />
            <p className="text-sm font-medium text-content-primary">
              {t('documents.drop_to_upload', { defaultValue: 'Drop files to upload' })}
            </p>
          </div>
        </div>
      )}

      {/* ── Preview modal ───────────────────────────────────────────────── */}
      {revisionsDoc && (
        <DocumentRevisionsDialog
          documentId={revisionsDoc.id}
          documentName={revisionsDoc.name}
          onClose={() => setRevisionsDoc(null)}
        />
      )}
      {previewDoc && (
        <PreviewModal doc={previewDoc} onClose={handleClosePreview} projectId={projectId} initialTab={previewTab} />
      )}
      {previewDoc && (
        <DocumentChatPanel document={{ kind: 'document', id: previewDoc.id, title: previewDoc.name }} floating defaultOpen={false} />
      )}
    </div>
  );
}
