/** Small, separately testable pieces of the offer page: send action, placeholder chips, customer flow, accept dialog. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Send, Undo2 } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { TEXT_PLACEHOLDERS, createCustomer, discardRevision, saveBillingAddress, type MarkupPreview, type Offer, type PostalAddress } from './api';
import { formatCurrency } from '@/shared/lib/money';
import { getErrorMessage } from '@/shared/lib/api';
import { useDismiss } from '@/shared/hooks/useDismiss';
import { ContactSearchInput } from '@/shared/ui/ContactSearchInput';

/** The primary action. While an error stands it is disabled and the first error is shown, not only hinted. */
export function SendAction({
  canSend,
  firstError,
  pending,
  onSend,
}: {
  canSend: boolean;
  firstError: string | null;
  pending: boolean;
  onSend: () => void;
}) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex">
      <Button size="sm" icon={<Send size={14} />} disabled={!canSend || pending} onClick={onSend} title={!canSend ? (firstError ?? '') : undefined}>
        {t('offers.issue_offer', { defaultValue: 'Issue offer' })}
      </Button>
      {/* Read out by screen readers; on screen the subtitle's "to fix" count and the section finding say it. */}
      {!canSend && firstError && (
        <span role="note" data-testid="send-blocked-reason" className="sr-only">
          {firstError}
        </span>
      )}
    </span>
  );
}

/** Click a chip to insert its `{placeholder}` at the caret. */
export function PlaceholderChips({ onInsert }: { onInsert: (token: string) => void }) {
  const { t } = useTranslation();
  return (
    <div className="mb-1 flex flex-wrap gap-1 text-xs">
      <span className="text-content-tertiary">{t('offers.texts.insert', { defaultValue: 'Insert' })}:</span>
      {TEXT_PLACEHOLDERS.map((name) => (
        <button key={name} type="button" className="rounded border border-border-light px-1.5" onClick={() => onInsert(`{${name}}`)}>
          {`{${name}}`}
        </button>
      ))}
    </div>
  );
}

/** "Who is this offer for?" with one-click customer creation; the new contact is picked at once. */
export function CustomerEmpty({
  projectId,
  country,
  onCreated,
}: {
  projectId: string;
  country: string;
  onCreated: (contactId: string) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [asClient, setAsClient] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      const contact = await createCustomer({ name, email, country, projectId, setAsProjectClient: asClient });
      onCreated(contact.id);
    } catch {
      setError(t('offers.customer_create_failed', { defaultValue: 'The customer could not be saved. Check the name and e-mail, then try again.' }));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div className="space-y-2 rounded-lg border border-dashed border-border-light p-4">
        <p className="text-sm font-medium">{t('offers.customer_empty', { defaultValue: 'Who is this offer for?' })}</p>
        <div data-testid="offer-customer-picker">
          <ContactSearchInput
            value=""
            placeholder={t('offers.customer_search', { defaultValue: 'Search your contacts' })}
            onChange={(id) => id && onCreated(id)}
          />
        </div>
        <Button size="sm" onClick={() => setOpen(true)}>
          {t('offers.add_customer', { defaultValue: 'Add customer' })}
        </Button>
      </div>
    );
  }
  return (
    <form
      className="space-y-2 rounded-lg border border-border-light p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) void save();
      }}
    >
      <input
        className="oe-input w-full"
        value={name}
        onChange={(e) => setName(e.target.value)}
        aria-label={t('offers.customer_name', { defaultValue: 'Customer name' })}
        placeholder={t('offers.customer_name', { defaultValue: 'Customer name' })}
      />
      <input
        className="oe-input w-full"
        type="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        aria-label={t('offers.customer_email', { defaultValue: 'E-mail' })}
        placeholder={t('offers.customer_email', { defaultValue: 'E-mail' })}
      />
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={asClient} onChange={(e) => setAsClient(e.target.checked)} />
        {t('offers.set_project_client', { defaultValue: 'Also set as the project client' })}
      </label>
      {error && <p className="text-xs text-semantic-error">{error}</p>}
      <Button size="sm" type="submit" disabled={busy || !name.trim()}>
        {t('offers.add_customer', { defaultValue: 'Add customer' })}
      </Button>
    </form>
  );
}

/** The customer's missing billing address, entered where the offer asks for it. */
export function CustomerAddressForm({ contactId, address, onSaved }: { contactId: string; address: PostalAddress; onSaved: () => void }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<PostalAddress>(address);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const fields = [
    { key: 'street', label: t('projects.address_street', { defaultValue: 'Street' }), autoComplete: 'street-address', wide: true },
    { key: 'postcode', label: t('contacts.field_postcode', { defaultValue: 'Postcode' }), autoComplete: 'postal-code', wide: false },
    { key: 'city', label: t('contacts.field_city', { defaultValue: 'City' }), autoComplete: 'address-level2', wide: false },
    { key: 'state', label: t('contacts.field_state', { defaultValue: 'State / region' }), autoComplete: 'address-level1', wide: true },
  ] as const;
  const complete = Boolean(draft.street?.trim() && draft.city?.trim());

  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await saveBillingAddress(contactId, draft);
      onSaved();
    } catch (e) {
      setError(getErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="mt-3 grid grid-cols-2 gap-2"
      data-testid="offer-customer-address"
      onSubmit={(e) => {
        e.preventDefault();
        if (complete) void save();
      }}
    >
      {fields.map((f) => (
        <input
          key={f.key}
          className={`oe-input w-full ${f.wide ? 'col-span-2' : ''}`}
          value={draft[f.key] ?? ''}
          autoComplete={f.autoComplete}
          onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value }))}
          aria-label={f.label}
          placeholder={f.label}
        />
      ))}
      {error && <p className="col-span-2 text-xs text-semantic-error">{error}</p>}
      <span className="col-span-2">
        <Button size="sm" type="submit" disabled={busy || !complete}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      </span>
    </form>
  );
}

/** Confirm an acceptance: date, which optional items the customer took, and the contract step. */
export function AcceptDialog({
  offer,
  canCreateContract,
  pending,
  onConfirm,
  onCancel,
}: {
  offer: Offer;
  canCreateContract: boolean;
  pending: boolean;
  onConfirm: (body: { accepted_on: string; optional_ordinals: string[]; create_contract: boolean }) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [ticked, setTicked] = useState<string[]>([]);
  const [contract, setContract] = useState(canCreateContract);
  const toggle = (ordinal: string) => setTicked((cur) => (cur.includes(ordinal) ? cur.filter((o) => o !== ordinal) : [...cur, ordinal]));

  const dismiss = useDismiss({ onClose: onCancel });
  return (
    <div {...dismiss} role="dialog" aria-modal="true" aria-label={t('offers.mark_accepted', { defaultValue: 'Mark accepted' })} className="fixed inset-0 z-modal flex items-center justify-center bg-black/40">
      <div className="w-full max-w-md space-y-3 rounded-lg bg-surface-primary p-5 shadow-xl">
        <h2 className="text-base font-semibold">{t('offers.mark_accepted', { defaultValue: 'Mark accepted' })}</h2>
        <label className="block text-sm">
          {t('offers.accepted_on', { defaultValue: 'Accepted on' })}
          <input type="date" className="mt-1 oe-input w-full" value={date} onChange={(e) => setDate(e.target.value)} />
        </label>
        {offer.totals.not_included.length > 0 && (
          <fieldset>
            <legend className="text-sm font-medium">{t('offers.accept_options', { defaultValue: 'Optional items the customer took' })}</legend>
            {offer.totals.not_included.map((n) => (
              <label key={n.ordinal} className="flex items-center gap-2 py-0.5 text-sm">
                <input type="checkbox" checked={ticked.includes(n.ordinal)} onChange={() => toggle(n.ordinal)} />
                <span>
                  {n.ordinal} {n.description}
                </span>
                <span className="ml-auto tabular-nums">{n.total}</span>
              </label>
            ))}
          </fieldset>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={contract && canCreateContract} disabled={!canCreateContract} onChange={(e) => setContract(e.target.checked)} />
          {t('offers.create_contract', { defaultValue: 'Create client contract' })}
        </label>
        {!canCreateContract && (
          <p role="note" data-testid="contract-blocked-reason" className="text-xs text-content-tertiary">
            {t('offers.contract_needs_permission', { defaultValue: 'You can accept the offer, but creating the contract needs the contracts permission.' })}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onCancel}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button size="sm" disabled={pending} onClick={() => onConfirm({ accepted_on: date, optional_ordinals: ticked, create_contract: contract && canCreateContract })}>
            {t('offers.mark_accepted', { defaultValue: 'Mark accepted' })}
          </Button>
        </div>
      </div>
    </div>
  );
}

type MarkupPresentation = Offer['markup_presentation'];

/** Whether markups are folded into the unit prices (the client sees no markup line) or printed as lines. */
export function MarkupPresentationField({
  value,
  readOnly,
  onChange,
}: {
  value: MarkupPresentation;
  readOnly: boolean;
  onChange: (next: MarkupPresentation) => void;
}) {
  const { t } = useTranslation();
  const spread = value === 'spread';
  return (
    <fieldset className="mt-3" disabled={readOnly}>
      <label className="inline-flex items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          data-testid="offer-spread-markups"
          checked={spread}
          onChange={(e) => onChange(e.target.checked ? 'spread' : 'lines')}
        />
        {t('offers.markups.distribute', { defaultValue: 'Distribute markups into unit prices' })}
      </label>
      <p className="mt-1 text-xs text-content-tertiary" data-testid="offer-rounding-note">
        {spread
          ? t('offers.markups.distribute_hint', {
              defaultValue:
                'Overhead, profit, contingency and the other percentage markups are folded into each line\'s unit price, so the client sees no markup lines. The lines add up to the offer total exactly: the cents lost by rounding unit prices go to the largest line with quantity 1 or a lump sum, otherwise to the largest line.',
            })
          : t('offers.markups.lines_hint', {
              defaultValue: 'Lines show your prices before markups; each markup prints as its own line.',
            })}
      </p>
      {!spread && (
        <div className="mt-2">
          {(['lines', 'section'] as const).map((m) => (
            <label key={m} className="mr-4 inline-flex items-center gap-1 text-sm">
              <input type="radio" name="markup" checked={value === m} onChange={() => onChange(m)} />
              {t(`offers.markups.${m}`, { defaultValue: m })}
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

const PREVIEW_ROWS = 6;

/** Side by side: the unit prices before markups and as the customer sees them; the total is the same either way. */
export function MarkupPreviewTable({ preview, spread }: { preview: MarkupPreview; spread: boolean }) {
  const { t } = useTranslation();
  const rows = preview.rows.filter((r) => r.role !== 'optional' && r.role !== 'alternative' && r.unit_rate_before !== '');
  if (rows.length === 0) return null;
  const shown = rows.slice(0, PREVIEW_ROWS);
  const money = (v: string) => formatCurrency(Number(v), preview.currency);
  return (
    <div className="mt-3 rounded-lg border border-border-light p-3" data-testid="offer-markup-preview">
      <p className="text-sm font-medium">{t('offers.markups.preview_title', { defaultValue: 'What the customer sees' })}</p>
      <table className="mt-2 w-full text-xs">
        <thead>
          <tr className="text-left text-content-tertiary">
            <th className="pr-2 font-normal">{t('offers.markups.col_item', { defaultValue: 'Item' })}</th>
            <th className="pr-2 text-right font-normal">{t('offers.markups.col_before', { defaultValue: 'Your price' })}</th>
            <th className="text-right font-normal">{t('offers.markups.col_shown', { defaultValue: 'Customer price' })}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => (
            <tr key={`${r.ordinal}|${r.description}`} data-testid="offer-markup-preview-row">
              <td className="max-w-[12rem] truncate pr-2" title={r.description}>
                {r.ordinal} {r.description}
              </td>
              <td className={`pr-2 text-right tabular-nums ${spread ? 'text-content-tertiary line-through' : ''}`}>{money(r.unit_rate_before)}</td>
              <td className={`text-right tabular-nums ${spread ? 'font-medium' : 'text-content-tertiary'}`}>
                {money(spread ? r.unit_rate_after : r.unit_rate_before)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > shown.length && (
        <p className="mt-1 text-xs text-content-tertiary">
          {t('offers.markups.more_rows', { count: rows.length - shown.length, defaultValue: 'and {{count}} more items' })}
        </p>
      )}
      {!spread && preview.markups.length > 0 && (
        <ul className="mt-2 text-xs" data-testid="offer-markup-preview-lines">
          {preview.markups.map((m) => (
            <li key={m.label} className="flex justify-between">
              <span>{m.label}</span>
              <span className="tabular-nums">{money(m.amount)}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-xs font-medium" data-testid="offer-markup-preview-total">
        {preview.totals_match
          ? t('offers.markups.total_same', { net: money(preview.net_folded), defaultValue: 'Offer total {{net}}, the same in both views.' })
          : t('offers.markups.total_differs', { defaultValue: 'The two views differ in total. Check the estimate markups.' })}
      </p>
      {spread && preview.residual && (
        <p className="mt-1 text-xs text-content-tertiary" data-testid="offer-markup-preview-residual">
          {t('offers.markups.residual_note', {
            amount: money(preview.residual.amount),
            ordinal: preview.residual.ordinal,
            defaultValue: 'Rounding cents ({{amount}}) sit on item {{ordinal}}, so the lines add up to the total exactly.',
          })}
        </p>
      )}
    </div>
  );
}

/** Explains the DRAFT watermark and where it goes; the issue button sits in the page header. */
export function DraftNotice() {
  const { t } = useTranslation();
  return (
    <div
      role="note"
      data-testid="offer-draft-notice"
      className="rounded-lg border border-border-light bg-surface-secondary px-3 py-2 text-sm text-content-secondary"
    >
      <span>
        {t('offers.draft_notice', {
          defaultValue: 'This offer is a draft. The preview and any download carry a DRAFT watermark until you issue it.',
        })}
      </span>
    </div>
  );
}

/** Takes back a revision created by mistake; the offer it replaced is in force again. */
export function DiscardRevision({ offer, onDiscarded, onError }: { offer: Offer; onDiscarded: (current: Offer) => void; onError: (title: string, e: unknown) => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  if (!offer.discardable) return null;
  const label = t('offers.discard_revision', { defaultValue: 'Discard draft revision' });
  const discard = async () => {
    setPending(true);
    try {
      onDiscarded(await discardRevision(offer.id));
    } catch (e) {
      onError(label, e);
    } finally {
      setPending(false);
      setOpen(false);
    }
  };
  return (
    <>
      <Button size="sm" variant="ghost" icon={<Undo2 size={14} />} onClick={() => setOpen(true)}>
        {label}
      </Button>
      <ConfirmDialog
        open={open}
        variant="danger"
        loading={pending}
        title={label}
        message={t('offers.discard_revision_text', {
          rev: offer.revision,
          defaultValue: 'Revision {{rev}} and its changes are deleted. If it replaced a sent offer, that offer returns to its earlier status.',
        })}
        confirmLabel={label}
        cancelLabel={t('common.cancel', { defaultValue: 'Cancel' })}
        onConfirm={() => void discard()}
        onCancel={() => setOpen(false)}
      />
    </>
  );
}

/** Confirms the one step that freezes the offer and removes the watermark. */
export function IssueConfirm({
  open,
  number,
  pending,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  number: string;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  return (
    <ConfirmDialog
      open={open}
      variant="warning"
      loading={pending}
      title={t('offers.issue_title', { number, defaultValue: 'Issue offer {{number}}?' })}
      message={t('offers.issue_message', {
        defaultValue:
          'The offer is frozen with its current prices and marked as sent. The DRAFT watermark disappears and the final PDF downloads. Later changes need a new revision.',
      })}
      confirmLabel={t('offers.issue_offer', { defaultValue: 'Issue offer' })}
      cancelLabel={t('common.cancel', { defaultValue: 'Cancel' })}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  );
}
