// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// One draft of the request workspace: what kind of request it is, its header,
// and the lines dropped on it.

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useDraggable, useDroppable } from '@dnd-kit/core';
import clsx from 'clsx';
import { AlertTriangle, ArrowRightLeft, GripVertical, Trash2, Users, X } from 'lucide-react';
import { Button, WideModal } from '@/shared/ui';
import { fmtNumber } from '@/shared/lib/formatters';
import { RfqInviteePicker } from '../RfqEditorPanels';
import type { RequestKind, RequestTarget } from './api';
import { MAX_RFQ_LINES, componentOf, draftProblem, isQuantity, portionSum, type BillIndex, type Draft, type DraftLine, type Part } from './model';
import { useWindowedRows } from './useWindowedRows';

const LINE_HEIGHT = 48;

/** Quantities beyond the bill: bill line -> resource key ('' for a line without resources) -> the part. */
export type ExcessMap = ReadonlyMap<string, ReadonlyMap<string, Part>>;

export interface RequestDraftCardProps {
  draft: Draft;
  name: string;
  index: BillIndex;
  excess: ExcessMap;
  kinds: readonly RequestKind[];
  /** Existing requests this draft can go to instead of becoming a new one. */
  targets: readonly RequestTarget[];
  isActive: boolean;
  /** Name of the active request, offered as the place to move a line to. */
  activeName: string;
  onActivate: () => void;
  onChange: (next: Draft) => void;
  onRemove: () => void;
  onMoveToActive: (lineKey: string) => void;
}

export function useKindLabel(): (kind: RequestKind) => string {
  const { t } = useTranslation();
  return (kind) =>
    kind === 'rfq'
      ? t('commitment.link.rfq', { defaultValue: 'Request for quotation' })
      : t('commitment.link.tender_package', { defaultValue: 'Tender package' });
}

/** "New request" or one of the existing ones; nothing at all while there is none to choose. */
export function RequestTargetSelect({
  kind,
  targets,
  value,
  onChange,
}: {
  kind: RequestKind;
  targets: readonly RequestTarget[];
  value: string;
  onChange: (target: RequestTarget | undefined) => void;
}) {
  const { t } = useTranslation();
  const options = targets.filter((x) => x.kind === kind);
  if (options.length === 0) return null;
  const chosen = options.find((x) => x.id === value);
  const label = t('rfq_workspace.target_existing', { defaultValue: 'Add to an existing request' });
  return (
    <div className="space-y-1">
      <label className="block text-xs text-content-secondary">
        {label}
        <select
          className="oe-select mt-1 w-full"
          value={chosen?.id ?? ''}
          onChange={(e) => onChange(options.find((x) => x.id === e.target.value))}
        >
          <option value="">{t('rfq_workspace.new_draft', { defaultValue: 'New request' })}</option>
          {options.map((x) => (
            <option key={x.id} value={x.id}>
              {x.title}
            </option>
          ))}
        </select>
      </label>
      {chosen?.via_addendum && (
        <p className="text-xs text-semantic-warning">
          {t('rfq_workspace.target_issued', {
            defaultValue: 'This package is issued. Changes wait in a draft addendum until you publish it.',
          })}
        </p>
      )}
    </div>
  );
}

function lineExcess(line: DraftLine, excess: ExcessMap): Part | undefined {
  for (const pid of Object.keys(line.portions)) {
    const parts = excess.get(pid);
    if (!parts) continue;
    const part = line.resourceKey ? parts.get(line.resourceKey) : [...parts.values()][0];
    if (part) return part;
  }
  return undefined;
}

export function RequestDraftCard(props: RequestDraftCardProps) {
  const { draft, name, index, excess, kinds, isActive, onChange } = props;
  const { t } = useTranslation();
  const kindLabel = useKindLabel();
  const [inviting, setInviting] = useState(false);
  const [invitees, setInvitees] = useState<string[]>([]);
  const { setNodeRef, isOver } = useDroppable({ id: `d:${draft.id}` });
  const list = useWindowedRows<HTMLUListElement>(draft.lines.length, LINE_HEIGHT);
  const problem = draftProblem(draft);
  const target = props.targets.find((x) => x.id === draft.target?.id);

  const setLine = (key: string, quantity: string | null) =>
    onChange({ ...draft, lines: draft.lines.map((l) => (l.key === key ? { ...l, quantity } : l)) });

  return (
    <section
      ref={setNodeRef}
      aria-label={name}
      data-testid={`draft-${draft.id}`}
      className={clsx(
        'space-y-2 rounded-xl border p-3',
        isActive ? 'border-oe-blue' : 'border-border-light',
        isOver ? 'bg-oe-blue/10' : 'bg-surface-primary',
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-xs text-content-secondary">
          <input type="radio" name="active-request" checked={isActive} onChange={props.onActivate} />
          {t('rfq_workspace.active', { defaultValue: 'Active request' })}
        </label>
        <select
          className="oe-select w-auto flex-1"
          value={draft.kind}
          aria-label={t('tenders.kind_filter', { defaultValue: 'Kind of tender' })}
          onChange={(e) => onChange({ ...draft, kind: e.target.value as RequestKind, target: undefined })}
        >
          {kinds.map((k) => (
            <option key={k} value={k}>
              {kindLabel(k)}
            </option>
          ))}
        </select>
        <Button
          variant="ghost"
          size="sm"
          icon={<Trash2 size={14} />}
          aria-label={t('rfq_workspace.remove_draft', { defaultValue: 'Remove request' })}
          title={t('rfq_workspace.remove_draft', { defaultValue: 'Remove request' })}
          onClick={props.onRemove}
        />
      </div>
      <RequestTargetSelect
        kind={draft.kind}
        targets={props.targets}
        value={target?.id ?? ''}
        onChange={(next) => onChange({ ...draft, target: next && { id: next.id, title: next.title } })}
      />
      {!draft.target && (
      <div className="grid grid-cols-1 gap-2 lg:grid-cols-[minmax(0,1fr)_auto]">
        <input
          className="oe-input min-w-0"
          value={draft.title}
          maxLength={255}
          placeholder={t('rfq_bidding.field_title', { defaultValue: 'Title' })}
          aria-label={t('rfq_bidding.field_title', { defaultValue: 'Title' })}
          aria-invalid={problem === 'title'}
          onChange={(e) => onChange({ ...draft, title: e.target.value })}
        />
        <input
          type="date"
          className="oe-input"
          value={draft.deadline}
          aria-label={t('rfq_bidding.field_due_date', { defaultValue: 'Due Date' })}
          title={t('rfq_bidding.field_due_date', { defaultValue: 'Due Date' })}
          onChange={(e) => onChange({ ...draft, deadline: e.target.value })}
        />
      </div>
      )}
      {draft.target ? null : draft.kind === 'rfq' ? (
        <Button
          variant="secondary"
          size="sm"
          icon={<Users size={14} />}
          onClick={() => {
            setInvitees(draft.contactIds);
            setInviting(true);
          }}
        >
          {t('rfq_bidding.invitees_label', { defaultValue: 'Invite vendors' })} ({draft.contactIds.length})
        </Button>
      ) : (
        <p className="text-xs text-content-tertiary">
          {t('rfq_workspace.package_note', {
            defaultValue: 'Takes the full BOQ quantities. Invite bidders on the package page after saving.',
          })}
        </p>
      )}

      {draft.lines.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-3 py-4 text-center text-xs text-content-tertiary">
          {t('rfq_workspace.draft_empty', { defaultValue: 'Drag sections, positions or resources here.' })}
        </p>
      ) : (
        <ul
          ref={list.ref}
          onScroll={list.onScroll}
          className="relative overflow-y-auto rounded-lg border border-border-light"
          style={{ height: Math.min(draft.lines.length, 6) * LINE_HEIGHT + 2 }}
        >
          <li aria-hidden style={{ height: list.totalHeight }} />
          {draft.lines.slice(list.start, list.end).map((line, i) => (
            <DraftLineRow
              key={line.key}
              draft={draft}
              line={line}
              index={index}
              excess={lineExcess(line, excess)}
              top={(list.start + i) * LINE_HEIGHT}
              moveTo={isActive ? null : props.activeName}
              onQuantity={(q) => setLine(line.key, q)}
              onMove={() => props.onMoveToActive(line.key)}
              onRemove={() => onChange({ ...draft, lines: draft.lines.filter((l) => l.key !== line.key) })}
            />
          ))}
        </ul>
      )}
      {problem === 'size' && (
        <p className="text-xs text-semantic-error">
          {t('rfq_workspace.too_long', {
            defaultValue: 'A request for quotation holds at most {{number}} lines. Split it or use a tender package.',
            number: MAX_RFQ_LINES,
          })}
        </p>
      )}
      {problem === 'quantity' && (
        <p className="text-xs text-semantic-error">
          {t('rfq_workspace.bad_quantity', { defaultValue: 'Enter a number with at most four decimals, for example 12.5.' })}
        </p>
      )}

      {inviting && (
        <WideModal
          open
          size="md"
          onClose={() => setInviting(false)}
          title={t('rfq_bidding.invitees_label', { defaultValue: 'Invite vendors' })}
          footer={
            <>
              <Button variant="ghost" onClick={() => setInviting(false)}>
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </Button>
              <Button
                variant="primary"
                onClick={() => {
                  onChange({ ...draft, contactIds: invitees });
                  setInviting(false);
                }}
              >
                {t('common.save', { defaultValue: 'Save' })}
              </Button>
            </>
          }
        >
          <RfqInviteePicker selected={invitees} onChange={setInvitees} t={t} />
        </WideModal>
      )}
    </section>
  );
}

function DraftLineRow({
  draft,
  line,
  index,
  excess,
  top,
  moveTo,
  onQuantity,
  onMove,
  onRemove,
}: {
  draft: Draft;
  line: DraftLine;
  index: BillIndex;
  excess: Part | undefined;
  top: number;
  moveTo: string | null;
  onQuantity: (value: string | null) => void;
  onMove: () => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const positions = Object.keys(line.portions);
  const node = index.nodes.get(positions[0] ?? '');
  const component = line.resourceKey ? componentOf(node, line.resourceKey) : undefined;
  const name = component?.name ?? `${node?.ordinal ?? ''} ${node?.description ?? ''}`.trim();
  const unit = component?.unit ?? node?.unit ?? '';
  const sum = portionSum(line);
  const { listeners, setNodeRef, isDragging } = useDraggable({
    id: `l:${draft.id}:${line.key}`,
    data: { from: draft.id, line: line.key, name },
  });
  const billQuantity = positions.reduce((total, pid) => {
    const row = index.nodes.get(pid);
    return total + Number((line.resourceKey ? componentOf(row, line.resourceKey)?.quantity : row?.quantity) ?? 0);
  }, 0);

  return (
    <li
      ref={setNodeRef}
      style={{ top, height: LINE_HEIGHT }}
      className={clsx(
        'absolute inset-x-0 flex items-center gap-1.5 border-b border-border-light px-1.5 text-sm',
        isDragging && 'opacity-40',
      )}
    >
      <span {...listeners} aria-hidden className="cursor-grab touch-none py-2 text-content-tertiary">
        <GripVertical size={14} />
      </span>
      <span className="min-w-0 flex-1" title={name}>
        <span className="block truncate text-content-primary">{name}</span>
        {excess ? (
          <span className="flex items-center gap-1 text-xs text-semantic-warning">
            <AlertTriangle size={12} className="shrink-0" aria-hidden />
            <span className="truncate">
              {t('rfq_workspace.excess', {
                defaultValue: 'Requested in total: {{requested}} {{unit}}, in the BOQ: {{quantity}} {{unit}}',
                requested: fmtNumber(excess.requested, 2),
                quantity: fmtNumber(excess.full, 2),
                unit: excess.component?.unit ?? unit,
              })}
            </span>
          </span>
        ) : (
          line.resourceKey && (
            <span className="block text-xs text-content-tertiary">
              {t('rfq_bidding.boq_used_in', { defaultValue: 'Positions: {{count}}', count: positions.length })}
            </span>
          )
        )}
      </span>
      {draft.kind === 'rfq' ? (
        <input
          className="oe-input w-24 text-end tabular-nums"
          inputMode="decimal"
          value={line.quantity ?? sum}
          aria-label={`${t('rfq_bidding.line_quantity', { defaultValue: 'Quantity' })}: ${name}`}
          aria-invalid={line.quantity !== null && !isQuantity(line.quantity)}
          onChange={(e) => onQuantity(e.target.value.trim())}
          onBlur={() => {
            if (line.quantity === '' || line.quantity === sum) onQuantity(null);
          }}
        />
      ) : (
        <span className="shrink-0 tabular-nums text-content-secondary">{fmtNumber(billQuantity, 2)}</span>
      )}
      <span className="w-8 shrink-0 truncate text-xs text-content-tertiary">{unit}</span>
      {moveTo !== null && (
        <button
          type="button"
          onClick={onMove}
          title={t('rfq_workspace.move_to', { defaultValue: 'Move to {{name}}', name: moveTo })}
          aria-label={`${t('rfq_workspace.move_to', { defaultValue: 'Move to {{name}}', name: moveTo })}: ${name}`}
          className="flex h-8 w-7 shrink-0 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary"
        >
          <ArrowRightLeft size={14} aria-hidden />
        </button>
      )}
      <button
        type="button"
        onClick={onRemove}
        aria-label={`${t('rfq_bidding.line_delete', { defaultValue: 'Delete line' })}: ${name}`}
        className="flex h-8 w-7 shrink-0 items-center justify-center rounded-lg text-content-tertiary hover:text-semantic-error"
      >
        <X size={14} aria-hidden />
      </button>
    </li>
  );
}
