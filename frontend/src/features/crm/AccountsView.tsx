/**
 * Accounts tab: every account with its type, market segment and linked contacts.
 *
 * People live in the Contacts module. An account only links to them, so the
 * picker below offers existing contacts and nothing is typed in twice.
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, Star, Trash2, Unlink, Building2 } from 'lucide-react';
import { Button, Badge, ConfirmDialog, EmptyState } from '@/shared/ui';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { roleAtLeast, useRoleReason } from '@/shared/lib/permissionReason';
import { getErrorMessage } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import { fetchContacts, type Contact } from '@/features/contacts/api';
import {
  bulkDeleteAccounts,
  countSampleAccounts,
  deleteSampleAccounts,
  linkAccountContact,
  listAccountContacts,
  unlinkAccountContact,
  updateAccount,
  type Account,
  type AccountBulkDeleteResult,
} from './api';
import { ACCOUNT_TYPES, MARKET_SEGMENTS, accountTypeLabel, holdersLabel, marketSegmentLabel } from './crmLabels';

function contactName(c: Contact): string {
  return (
    [c.first_name, c.last_name].filter(Boolean).join(' ') ||
    c.company_name ||
    c.primary_email ||
    c.id
  );
}

export function AccountContactsPanel({ accountId }: { accountId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [pick, setPick] = useState('');
  const [role, setRole] = useState('');

  const linksQ = useQuery({
    queryKey: ['crm', 'account-contacts', accountId],
    queryFn: () => listAccountContacts(accountId),
  });
  const contactsQ = useQuery({
    queryKey: ['contacts', 'picker'],
    queryFn: () => fetchContacts({ limit: 500 }),
    staleTime: 60_000,
  });

  const linkedIds = useMemo(
    () => new Set((linksQ.data ?? []).map((l) => l.contact_id)),
    [linksQ.data],
  );
  const options = useMemo(
    () => (contactsQ.data?.items ?? []).filter((c) => !linkedIds.has(c.id)),
    [contactsQ.data, linkedIds],
  );

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['crm', 'account-contacts', accountId] });
    qc.invalidateQueries({ queryKey: ['crm', 'accounts'] });
  };
  const onError = (err: unknown) => addToast({ type: 'error', title: getErrorMessage(err) });

  const linkMut = useMutation({
    mutationFn: () => linkAccountContact(accountId, { contact_id: pick, role: role.trim() }),
    onSuccess: () => {
      setPick('');
      setRole('');
      refresh();
      addToast({ type: 'success', title: t('crm.acct_contact_linked', { defaultValue: 'Contact linked' }) });
    },
    onError,
  });
  const primaryMut = useMutation({
    mutationFn: (contactId: string) => linkAccountContact(accountId, { contact_id: contactId, is_primary: true }),
    onSuccess: refresh,
    onError,
  });
  const unlinkMut = useMutation({
    mutationFn: (contactId: string) => unlinkAccountContact(accountId, contactId),
    onSuccess: refresh,
    onError,
  });

  const links = linksQ.data ?? [];

  return (
    <div className="space-y-3 px-4 py-3">
      {links.length === 0 && !linksQ.isLoading ? (
        <p className="text-sm text-content-tertiary">
          {t('crm.acct_contacts_empty', { defaultValue: 'No contacts linked to this account yet.' })}
        </p>
      ) : (
        <ul className="divide-y divide-border-light">
          {links.map((l) => (
            <li key={l.contact_id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <span className="min-w-0">
                <span className="flex items-center gap-2 font-medium text-content-primary">
                  {l.display_name}
                  {l.is_primary && (
                    <Badge variant="blue">
                      {t('crm.acct_contact_primary', { defaultValue: 'Primary' })}
                    </Badge>
                  )}
                  {l.role && <span className="text-xs font-normal text-content-tertiary">{l.role}</span>}
                </span>
                <span className="block truncate text-xs text-content-tertiary">
                  {[l.email, l.phone].filter(Boolean).join(' · ')}
                </span>
              </span>
              <span className="flex shrink-0 gap-1">
                {!l.is_primary && (
                  <button
                    type="button"
                    className="rounded p-1 text-content-tertiary hover:bg-surface-secondary hover:text-content-primary"
                    title={t('crm.acct_make_primary', { defaultValue: 'Make primary contact' })}
                    aria-label={t('crm.acct_make_primary', { defaultValue: 'Make primary contact' })}
                    onClick={() => primaryMut.mutate(l.contact_id)}
                  >
                    <Star size={14} />
                  </button>
                )}
                <button
                  type="button"
                  className="rounded p-1 text-content-tertiary hover:bg-surface-secondary hover:text-semantic-error"
                  title={t('crm.acct_unlink_contact', { defaultValue: 'Unlink contact' })}
                  aria-label={t('crm.acct_unlink_contact', { defaultValue: 'Unlink contact' })}
                  onClick={() => unlinkMut.mutate(l.contact_id)}
                >
                  <Unlink size={14} />
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-[14rem] flex-1 text-xs text-content-secondary">
          {t('crm.acct_pick_contact', { defaultValue: 'Link an existing contact' })}
          <select
            value={pick}
            onChange={(e) => setPick(e.target.value)}
            className="oe-select mt-1 w-full"
            data-testid="account-contact-select"
          >
            <option value="">{t('crm.acct_pick_placeholder', { defaultValue: 'Select a contact' })}</option>
            {options.map((c) => (
              <option key={c.id} value={c.id}>
                {contactName(c)}
              </option>
            ))}
          </select>
        </label>
        <label className="w-40 text-xs text-content-secondary">
          {t('crm.acct_contact_role', { defaultValue: 'Role' })}
          <input
            value={role}
            maxLength={64}
            onChange={(e) => setRole(e.target.value)}
            className="oe-input mt-1 w-full"
          />
        </label>
        <Button
          variant="secondary"
          size="sm"
          disabled={!pick || linkMut.isPending}
          onClick={() => linkMut.mutate()}
        >
          {t('crm.acct_link_contact', { defaultValue: 'Link contact' })}
        </Button>
      </div>
    </div>
  );
}

/** Account type and market segment, saved as soon as one is picked. */
function AccountClassification({ account }: { account: Account }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const canEdit = roleAtLeast(useAuthStore((s) => s.userRole), 'editor');
  const editReason = useRoleReason(canEdit, 'editor');
  const saveMut = useMutation({
    mutationFn: (patch: { account_type?: string | null; market_segment?: string | null }) =>
      updateAccount(account.id, patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['crm', 'accounts'] }),
    onError: (err) => addToast({ type: 'error', title: getErrorMessage(err) }),
  });
  return (
    <div className="flex flex-wrap gap-2 px-4 pt-3" title={editReason}>
      <label className="min-w-[14rem] text-xs text-content-secondary">
        {t('crm.acct_type', { defaultValue: 'Account type' })}
        <AccountTypeSelect
          value={account.account_type ?? ''}
          disabled={!canEdit || saveMut.isPending}
          onChange={(v) => saveMut.mutate({ account_type: v || null })}
        />
      </label>
      <label className="min-w-[14rem] text-xs text-content-secondary">
        {t('crm.acct_segment', { defaultValue: 'Market segment' })}
        <MarketSegmentSelect
          value={account.market_segment ?? ''}
          disabled={!canEdit || saveMut.isPending}
          onChange={(v) => saveMut.mutate({ market_segment: v || null })}
        />
      </label>
    </div>
  );
}

interface CodeSelectProps {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

export function AccountTypeSelect({ value, onChange, disabled }: CodeSelectProps) {
  const { t } = useTranslation();
  return (
    <select
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      className="oe-select mt-1 w-full"
      data-testid="account-type-select"
    >
      <option value="">{t('crm.acct_not_set', { defaultValue: 'Not set' })}</option>
      {ACCOUNT_TYPES.map((code) => (
        <option key={code} value={code}>
          {accountTypeLabel(t, code)}
        </option>
      ))}
    </select>
  );
}

export function MarketSegmentSelect({ value, onChange, disabled }: CodeSelectProps) {
  const { t } = useTranslation();
  return (
    <select
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      className="oe-select mt-1 w-full"
      data-testid="market-segment-select"
    >
      <option value="">{t('crm.acct_not_set', { defaultValue: 'Not set' })}</option>
      {MARKET_SEGMENTS.map((code) => (
        <option key={code} value={code}>
          {marketSegmentLabel(t, code)}
        </option>
      ))}
    </select>
  );
}

export function AccountsView({ accounts }: { accounts: Account[] }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const userRole = useAuthStore((s) => s.userRole);
  const canDelete = roleAtLeast(userRole, 'manager');
  const deleteReason = useRoleReason(canDelete, 'manager');
  const isAdmin = roleAtLeast(userRole, 'admin');
  const [openId, setOpenId] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [kept, setKept] = useState<AccountBulkDeleteResult['refused']>([]);
  const { confirm, ...confirmProps } = useConfirm();

  const samplesQ = useQuery({
    queryKey: ['crm', 'sample-accounts'],
    queryFn: countSampleAccounts,
    enabled: isAdmin,
    retry: false,
  });
  const samples = samplesQ.data?.accounts ?? 0;

  // A row that left the list must not stay selected.
  const selected = accounts.filter((a) => picked.has(a.id));

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const removeAccounts = async (targets: Account[]) => {
    const ok = await confirm({
      title: t('crm.acct_delete_title', { defaultValue: 'Delete accounts?' }),
      message: t('crm.acct_delete_message', {
        defaultValue:
          'To be deleted: {{names}}. Accounts used by deals, leads, sub-accounts or logged activities are kept. Linked contacts stay in the contacts register. This cannot be undone.',
        names:
          fmtList(targets.slice(0, 5).map((a) => a.name)) + (targets.length > 5 ? ` (+${targets.length - 5})` : ''),
      }),
      confirmLabel: t('crm.acct_delete', { defaultValue: 'Delete account' }),
    });
    if (!ok) return;
    try {
      const result = await bulkDeleteAccounts(targets.map((a) => a.id));
      setKept(result.refused);
      setPicked(new Set());
      if (result.deleted.length > 0) {
        addToast({
          type: 'success',
          title: t('crm.acct_deleted', { defaultValue: 'Accounts deleted: {{n}}', n: result.deleted.length }),
        });
      }
    } catch (err) {
      addToast({ type: 'error', title: getErrorMessage(err) });
    } finally {
      qc.invalidateQueries({ queryKey: ['crm'] });
    }
  };

  const removeSamples = async () => {
    const ok = await confirm({
      title: t('crm.acct_samples_remove', { defaultValue: 'Remove sample accounts' }),
      message: t('crm.acct_samples_message', {
        defaultValue:
          'Sample accounts to be removed with their sample deals, leads and activities: {{n}}. Accounts you created are not touched. This cannot be undone.',
        n: samples,
      }),
    });
    if (!ok) return;
    try {
      const result = await deleteSampleAccounts();
      addToast({
        type: 'success',
        title: t('crm.acct_deleted', { defaultValue: 'Accounts deleted: {{n}}', n: result.accounts }),
      });
    } catch (err) {
      addToast({ type: 'error', title: getErrorMessage(err) });
    } finally {
      qc.invalidateQueries({ queryKey: ['crm'] });
    }
  };

  if (accounts.length === 0) {
    return (
      <EmptyState
        icon={<Building2 size={22} />}
        title={t('crm.acct_empty', { defaultValue: 'No accounts yet' })}
        description={t('crm.acct_empty_hint', {
          defaultValue: 'Accounts are created with the first deal. Contacts are then linked here.',
        })}
      />
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 border-b border-border-light px-4 py-2">
        <label className="flex items-center gap-2 text-xs text-content-secondary">
          <input
            type="checkbox"
            checked={selected.length === accounts.length}
            onChange={(e) => setPicked(e.target.checked ? new Set(accounts.map((a) => a.id)) : new Set())}
          />
          {t('crm.acct_select_all', { defaultValue: 'Select all' })}
        </label>
        <Button
          variant="secondary"
          size="sm"
          icon={<Trash2 size={14} />}
          disabled={selected.length === 0}
          disabledReason={deleteReason}
          onClick={() => void removeAccounts(selected)}
        >
          {t('crm.acct_delete_selected', { defaultValue: 'Delete selected ({{n}})', n: selected.length })}
        </Button>
        {isAdmin && samples > 0 && (
          <Button variant="ghost" size="sm" className="ml-auto" onClick={() => void removeSamples()}>
            {t('crm.acct_samples_remove', { defaultValue: 'Remove sample accounts' })}
          </Button>
        )}
      </div>

      {kept.length > 0 && (
        <div
          role="alert"
          className="mx-4 my-3 rounded-lg border border-semantic-error/40 bg-semantic-error/5 px-3 py-2 text-sm"
        >
          <p className="font-semibold text-content-primary">
            {t('crm.acct_kept_title', { defaultValue: 'Not deleted, because these accounts are in use' })}
          </p>
          <ul className="mt-1 space-y-0.5 text-xs text-content-secondary">
            {kept.map((r) => (
              <li key={r.id}>
                <span className="font-medium text-content-primary">{r.name}</span> ({holdersLabel(t, r.holders)})
              </li>
            ))}
          </ul>
          <p className="mt-1 text-xs text-content-tertiary">
            {t('crm.acct_kept_hint', {
              defaultValue: 'Move or delete these records first, then delete the account.',
            })}
          </p>
        </div>
      )}

      <ul className="divide-y divide-border-light" data-testid="accounts-view">
        {accounts.map((a) => {
          const open = openId === a.id;
          return (
            <li key={a.id}>
              <div className="flex items-center gap-2 px-4 hover:bg-surface-secondary">
                <input
                  type="checkbox"
                  checked={picked.has(a.id)}
                  onChange={() => toggle(a.id)}
                  aria-label={t('crm.acct_select', { defaultValue: 'Select {{name}}', name: a.name })}
                />
                <button
                  type="button"
                  className="flex min-w-0 flex-1 flex-wrap items-center gap-2 py-3 text-left text-sm"
                  aria-expanded={open}
                  onClick={() => setOpenId(open ? null : a.id)}
                >
                  {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                  <span className="font-medium text-content-primary">{a.name}</span>
                  {a.account_type && <Badge variant="neutral">{accountTypeLabel(t, a.account_type)}</Badge>}
                  {a.market_segment && <Badge variant="blue">{marketSegmentLabel(t, a.market_segment)}</Badge>}
                  {a.industry && !a.market_segment && (
                    <span className="text-xs text-content-tertiary">{a.industry}</span>
                  )}
                  {a.country && <span className="ml-auto text-xs text-content-tertiary">{a.country}</span>}
                </button>
                <Button
                  variant="ghost"
                  size="sm"
                  icon={<Trash2 size={14} />}
                  disabledReason={deleteReason}
                  aria-label={t('crm.acct_delete_named', { defaultValue: 'Delete {{name}}', name: a.name })}
                  onClick={() => void removeAccounts([a])}
                />
              </div>
              {open && (
                <>
                  <AccountClassification account={a} />
                  <AccountContactsPanel accountId={a.id} />
                </>
              )}
            </li>
          );
        })}
      </ul>
      <ConfirmDialog {...confirmProps} />
    </div>
  );
}
