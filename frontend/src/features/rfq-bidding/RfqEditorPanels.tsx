// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Save, Trash2 } from 'lucide-react';
import { fetchContacts, type Contact, type ContactType } from '@/features/contacts/api';
import { CostLinePicker, useCostLineLabel } from '@/features/costmodel/CostLinePicker';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import {
  addScopeLine,
  deleteScopeLine,
  updateScopeLine,
  type RFQ,
  type ScopeLine,
} from './api';

type Translate = (k: string, o?: Record<string, unknown>) => string;

/** How a contact is named in a picker: company first, then the person. */
export function contactLabel(contact: Contact): string {
  return (
    contact.company_name ||
    contact.legal_name ||
    [contact.first_name, contact.last_name].filter(Boolean).join(' ') ||
    contact.primary_email ||
    contact.id
  );
}

/** The person and mailbox behind a company, so two contacts of one firm can be told apart. */
export function contactPerson(contact: Contact): string {
  const person = [contact.first_name, contact.last_name].filter(Boolean).join(' ');
  return [person, contact.primary_email].filter((part) => part && part !== contactLabel(contact)).join(' · ');
}

/** The kinds of contact an RFQ is sent to. */
const INVITEE_TYPES: ContactType[] = ['supplier', 'subcontractor', 'contractor'];

/**
 * Pick the contacts an RFQ goes to: suppliers, subcontractors and contractors
 * from the address book, filtered by kind and searchable. The ids are kept as a
 * list so the caller saves them with the rest of the header.
 */
export function RfqInviteePicker({
  selected,
  onChange,
  t,
}: {
  selected: string[];
  onChange: (next: string[]) => void;
  t: Translate;
}) {
  const [kind, setKind] = useState<ContactType | ''>('');
  const [search, setSearch] = useState('');

  const { data, isLoading, error } = useQuery({
    queryKey: ['rfq-bidding', 'invitee-contacts', kind, search],
    queryFn: () => fetchContacts({ limit: 200, contact_type: kind, search: search.trim() || undefined }),
    staleTime: 60_000,
  });

  const items = useMemo(
    () => (data?.items ?? []).filter((c) => (kind ? true : INVITEE_TYPES.includes(c.contact_type))),
    [data, kind],
  );
  const chosen = useMemo(() => new Set(selected), [selected]);

  const toggle = (id: string) => {
    onChange(chosen.has(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  };

  return (
    <fieldset data-testid="rfq-invitees">
      <legend className="oe-label">
        {t('rfq_bidding.invitees_label', { defaultValue: 'Invite vendors' })}
        <span className="ms-2 text-xs font-normal text-content-tertiary">
          {t('rfq_bidding.invitees_selected', { defaultValue: '{{n}} selected', n: selected.length })}
        </span>
      </legend>
      <div className="mb-2 flex gap-2">
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as ContactType | '')}
          className="oe-select"
          aria-label={t('rfq_bidding.invitees_kind', { defaultValue: 'Contact type' })}
        >
          <option value="">{t('rfq_bidding.invitees_kind_all', { defaultValue: 'All vendor types' })}</option>
          {INVITEE_TYPES.map((k) => (
            <option key={k} value={k}>
              {t(`contacts.type_${k}`, { defaultValue: k.charAt(0).toUpperCase() + k.slice(1) })}
            </option>
          ))}
        </select>
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('rfq_bidding.invitees_search', { defaultValue: 'Search contacts...' })}
          className="oe-input flex-1"
        />
      </div>
      <div className="max-h-48 overflow-y-auto rounded-lg border border-border-light">
        {isLoading && (
          <p className="p-3 text-xs text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>
        )}
        {error && (
          <p className="p-3 text-xs text-semantic-error">
            {t('rfq_bidding.invitees_load_error', { defaultValue: 'Could not load contacts' })}
          </p>
        )}
        {!isLoading && !error && items.length === 0 && (
          <p className="p-3 text-xs text-content-tertiary">
            {t('rfq_bidding.invitees_empty', { defaultValue: 'No matching contacts. Add vendors under Contacts.' })}
          </p>
        )}
        {items.map((c) => (
          <label
            key={c.id}
            className="flex cursor-pointer items-center gap-2 border-b border-border-light px-3 py-1.5 text-sm last:border-b-0 hover:bg-surface-secondary"
          >
            <input type="checkbox" checked={chosen.has(c.id)} onChange={() => toggle(c.id)} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-content-primary">{contactLabel(c)}</span>
              {contactPerson(c) && (
                <span className="block truncate text-xs text-content-tertiary">{contactPerson(c)}</span>
              )}
            </span>
            <span className="text-xs text-content-tertiary">
              {t(`contacts.type_${c.contact_type}`, { defaultValue: c.contact_type })}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/* ── Scope lines ──────────────────────────────────────────────────────── */

/** Unsaved edits by row, each with the call that saves it. */
type PendingSaves = Map<string, () => Promise<unknown>>;

/** What a row lets the user change, as the inputs hold it. */
function lineForm(line: ScopeLine) {
  return {
    description: line.description,
    unit: line.unit,
    quantity: String(line.quantity),
    code: line.code ?? '',
    costLineId: line.cost_line_id ?? '',
    optional: line.is_optional,
  };
}
type LineForm = ReturnType<typeof lineForm>;

/** Take over what the server holds, except where the user has typed since `known`. */
function rebase(form: LineForm, known: LineForm, stored: LineForm): LineForm {
  const keep = <K extends keyof LineForm>(k: K) => (form[k] === known[k] ? stored[k] : form[k]);
  return {
    description: keep('description'),
    unit: keep('unit'),
    quantity: keep('quantity'),
    code: keep('code'),
    costLineId: keep('costLineId'),
    optional: keep('optional'),
  };
}

function LineRow({
  projectId,
  rfqId,
  line,
  onChanged,
  pending,
  t,
}: {
  projectId: string;
  rfqId: string;
  line: ScopeLine;
  onChanged: () => void;
  pending: PendingSaves;
  t: Translate;
}) {
  const addToast = useToastStore((s) => s.addToast);
  const [stored, setStored] = useState(() => lineForm(line));
  const [form, setForm] = useState(stored);
  const { description, unit, quantity, code, costLineId, optional } = form;
  const edit = (change: Partial<LineForm>) => setForm((f) => ({ ...f, ...change }));
  const dirty =
    description !== stored.description ||
    unit !== stored.unit ||
    quantity !== stored.quantity ||
    code.trim() !== stored.code ||
    costLineId !== stored.costLineId ||
    optional !== stored.optional;

  // The row outlives a refetch, so a newer version of the line is merged into what is typed.
  const [version, setVersion] = useState(line.updated_at);
  if (version !== line.updated_at) {
    const fresh = lineForm(line);
    setVersion(line.updated_at);
    setForm((f) => rebase(f, stored, fresh));
    setStored(fresh);
  }

  const fail = (err: unknown) =>
    addToast({
      type: 'error',
      title: t('rfq_bidding.line_error', { defaultValue: 'Could not change the scope line' }),
      message: getErrorMessage(err),
    });

  const save = useMutation({
    mutationFn: (sent: LineForm) =>
      updateScopeLine(rfqId, line.id, {
        description: sent.description.trim(),
        unit: sent.unit.trim(),
        quantity: sent.quantity,
        ...(sent.costLineId !== stored.costLineId ? { cost_line_id: sent.costLineId || null } : {}),
        ...(sent.code.trim() !== stored.code ? { code: sent.code.trim() || null } : {}),
        ...(sent.optional !== stored.optional ? { is_optional: sent.optional } : {}),
      }),
    onSuccess: (saved, sent) => {
      const fresh = lineForm(saved);
      setForm((f) => rebase(f, sent, fresh));
      setStored(fresh);
      onChanged();
    },
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: () => deleteScopeLine(rfqId, line.id),
    onSuccess: onChanged,
    onError: fail,
  });

  useEffect(() => {
    if (dirty && !remove.isPending) pending.set(line.id, () => save.mutateAsync(form));
    return () => {
      pending.delete(line.id);
    };
  });

  return (
    <div className="flex items-start gap-2 rounded-lg border border-border-light p-2" data-testid="rfq-line-row">
      <span className="w-6 pt-2 text-xs text-content-tertiary">{line.line_no}</span>
      <div className="min-w-0 flex-1 space-y-2">
        <textarea
          className="oe-textarea min-h-0 w-full"
          rows={Math.min(Math.max(Math.ceil(description.length / 70), 1), 5)}
          value={description}
          required
          onChange={(e) => edit({ description: e.target.value })}
          aria-label={t('rfq_bidding.line_description', { defaultValue: 'Description' })}
        />
        <div className="flex flex-wrap items-center gap-2">
          <input
            className="oe-input w-28"
            value={code}
            maxLength={50}
            onChange={(e) => edit({ code: e.target.value })}
            placeholder={t('common.code', { defaultValue: 'Code' })}
            aria-label={t('common.code', { defaultValue: 'Code' })}
          />
          <input
            className="oe-input w-28 text-end tabular-nums"
            inputMode="decimal"
            value={quantity}
            onChange={(e) => edit({ quantity: e.target.value })}
            aria-label={t('rfq_bidding.line_quantity', { defaultValue: 'Quantity' })}
          />
          <input
            className="oe-input w-20"
            value={unit}
            required
            onChange={(e) => edit({ unit: e.target.value })}
            aria-label={t('rfq_bidding.line_unit', { defaultValue: 'Unit' })}
          />
          <CostLinePicker
            projectId={projectId}
            value={costLineId}
            onChange={(id) => edit({ costLineId: id })}
            allowEmpty
            placeholder={t('boq.cost_allocation.kind_line', { defaultValue: 'Cost line' })}
            className="w-56"
            data-testid="rfq-line-cost-line"
          />
          <label className="flex items-center gap-1.5 text-xs text-content-secondary">
            <input type="checkbox" checked={optional} onChange={(e) => edit({ optional: e.target.checked })} />
            {t('closeout.insights.optional', { defaultValue: 'Optional' })}
          </label>
        </div>
      </div>
      <button
        type="button"
        disabled={!dirty || !description.trim() || !unit.trim() || save.isPending}
        onClick={() => save.mutate(form)}
        className="rounded-lg border border-border-light p-1.5 text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
        title={t('rfq_bidding.line_save', { defaultValue: 'Save line' })}
        aria-label={t('rfq_bidding.line_save', { defaultValue: 'Save line' })}
      >
        <Save className="h-3.5 w-3.5" aria-hidden />
      </button>
      <button
        type="button"
        disabled={remove.isPending}
        onClick={() => remove.mutate()}
        className="rounded-lg border border-border-light p-1.5 text-content-tertiary hover:border-semantic-error/40 hover:text-semantic-error"
        title={t('rfq_bidding.line_delete', { defaultValue: 'Delete line' })}
        aria-label={t('rfq_bidding.line_delete', { defaultValue: 'Delete line' })}
      >
        <Trash2 className="h-3.5 w-3.5" aria-hidden />
      </button>
    </div>
  );
}

/**
 * The scope lines of an RFQ: add, change and remove them while it is a draft.
 * Once the RFQ is out the server freezes the scope, so the list is read-only.
 * `saveRef` lets the dialog save what was typed here together with its header;
 * it answers false when a line was refused, which has then been said in a toast.
 */
export function RfqLinesEditor({
  rfq,
  saveRef,
  t,
}: {
  rfq: RFQ;
  saveRef: MutableRefObject<(() => Promise<boolean>) | null>;
  t: Translate;
}) {
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const editable = rfq.status === 'draft';
  const [description, setDescription] = useState('');
  const [unit, setUnit] = useState('');
  const [quantity, setQuantity] = useState('1');
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['rfq-bidding'] });

  const add = useMutation({
    mutationFn: () => addScopeLine(rfq.id, { description: description.trim(), unit: unit.trim(), quantity }),
    onSuccess: () => {
      setDescription('');
      setUnit('');
      setQuantity('1');
      refresh();
    },
    onError: (err: unknown) =>
      addToast({
        type: 'error',
        title: t('rfq_bidding.line_error', { defaultValue: 'Could not change the scope line' }),
        message: getErrorMessage(err),
      }),
  });

  const [pending] = useState<PendingSaves>(() => new Map());
  const adding = useRef<Promise<unknown> | null>(null);
  const typed = !!(description.trim() || unit.trim());
  const addTyped = () => {
    adding.current ??= add.mutateAsync().finally(() => {
      adding.current = null;
    });
    return adding.current;
  };
  useEffect(() => {
    saveRef.current = async () => {
      const saves = [...pending.values()].map((save) => save());
      if (editable && typed) saves.push(addTyped());
      return (await Promise.allSettled(saves)).every((r) => r.status === 'fulfilled');
    };
    return () => {
      saveRef.current = null;
    };
  });

  const lines = rfq.lines ?? [];
  const costLineLabel = useCostLineLabel(rfq.project_id);
  return (
    <fieldset data-testid="rfq-lines">
      <legend className="oe-label">{t('rfq_bidding.lines_label', { defaultValue: 'Scope lines' })}</legend>
      {!editable && (
        <p className="mb-2 text-xs text-content-tertiary">
          {t('rfq_bidding.lines_frozen', {
            defaultValue: 'Vendors have already been asked to price this scope, so the lines can no longer be changed.',
          })}
        </p>
      )}
      <div className="space-y-2">
        {lines.length === 0 && (
          <p className="text-xs text-content-tertiary">
            {t('rfq_bidding.lines_empty', { defaultValue: 'No scope lines yet.' })}
          </p>
        )}
        {editable
          ? lines.map((l) => (
              <LineRow key={l.id} projectId={rfq.project_id} rfqId={rfq.id} line={l} onChanged={refresh} pending={pending} t={t} />
            ))
          : lines.map((l) => (
              <div key={l.id} className="flex gap-2 text-sm text-content-primary">
                <span className="w-6 text-xs text-content-tertiary">{l.line_no}</span>
                <span className="flex-1">
                  {l.code && <span className="me-2 text-content-tertiary">{l.code}</span>}
                  {l.description}
                  {l.is_optional && (
                    <span className="ms-2 text-xs text-content-tertiary">
                      ({t('closeout.insights.optional', { defaultValue: 'Optional' })})
                    </span>
                  )}
                  {costLineLabel(l.cost_line_id) && (
                    <span className="block text-xs text-content-tertiary">{costLineLabel(l.cost_line_id)}</span>
                  )}
                </span>
                <span className="text-content-secondary">
                  {l.quantity} {l.unit}
                </span>
              </div>
            ))}
        {editable && (
          <div className="flex items-center gap-2 pt-1">
            <span className="w-6" />
            <input
              className="oe-input flex-1"
              value={description}
              required={typed}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={t('rfq_bidding.line_description', { defaultValue: 'Description' })}
              aria-label={t('rfq_bidding.line_new_description', { defaultValue: 'New line description' })}
            />
            <input
              className="oe-input w-16"
              value={unit}
              required={typed}
              onChange={(e) => setUnit(e.target.value)}
              placeholder={t('rfq_bidding.line_unit', { defaultValue: 'Unit' })}
              aria-label={t('rfq_bidding.line_new_unit', { defaultValue: 'New line unit' })}
            />
            <input
              className="oe-input w-24"
              inputMode="decimal"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              aria-label={t('rfq_bidding.line_new_quantity', { defaultValue: 'New line quantity' })}
            />
            <button
              type="button"
              disabled={!description.trim() || !unit.trim() || add.isPending}
              onClick={() => void addTyped().catch(() => undefined)}
              className="flex items-center gap-1 rounded-lg border border-border-light px-2 py-1.5 text-xs font-medium text-content-primary hover:bg-surface-secondary disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden />
              {t('rfq_bidding.line_add', { defaultValue: 'Add line' })}
            </button>
          </div>
        )}
      </div>
    </fieldset>
  );
}
