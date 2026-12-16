// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The live sidebar preview of Quick setup and Menu Studio. It draws the menu
// the way the sidebar will: section headings, row icons, names. Rows added by
// the last change are tinted and scrolled into view; when some sit outside the
// visible box, a pill on that edge says how many and scrolls to them. The
// change summary lives BELOW the box, so it never covers a row.
//
// Editable mode (Menu Studio): drag a row or a heading to reorder, Alt+Up/Down
// on a focused row does the same from the keyboard, double click or F2 renames.

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { ChevronDown, ChevronUp, GripVertical, Plus, RotateCcw, Search } from 'lucide-react';
import { navGroups } from '@/app/layout/navCatalog';
import { NAV_ITEM_BY_ROUTE } from '@/app/layout/workspaces';
import { LogoWithText } from '@/shared/ui';
import { catalogRow, type Density } from './composeMenu';
import { rowDescription } from './rowDescription';
import { fmtList } from '@/shared/lib/formatters';

const GROUP_BY_ID = new Map(navGroups.map((g) => [g.id, g]));

export interface PreviewSection {
  id: string;
  routes: string[];
}

/** Group an ordered route list into catalogue sections, keeping the given order. */
export function sectionsOf(routes: readonly string[], groupOrder?: readonly string[]): PreviewSection[] {
  const map = new Map<string, string[]>();
  for (const r of routes) {
    const g = catalogRow(r)?.group;
    if (!g) continue;
    if (!map.has(g)) map.set(g, []);
    map.get(g)!.push(r);
  }
  const ids = [...map.keys()];
  if (groupOrder?.length) {
    ids.sort((a, b) => {
      const ia = groupOrder.indexOf(a);
      const ib = groupOrder.indexOf(b);
      return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
    });
  }
  return ids.map((id) => ({ id, routes: map.get(id)! }));
}

export interface MenuPreviewProps {
  routes: readonly string[];
  /** Routes before the last change; rows not in it are highlighted as added. */
  previous?: readonly string[];
  groupOrder?: readonly string[];
  /** Custom names for the current locale. */
  names?: Readonly<Record<string, string>>;
  density?: Density;
  editable?: boolean;
  onMoveRow?: (route: string, delta: number) => void;
  onDropRow?: (route: string, beforeRoute: string | null) => void;
  onMoveGroup?: (groupId: string, delta: number) => void;
  onRename?: (route: string, name: string | null) => void;
  /** Extra class for the outer column (height comes from the parent). */
  className?: string;
}

export function MenuPreview({
  routes,
  previous,
  groupOrder,
  names = {},
  density = 'normal',
  editable = false,
  onMoveRow,
  onDropRow,
  onMoveGroup,
  onRename,
  className,
}: MenuPreviewProps) {
  const { t } = useTranslation();
  const scrollRef = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ above: 0, below: 0 });
  const [renaming, setRenaming] = useState<string | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);
  const [announce, setAnnounce] = useState('');
  const sections = useMemo(() => sectionsOf(routes, groupOrder), [routes, groupOrder]);
  const added = useMemo(() => {
    if (!previous) return new Set<string>();
    const before = new Set(previous);
    return new Set(routes.filter((r) => !before.has(r)));
  }, [routes, previous]);

  const label = (route: string): string => {
    const item = NAV_ITEM_BY_ROUTE.get(route);
    if (names[route]) return names[route]!;
    return item ? t(item.labelKey, { defaultValue: item.defaultLabel ?? item.labelKey }) : route;
  };

  // Which highlighted rows sit outside the visible box, per edge.
  const measure = () => {
    const box = scrollRef.current;
    if (!box) return;
    const top = box.getBoundingClientRect().top;
    const bottom = top + box.clientHeight;
    let above = 0;
    let below = 0;
    box.querySelectorAll<HTMLElement>('[data-added="true"]').forEach((el) => {
      const r = el.getBoundingClientRect();
      if (r.bottom <= top + 4) above += 1;
      else if (r.top >= bottom - 4) below += 1;
    });
    setEdges((e) => (e.above === above && e.below === below ? e : { above, below }));
  };

  // Bring the first added row into view after each change, then measure the edges.
  const addedKey = [...added].join('|');
  useLayoutEffect(() => {
    const box = scrollRef.current;
    if (!box) return;
    const first = box.querySelector<HTMLElement>('[data-added="true"]');
    if (first) {
      const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
      const offset = first.offsetTop - box.clientHeight / 3;
      box.scrollTo?.({ top: Math.max(0, offset), behavior: reduce ? 'auto' : 'smooth' });
    }
    const id = window.setTimeout(measure, 320);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [addedKey]);
  useEffect(measure);

  const jump = (dir: 'up' | 'down') => {
    const box = scrollRef.current;
    if (!box) return;
    const rows = [...box.querySelectorAll<HTMLElement>('[data-added="true"]')];
    const top = box.scrollTop;
    const target =
      dir === 'down'
        ? rows.find((el) => el.offsetTop > top + box.clientHeight - 8)
        : [...rows].reverse().find((el) => el.offsetTop < top);
    if (target) box.scrollTo?.({ top: Math.max(0, target.offsetTop - box.clientHeight / 3), behavior: 'smooth' });
  };

  const onRowKey = (e: KeyboardEvent<HTMLElement>, route: string, index: number, total: number) => {
    if (!editable) return;
    if (e.key === 'F2') {
      e.preventDefault();
      setRenaming(route);
    } else if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
      e.preventDefault();
      const delta = e.key === 'ArrowUp' ? -1 : 1;
      const to = Math.min(total - 1, Math.max(0, index + delta));
      onMoveRow?.(route, delta);
      setAnnounce(
        t('menu_studio.moved', {
          defaultValue: 'Moved {{name}} to {{pos}} of {{total}}',
          name: label(route),
          pos: to + 1,
          total,
        }),
      );
      requestAnimationFrame(() =>
        scrollRef.current?.querySelector<HTMLElement>(`[data-route="${CSS.escape(route)}"]`)?.focus(),
      );
    }
  };

  const rowPad = density === 'compact' ? 'py-[3px]' : 'py-1';
  let rowIndex = 0;

  return (
    <div className={clsx('flex min-h-0 flex-col', className)}>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-border-light bg-surface-primary">
        <div className="shrink-0 space-y-2 border-b border-border-light px-3 pb-2.5 pt-3">
          <LogoWithText size="sm" />
          <div className="flex h-7 items-center gap-2 rounded-lg border border-border-light px-2 text-xs text-content-quaternary">
            <Search size={12} aria-hidden />
            <span className="flex-1">{t('common.search', { defaultValue: 'Search' })}</span>
            <kbd className="rounded-sm border border-border-light px-1 text-2xs">⌘K</kbd>
          </div>
          <div className="flex items-center justify-between rounded-lg bg-semantic-success-bg px-2 py-1 text-2xs font-medium text-semantic-success">
            <span className="flex items-center gap-1.5">
              <span className="h-1.5 w-1.5 rounded-full bg-semantic-success" aria-hidden />
              {t('menu_studio.live_preview', { defaultValue: 'Live preview' })}
            </span>
            <span className={clsx('tabular-nums', routes.length > 30 && 'text-semantic-warning')}>
              {t('menu_studio.rows_count', { defaultValue: 'Rows: {{n}}', n: routes.length })}
            </span>
          </div>
        </div>
        {/* Edge strips are reserved space, not overlays: a pill never covers a row. */}
        <div className="flex h-6 shrink-0 items-center justify-center" aria-live="polite">
          {edges.above > 0 && <EdgePill dir="up" count={edges.above} onClick={() => jump('up')} />}
        </div>
        <div
          ref={scrollRef}
          onScroll={measure}
          className="min-h-0 flex-1 overflow-y-auto px-2 pb-2"
          role="tree"
          aria-label={t('menu_studio.preview_label', { defaultValue: 'Menu preview' })}
        >
          {sections.map((section, si) => {
            const group = GROUP_BY_ID.get(section.id);
            const heading = group ? t(group.labelKey, { defaultValue: group.defaultLabel ?? section.id }) : section.id;
            return (
              <div
                key={section.id}
                role="group"
                aria-label={heading}
                className="pt-2.5"
                onDragOver={editable ? (e) => e.preventDefault() : undefined}
                onDrop={
                  editable
                    ? (e) => {
                        e.preventDefault();
                        const kind = e.dataTransfer.getData('text/oe-menu-group');
                        if (kind && kind !== section.id) onMoveGroup?.(kind, si - sections.findIndex((s) => s.id === kind));
                      }
                    : undefined
                }
              >
                <div
                  className="group flex items-center gap-1 px-2 pb-0.5 text-2xs font-semibold uppercase tracking-wide text-content-tertiary"
                  draggable={editable}
                  onDragStart={(e) => e.dataTransfer.setData('text/oe-menu-group', section.id)}
                >
                  <span className="h-1 w-1 rounded-full bg-content-quaternary" aria-hidden />
                  <span className="flex-1 truncate">{heading}</span>
                  {editable && (
                    <span className="flex opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                      <button
                        type="button"
                        className="rounded-sm p-0.5 hover:bg-surface-secondary"
                        aria-label={t('menu_studio.move_section_up', { defaultValue: 'Move section up' })}
                        onClick={() => onMoveGroup?.(section.id, -1)}
                        disabled={si === 0}
                      >
                        <ChevronUp size={12} aria-hidden />
                      </button>
                      <button
                        type="button"
                        className="rounded-sm p-0.5 hover:bg-surface-secondary"
                        aria-label={t('menu_studio.move_section_down', { defaultValue: 'Move section down' })}
                        onClick={() => onMoveGroup?.(section.id, 1)}
                        disabled={si === sections.length - 1}
                      >
                        <ChevronDown size={12} aria-hidden />
                      </button>
                    </span>
                  )}
                </div>
                <ul className="space-y-px">
                  {section.routes.map((route) => {
                    const item = NAV_ITEM_BY_ROUTE.get(route);
                    const Icon = item?.icon;
                    const isAdded = added.has(route);
                    const index = rowIndex++;
                    const desc = density === 'descriptions' && item ? rowDescription(item, t) : undefined;
                    return (
                      <li
                        key={route}
                        role="treeitem"
                        aria-selected={false}
                        tabIndex={editable ? 0 : -1}
                        data-route={route}
                        data-added={isAdded ? 'true' : undefined}
                        draggable={editable}
                        onDragStart={(e) => {
                          e.dataTransfer.setData('text/oe-menu-row', route);
                          setDragging(route);
                        }}
                        onDragEnd={() => setDragging(null)}
                        onDragOver={editable ? (e) => e.preventDefault() : undefined}
                        onDrop={
                          editable
                            ? (e) => {
                                const moved = e.dataTransfer.getData('text/oe-menu-row');
                                if (!moved) return;
                                e.preventDefault();
                                e.stopPropagation();
                                if (moved !== route) onDropRow?.(moved, route);
                              }
                            : undefined
                        }
                        onDoubleClick={editable ? () => setRenaming(route) : undefined}
                        onKeyDown={(e) => onRowKey(e, route, index, routes.length)}
                        className={clsx(
                          'group/row flex items-center gap-2 rounded-md px-2 text-sm outline-none transition-colors duration-300',
                          rowPad,
                          isAdded ? 'bg-oe-blue/10 text-content-primary' : 'text-content-secondary',
                          editable && 'cursor-grab focus-visible:ring-2 focus-visible:ring-oe-blue/60',
                          dragging === route && 'opacity-40',
                        )}
                      >
                        {editable && (
                          <GripVertical size={12} className="-ml-1 shrink-0 text-content-quaternary" aria-hidden />
                        )}
                        {Icon && <Icon size={density === 'compact' ? 14 : 16} strokeWidth={1.75} className="shrink-0" aria-hidden />}
                        {renaming === route ? (
                          <RenameInput
                            initial={label(route)}
                            onDone={(value) => {
                              setRenaming(null);
                              if (value !== null) onRename?.(route, value);
                            }}
                          />
                        ) : (
                          <span className="flex min-w-0 flex-1 flex-col">
                            <span className="truncate">{label(route)}</span>
                            {desc && <span className="truncate text-2xs text-content-tertiary">{desc}</span>}
                          </span>
                        )}
                        {editable && names[route] && renaming !== route && (
                          <button
                            type="button"
                            className="shrink-0 rounded-sm p-0.5 text-content-quaternary hover:text-content-primary"
                            aria-label={t('menu_studio.reset_name', { defaultValue: 'Reset name' })}
                            title={t('menu_studio.reset_name', { defaultValue: 'Reset name' })}
                            onClick={() => onRename?.(route, null)}
                          >
                            <RotateCcw size={11} aria-hidden />
                          </button>
                        )}
                        {isAdded && <Plus size={12} className="shrink-0 text-oe-blue" aria-hidden />}
                      </li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
        </div>
        <div className="flex h-7 shrink-0 items-center justify-center border-t border-border-light">
          {edges.below > 0 && <EdgePill dir="down" count={edges.below} onClick={() => jump('down')} />}
        </div>
      </div>
      <div className="sr-only" aria-live="polite">
        {announce}
      </div>
    </div>
  );
}

function EdgePill({ dir, count, onClick }: { dir: 'up' | 'down'; count: number; onClick: () => void }) {
  const { t } = useTranslation();
  const Icon = dir === 'up' ? ChevronUp : ChevronDown;
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex items-center gap-1 rounded-full border border-oe-blue/30 bg-oe-blue/5 px-2.5 py-0.5 text-2xs font-medium text-oe-blue hover:bg-oe-blue/10"
    >
      {dir === 'up'
        ? t('menu_studio.added_above', { defaultValue: 'Added above: {{n}}', n: count })
        : t('menu_studio.added_below', { defaultValue: 'Added below: {{n}}', n: count })}
      <Icon size={11} aria-hidden />
    </button>
  );
}

function RenameInput({ initial, onDone }: { initial: string; onDone: (value: string | null) => void }) {
  const { t } = useTranslation();
  const [value, setValue] = useState(initial);
  return (
    <input
      autoFocus
      className="oe-input-sm min-w-0 flex-1"
      aria-label={t('menu_studio.rename', { defaultValue: 'Rename' })}
      value={value}
      maxLength={40}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => onDone(value.trim() && value.trim() !== initial ? value.trim() : null)}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Enter') onDone(value.trim() && value.trim() !== initial ? value.trim() : null);
        if (e.key === 'Escape') onDone(null);
      }}
    />
  );
}

/** "+N rows: Section, Section ... [Show]" under the preview. */
export function ChangeSummary({
  before,
  after,
  onShow,
}: {
  before: readonly string[];
  after: readonly string[];
  onShow?: () => void;
}) {
  const { t } = useTranslation();
  const b = new Set(before);
  const a = new Set(after);
  const added = after.filter((r) => !b.has(r));
  const removed = before.filter((r) => !a.has(r));
  if (added.length === 0 && removed.length === 0) return <div className="h-9" aria-hidden />;
  const groups = [...new Set(added.map((r) => catalogRow(r)?.group).filter(Boolean))] as string[];
  const names = fmtList(
    groups.slice(0, 3).map((g) => {
      const grp = GROUP_BY_ID.get(g);
      return grp ? t(grp.labelKey, { defaultValue: grp.defaultLabel ?? g }) : g;
    }),
  );
  return (
    <div
      className="flex h-9 items-center gap-2 rounded-lg bg-content-primary px-3 text-xs text-surface-primary"
      role="status"
      aria-live="polite"
    >
      <span className="shrink-0 font-semibold tabular-nums">
        {added.length > 0
          ? t('menu_studio.rows_added', { defaultValue: 'Rows +{{n}}', n: added.length })
          : t('menu_studio.rows_removed', { defaultValue: 'Rows -{{n}}', n: removed.length })}
      </span>
      <span className="min-w-0 flex-1 truncate opacity-80">{names}</span>
      {onShow && added.length > 0 && (
        <button
          type="button"
          onClick={onShow}
          className="shrink-0 rounded-sm bg-surface-primary/15 px-1.5 py-0.5 font-medium hover:bg-surface-primary/25"
        >
          {t('menu_studio.show', { defaultValue: 'Show' })}
        </button>
      )}
    </div>
  );
}
