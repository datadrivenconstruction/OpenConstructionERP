// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The bill as a tree: sections, positions and their resources, each with what is
// already requested of it. Only the rows on screen are rendered. The tree keeps
// the focus itself and names the current row, so the keyboard works on rows
// that scroll out of the page.

import { useId, useRef, type KeyboardEvent, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useDraggable } from '@dnd-kit/core';
import clsx from 'clsx';
import { AlertTriangle, ChevronDown, ChevronRight, GripVertical, Plus } from 'lucide-react';
import { fmtNumber } from '@/shared/lib/formatters';
import { categoryLabel } from '../BoqResourcePicker';
import { requestPath, type RequestRef } from './api';
import { isExcess, partShare, partsOf, type BillStatus, type Drafted, type RowStatus, type TreeRow } from './model';
import { useWindowedRows } from './useWindowedRows';

const ROW_HEIGHT = 52;

export interface BoqRequestTreeProps {
  rows: TreeRow[];
  status: BillStatus;
  drafted: Drafted;
  requests: RequestRef[];
  selected: ReadonlySet<string>;
  current: string | null;
  /** Name of the request a row is added to, or null when the user may not create any. */
  targetName: string | null;
  onCurrent: (id: string) => void;
  onToggleExpand: (row: TreeRow) => void;
  onToggleSelect: (id: string) => void;
  onAdd: (id: string) => void;
}

function rowName(row: TreeRow): string {
  return row.component ? row.component.name : `${row.node.ordinal} ${row.node.description}`.trim();
}

export function BoqRequestTree(props: BoqRequestTreeProps) {
  const { rows, status, drafted, requests, selected, current, targetName } = props;
  const { t } = useTranslation();
  const baseId = useId();
  const { ref, start, end, onScroll, scrollToRow, totalHeight } = useWindowedRows<HTMLDivElement>(rows.length, ROW_HEIGHT);
  const currentIndex = rows.findIndex((r) => r.id === current);

  const go = (index: number) => {
    const row = rows[Math.min(Math.max(index, 0), rows.length - 1)];
    if (!row) return;
    props.onCurrent(row.id);
    scrollToRow(rows.indexOf(row));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    // Buttons and links inside a row keep their own keys.
    if (e.target !== e.currentTarget || e.ctrlKey || e.metaKey || e.altKey) return;
    const row = rows[currentIndex];
    const page = Math.max(Math.floor((ref.current?.clientHeight ?? 0) / ROW_HEIGHT) - 1, 1);
    switch (e.key) {
      case 'ArrowDown':
        go(currentIndex + 1);
        break;
      case 'ArrowUp':
        go(currentIndex - 1);
        break;
      case 'PageDown':
        go(currentIndex + page);
        break;
      case 'PageUp':
        go(currentIndex - page);
        break;
      case 'Home':
        go(0);
        break;
      case 'End':
        go(rows.length - 1);
        break;
      case 'ArrowRight':
        if (row?.expandable && !row.expanded) props.onToggleExpand(row);
        else if (row?.expandable) go(currentIndex + 1);
        break;
      case 'ArrowLeft':
        if (row?.expandable && row.expanded) props.onToggleExpand(row);
        else if (row) {
          for (let i = currentIndex - 1; i >= 0; i -= 1) {
            if (rows[i]!.depth < row.depth) {
              go(i);
              break;
            }
          }
        }
        break;
      case ' ':
        if (row) props.onToggleSelect(row.id);
        break;
      case 'Enter':
        if (row && targetName !== null) props.onAdd(row.id);
        break;
      default:
        return;
    }
    e.preventDefault();
  };

  return (
    <div
      ref={ref}
      role="tree"
      tabIndex={0}
      aria-multiselectable
      aria-label={t('rfq_bidding.boq_select_label', { defaultValue: 'BOQ' })}
      aria-activedescendant={currentIndex >= start && currentIndex < end ? `${baseId}-${currentIndex}` : undefined}
      onScroll={onScroll}
      onKeyDown={onKeyDown}
      onFocus={(e) => {
        if (e.target === e.currentTarget && currentIndex < 0) go(0);
      }}
      data-testid="request-tree"
      className="relative h-[24rem] overflow-y-auto rounded-lg border border-border-light focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/60 md:h-[calc(100dvh-24rem)] md:min-h-[22rem]"
    >
      <div style={{ height: totalHeight }} className="relative">
        {rows.slice(start, end).map((row, i) => (
          <TreeRowView
            key={row.id}
            row={row}
            domId={`${baseId}-${start + i}`}
            top={(start + i) * ROW_HEIGHT}
            status={rowStatus(row, status, drafted)}
            requests={requestsOf(row, requests)}
            isSelected={selected.has(row.id)}
            isCurrent={row.id === current}
            targetName={targetName}
            onCurrent={props.onCurrent}
            onToggleExpand={props.onToggleExpand}
            onToggleSelect={props.onToggleSelect}
            onAdd={props.onAdd}
          />
        ))}
      </div>
    </div>
  );
}

function rowStatus(row: TreeRow, status: BillStatus, drafted: Drafted): RowStatus | undefined {
  if (!row.component) return status.rows.get(row.node.id);
  const part = partsOf(row.node, drafted).find((p) => p.component?.key === row.component!.key);
  if (!part || !row.node.requestable) return undefined;
  const share = partShare(part);
  return { share, state: share === 1 ? 'full' : part.asks > 0 ? 'partial' : 'open', excess: isExcess(part) };
}

/** The saved requests asking for a row: for the line, and for the resource itself. */
function requestsOf(row: TreeRow, requests: RequestRef[]): RequestRef[] {
  const ids = row.component
    ? [...(row.node.requested_by ?? []), ...(row.component.requested_by ?? [])]
    : (row.node.requested_by ?? []);
  return [...new Set(ids)].map((i) => requests[i]).filter((r): r is RequestRef => r !== undefined);
}

function TreeRowView({
  row,
  domId,
  top,
  status,
  requests,
  isSelected,
  isCurrent,
  targetName,
  onCurrent,
  onToggleExpand,
  onToggleSelect,
  onAdd,
}: {
  row: TreeRow;
  domId: string;
  top: number;
  status: RowStatus | undefined;
  requests: RequestRef[];
  isSelected: boolean;
  isCurrent: boolean;
  targetName: string | null;
} & Pick<BoqRequestTreeProps, 'onCurrent' | 'onToggleExpand' | 'onToggleSelect' | 'onAdd'>) {
  const { t } = useTranslation();
  const handle = useRef<HTMLSpanElement>(null);
  const usable = targetName !== null && (row.node.is_line ? !!row.node.requestable : true);
  const name = rowName(row);
  const { listeners, setNodeRef, isDragging } = useDraggable({ id: `t:${row.id}`, data: { row: row.id, name }, disabled: !usable });
  // A finger scrolls the tree everywhere but on the handle.
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'touch' && !handle.current?.contains(e.target as Node)) return;
    (listeners?.onPointerDown as ((event: PointerEvent) => void) | undefined)?.(e);
  };
  const quantity = row.component?.quantity ?? row.node.quantity;
  const unit = row.component?.unit ?? row.node.unit;

  return (
    <div
      ref={setNodeRef}
      id={domId}
      role="treeitem"
      aria-level={row.depth + 1}
      aria-expanded={row.expandable ? row.expanded : undefined}
      aria-selected={isSelected}
      onPointerDown={onPointerDown}
      onClick={() => onCurrent(row.id)}
      data-testid={`tree-row-${row.id}`}
      style={{ top, height: ROW_HEIGHT, paddingInlineStart: 4 + Math.min(row.depth, 6) * 14 }}
      className={clsx(
        'absolute inset-x-0 flex items-center gap-1.5 border-b border-border-light pe-1.5 text-sm',
        isCurrent ? 'bg-oe-blue/10' : isSelected ? 'bg-oe-blue/5' : 'hover:bg-surface-secondary',
        isDragging && 'opacity-40',
      )}
    >
      {row.expandable ? (
        <button
          type="button"
          tabIndex={-1}
          aria-hidden
          onClick={() => onToggleExpand(row)}
          className="flex h-8 w-6 shrink-0 items-center justify-center text-content-tertiary"
        >
          {row.expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} className="rtl:rotate-180" />}
        </button>
      ) : (
        <span className="w-6 shrink-0" />
      )}
      <input
        type="checkbox"
        tabIndex={-1}
        checked={isSelected}
        disabled={!usable}
        aria-label={name}
        onChange={() => onToggleSelect(row.id)}
        className="shrink-0"
      />
      <span className="min-w-0 flex-1" title={name}>
        <span className={clsx('block truncate text-content-primary', !row.node.is_line && 'font-semibold')}>{name}</span>
        <span className="flex min-w-0 items-center gap-1.5 text-xs text-content-tertiary">
          {quantity !== undefined && (
            <span className="shrink-0 tabular-nums">
              {fmtNumber(quantity, 2)} {unit}
            </span>
          )}
          {row.component && <span className="truncate">{categoryLabel(row.component.category, t)}</span>}
          <StateText status={status} deduction={row.node.is_line && !row.node.requestable} />
          {requests.slice(0, 1).map((r) => (
            <Link
              key={r.id}
              draggable={false}
              to={requestPath(r)}
              tabIndex={-1}
              title={requests.map((x) => x.title).join('\n')}
              className="min-w-0 truncate text-oe-blue-text hover:underline"
            >
              {r.title}
            </Link>
          ))}
          {requests.length > 1 && <span className="shrink-0">+{requests.length - 1}</span>}
        </span>
      </span>
      {usable && (
        <>
          <button
            type="button"
            tabIndex={-1}
            onClick={() => onAdd(row.id)}
            title={t('rfq_workspace.add_to', { defaultValue: 'Add to {{name}}', name: targetName })}
            aria-label={`${t('rfq_workspace.add_to', { defaultValue: 'Add to {{name}}', name: targetName })}: ${name}`}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-oe-blue hover:bg-oe-blue/10"
          >
            <Plus size={16} aria-hidden />
          </button>
          <span
            ref={handle}
            aria-hidden
            className="flex h-9 w-6 shrink-0 cursor-grab touch-none items-center justify-center text-content-tertiary"
          >
            <GripVertical size={16} />
          </span>
        </>
      )}
    </div>
  );
}

function StateText({ status, deduction }: { status: RowStatus | undefined; deduction: boolean }) {
  const { t } = useTranslation();
  if (deduction) return <span>{t('rfq_workspace.deduction', { defaultValue: 'Deduction, not requested' })}</span>;
  if (!status) return null;
  if (status.excess) {
    return (
      <span className="flex shrink-0 items-center gap-1 text-semantic-warning">
        <AlertTriangle size={12} aria-hidden />
        {t('rfq_workspace.requested_twice', { defaultValue: 'Requested twice' })}
      </span>
    );
  }
  if (status.state === 'full') {
    return (
      <span className="shrink-0 text-semantic-success">{t('rfq_workspace.state_full', { defaultValue: 'Requested' })}</span>
    );
  }
  if (status.state === 'open') {
    return <span className="shrink-0">{t('rfq_workspace.state_open', { defaultValue: 'Still open' })}</span>;
  }
  return (
    <span className="shrink-0 text-semantic-info">
      {t('rfq_workspace.state_partial', {
        defaultValue: '{{percent}} % requested',
        percent: fmtNumber(Math.min(Math.floor(status.share * 1000) / 10, 99.9), 1),
      })}
    </span>
  );
}
