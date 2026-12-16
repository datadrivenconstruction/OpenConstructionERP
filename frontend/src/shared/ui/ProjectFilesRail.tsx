import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import {
  AlertTriangle,
  ArrowUpRight,
  Box,
  FileText,
  FolderOpen,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  PencilRuler,
  Search,
  Upload,
} from 'lucide-react';

/** Drawing and model formats a takeoff or viewer page lists. */
export type ProjectFileFormat = 'pdf' | 'dwg' | 'dxf' | 'ifc' | 'rvt' | 'other';

/** The filter group a format belongs to: sheets, CAD drawings, 3D models. */
export type ProjectFileGroup = 'pdf' | 'cad' | 'model';

export type ProjectFileStatus = 'ready' | 'processing' | 'failed' | 'attention';

export interface ProjectFileItem {
  id: string;
  name: string;
  format: ProjectFileFormat;
  /** Short, already formatted facts: pages, elements, size, age. */
  facts: string[];
  status: ProjectFileStatus;
  /** Why the status is not `ready`, shown as the row tooltip and to screen readers. */
  statusLabel?: string;
  /** Set when the file opens in another module; the row shows where. */
  opensIn?: string;
}

export function projectFileFormat(filenameOrFormat: string | null | undefined): ProjectFileFormat {
  const v = (filenameOrFormat ?? '').toLowerCase().trim();
  const ext = v.includes('.') ? v.slice(v.lastIndexOf('.') + 1) : v;
  if (ext === 'pdf') return 'pdf';
  if (ext === 'dwg') return 'dwg';
  if (ext === 'dxf') return 'dxf';
  if (ext === 'ifc' || ext === 'ifczip') return 'ifc';
  if (ext === 'rvt' || ext === 'revit') return 'rvt';
  return 'other';
}

export function projectFileGroup(format: ProjectFileFormat): ProjectFileGroup {
  if (format === 'pdf') return 'pdf';
  if (format === 'dwg' || format === 'dxf') return 'cad';
  return 'model';
}

const FORMAT_TONE: Record<ProjectFileGroup, string> = {
  pdf: 'bg-orange-500/10 text-orange-700 dark:text-orange-300',
  cad: 'bg-oe-blue-subtle text-oe-blue-text',
  model: 'bg-violet-500/10 text-violet-700 dark:text-violet-300',
};

/** Background and text tone for a format chip, shared by every file list. */
export function fileFormatToneClass(format: ProjectFileFormat): string {
  return FORMAT_TONE[projectFileGroup(format)];
}

/** A small tile naming the file format: line icon plus the extension. */
export function FileFormatTile({ format, size = 'md' }: { format: ProjectFileFormat; size?: 'sm' | 'md' }) {
  const group = projectFileGroup(format);
  const Icon = group === 'pdf' ? FileText : group === 'cad' ? PencilRuler : Box;
  return (
    <span
      className={clsx(
        'flex shrink-0 flex-col items-center justify-center rounded-lg font-semibold uppercase leading-none',
        size === 'md' ? 'h-9 w-9 gap-0.5' : 'h-7 w-7',
        FORMAT_TONE[group],
      )}
      aria-hidden
    >
      <Icon size={14}strokeWidth={1.75} />
      {size === 'md' && <span className="text-2xs tracking-wide">{format === 'other' ? '3d' : format}</span>}
    </span>
  );
}

function StatusMark({ status, label }: { status: ProjectFileStatus; label?: string }) {
  if (status === 'ready') return null;
  if (status === 'processing') {
    return <Loader2 size={14} className="shrink-0 animate-spin text-oe-blue" aria-label={label} />;
  }
  return (
    <AlertTriangle
      size={14}
      className={clsx('shrink-0', status === 'failed' ? 'text-semantic-error' : 'text-semantic-warning')}
      aria-label={label}
    />
  );
}

interface ProjectFilesRailProps {
  files: ProjectFileItem[];
  activeId: string | null;
  isLoading?: boolean;
  onOpen: (file: ProjectFileItem) => void;
  onUpload?: () => void;
  uploadLabel?: string;
  onBrowseProjectFiles?: () => void;
  /** localStorage key for the collapsed state. */
  storageKey: string;
  className?: string;
}

function readCollapsed(key: string): boolean {
  try {
    return localStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

/**
 * The project's drawings and models as a left rail beside a viewer: format,
 * name, facts and status per file, the open one marked, search and a format
 * filter. Files that belong to another module say where they open.
 */
export function ProjectFilesRail({
  files,
  activeId,
  isLoading,
  onOpen,
  onUpload,
  uploadLabel,
  onBrowseProjectFiles,
  storageKey,
  className,
}: ProjectFilesRailProps) {
  const { t } = useTranslation();
  const [collapsed, setCollapsed] = useState(() => readCollapsed(storageKey));
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState<ProjectFileGroup | 'all'>('all');
  const listRef = useRef<HTMLUListElement>(null);
  const listId = useId();

  useEffect(() => {
    try {
      localStorage.setItem(storageKey, collapsed ? '1' : '0');
    } catch {
      /* storage unavailable: the state just does not persist */
    }
  }, [collapsed, storageKey]);

  const groupCounts = useMemo(() => {
    const c: Record<ProjectFileGroup, number> = { pdf: 0, cad: 0, model: 0 };
    for (const f of files) c[projectFileGroup(f.format)] += 1;
    return c;
  }, [files]);
  const presentGroups = (Object.keys(groupCounts) as ProjectFileGroup[]).filter((g) => groupCounts[g] > 0);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return files.filter(
      (f) => (group === 'all' || projectFileGroup(f.format) === group) && (!q || f.name.toLowerCase().includes(q)),
    );
  }, [files, group, query]);
  const here = visible.filter((f) => !f.opensIn);
  const elsewhere = visible.filter((f) => f.opensIn);

  const groupLabel = (g: ProjectFileGroup) =>
    g === 'pdf'
      ? t('project_files.group_pdf', { defaultValue: 'PDF' })
      : g === 'cad'
        ? t('project_files.group_cad', { defaultValue: 'DWG' })
        : t('project_files.group_model', { defaultValue: 'Models' });

  const onListKey = useCallback((e: KeyboardEvent<HTMLUListElement>) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
    const items = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>('button[data-file-row]') ?? []);
    if (!items.length) return;
    e.preventDefault();
    const i = items.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      e.key === 'Home'
        ? 0
        : e.key === 'End'
          ? items.length - 1
          : e.key === 'ArrowDown'
            ? Math.min(items.length - 1, i + 1)
            : Math.max(0, i - 1);
    items[next]?.focus();
  }, []);

  const title = t('project_files.title', { defaultValue: 'Project files' });

  if (collapsed) {
    return (
      <aside
        className={clsx('hidden w-11 shrink-0 flex-col items-center gap-2 rounded-xl border border-border-light bg-surface-primary py-2 md:flex', className)}
        aria-label={title}
        data-testid="project-files-rail"
      >
        <button
          type="button"
          onClick={() => setCollapsed(false)}
          className="flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary"
          aria-label={t('project_files.expand', { defaultValue: 'Show project files' })}
          aria-expanded={false}
        >
          <PanelLeftOpen size={16} />
        </button>
        <span className="text-2xs font-semibold tabular-nums text-content-tertiary">{files.length}</span>
        {presentGroups.map((g) => (
          <span key={g} title={`${groupLabel(g)}: ${groupCounts[g]}`}>
            <FileFormatTile format={g === 'pdf' ? 'pdf' : g === 'cad' ? 'dwg' : 'ifc'} size="sm" />
          </span>
        ))}
      </aside>
    );
  }

  const renderRow = (f: ProjectFileItem) => {
    const isActive = f.id === activeId;
    const disabled = f.status === 'failed' && !f.opensIn;
    return (
      <li key={f.id} className="relative">
        {isActive && <span className="absolute inset-y-1.5 start-0 w-0.5 rounded-full bg-oe-blue" aria-hidden />}
        <button
          type="button"
          data-file-row
          onClick={() => onOpen(f)}
          disabled={disabled}
          aria-current={isActive ? 'true' : undefined}
          title={[f.name, f.statusLabel, f.opensIn].filter(Boolean).join('\n')}
          className={clsx(
            'group flex w-full items-center gap-2.5 rounded-lg py-1.5 pe-2 ps-2.5 text-start transition-colors',
            isActive ? 'bg-oe-blue-subtle' : 'hover:bg-surface-secondary',
            disabled && 'cursor-not-allowed opacity-60',
          )}
        >
          <FileFormatTile format={f.format} />
          <span className="min-w-0 flex-1">
            <span
              className={clsx(
                'line-clamp-2 break-words text-sm leading-snug',
                isActive ? 'font-medium text-oe-blue-text' : 'text-content-primary',
              )}
            >
              {f.name}
            </span>
            <span className="block truncate text-xs tabular-nums text-content-tertiary">
              {isActive ? (
                <span className="font-medium text-oe-blue-text">{t('project_files.open_now', { defaultValue: 'Open now' })} · </span>
              ) : null}
              {f.facts.join(' · ')}
            </span>
          </span>
          <StatusMark status={f.status} label={f.statusLabel} />
          {f.opensIn && (
            <ArrowUpRight
              size={14}
              className="shrink-0 text-content-quaternary transition-colors group-hover:text-content-secondary"
              aria-hidden
            />
          )}
        </button>
      </li>
    );
  };

  return (
    <aside
      className={clsx(
        'hidden w-72 shrink-0 flex-col overflow-hidden rounded-xl border border-border-light bg-surface-primary md:flex xl:w-80',
        className,
      )}
      aria-label={title}
      data-testid="project-files-rail"
    >
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border-light ps-3 pe-1.5">
        <FolderOpen size={16} className="shrink-0 text-content-tertiary" aria-hidden />
        <span className="flex-1 truncate text-sm font-semibold text-content-primary">{title}</span>
        <span className="rounded-full bg-surface-secondary px-1.5 text-2xs font-semibold tabular-nums text-content-secondary">
          {files.length}
        </span>
        <button
          type="button"
          onClick={() => setCollapsed(true)}
          className="flex h-7 w-7 items-center justify-center rounded-lg text-content-tertiary transition-colors hover:bg-surface-secondary hover:text-content-primary"
          aria-label={t('project_files.collapse', { defaultValue: 'Hide project files' })}
          aria-expanded
          aria-controls={listId}
        >
          <PanelLeftClose size={16} />
        </button>
      </div>

      {files.length > 0 && (
        <div className="shrink-0 space-y-2 border-b border-border-light p-2">
          {files.length > 5 && (
            <label className="relative block">
              <span className="sr-only">{t('project_files.search', { defaultValue: 'Search files' })}</span>
              <Search size={14} className="pointer-events-none absolute start-2 top-1/2 -translate-y-1/2 text-content-quaternary" aria-hidden />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t('project_files.search', { defaultValue: 'Search files' })}
                className="oe-input oe-input-sm w-full ps-7"
              />
            </label>
          )}
          {presentGroups.length > 1 && (
            <div className="flex flex-wrap gap-1" role="group" aria-label={t('project_files.filter', { defaultValue: 'Filter by type' })}>
              {(['all', ...presentGroups] as const).map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGroup(g)}
                  aria-pressed={group === g}
                  className={clsx(
                    'inline-flex h-6 items-center gap-1 rounded-full border px-2 text-xs transition-colors',
                    group === g
                      ? 'border-oe-blue/40 bg-oe-blue-subtle font-medium text-oe-blue-text'
                      : 'border-border-light text-content-secondary hover:bg-surface-secondary',
                  )}
                >
                  {g === 'all' ? t('project_files.group_all', { defaultValue: 'All' }) : groupLabel(g)}
                  <span className="tabular-nums text-content-tertiary">{g === 'all' ? files.length : groupCounts[g]}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <ul
        id={listId}
        ref={listRef}
        onKeyDown={onListKey}
        className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-1.5"
        aria-label={title}
      >
        {isLoading && files.length === 0 ? (
          [0, 1, 2].map((i) => (
            <li key={i} className="flex items-center gap-2.5 px-2.5 py-1.5" aria-hidden>
              <span className="h-9 w-9 animate-pulse rounded-lg bg-surface-secondary" />
              <span className="h-3 flex-1 animate-pulse rounded-sm bg-surface-secondary" />
            </li>
          ))
        ) : files.length === 0 ? (
          <li className="flex flex-col items-center gap-2 px-3 py-8 text-center">
            <FolderOpen size={28} strokeWidth={1.5} className="text-content-quaternary" aria-hidden />
            <span className="text-sm font-medium text-content-primary">
              {t('project_files.empty_title', { defaultValue: 'No drawings yet' })}
            </span>
            <span className="text-xs text-content-tertiary">
              {t('project_files.empty_desc', { defaultValue: 'Upload a drawing to start measuring.' })}
            </span>
          </li>
        ) : visible.length === 0 ? (
          <li className="px-3 py-6 text-center text-xs text-content-tertiary">
            {t('project_files.no_match', { defaultValue: 'No files match this filter' })}
          </li>
        ) : (
          <>
            {here.map(renderRow)}
            {elsewhere.length > 0 && (
              <li className="px-2.5 pb-1 pt-3 oe-overline" aria-hidden>
                {t('project_files.in_other_modules', { defaultValue: 'In other modules' })}
              </li>
            )}
            {elsewhere.map(renderRow)}
          </>
        )}
      </ul>

      {(onUpload || onBrowseProjectFiles) && (
        <div className="flex shrink-0 items-center gap-1 border-t border-border-light p-1.5">
          {onUpload && (
            <button
              type="button"
              onClick={onUpload}
              className="flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg text-sm font-medium text-oe-blue-text transition-colors hover:bg-oe-blue-subtle"
            >
              <Upload size={14} aria-hidden />
              {uploadLabel ?? t('project_files.upload', { defaultValue: 'Upload' })}
            </button>
          )}
          {onBrowseProjectFiles && (
            <button
              type="button"
              onClick={onBrowseProjectFiles}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-tertiary transition-colors hover:bg-surface-secondary hover:text-content-primary"
              aria-label={t('project_files.browse', { defaultValue: 'Open from project files' })}
              title={t('project_files.browse', { defaultValue: 'Open from project files' })}
            >
              <FolderOpen size={16} />
            </button>
          )}
        </div>
      )}
    </aside>
  );
}
