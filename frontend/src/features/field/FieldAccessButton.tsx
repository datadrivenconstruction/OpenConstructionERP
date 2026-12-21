/**
 * "Field access": a manager lets a worker onto the field app of a project by
 * phone number. The one-time link and PIN come back to the manager to pass on,
 * so the flow works without an SMS gateway.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Smartphone } from 'lucide-react';

import { Button, WideModal } from '@/shared/ui';
import { apiDelete, apiGet, apiPost, getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { useAuthStore } from '@/stores/useAuthStore';

export interface FieldInvite {
  user_id: string;
  grant_id: string;
  phone: string;
  link_url: string;
  pin: string;
  expires_at: string;
}

export interface FieldGrant {
  id: string;
  phone: string | null;
  module_key: string;
  expires_at: string | null;
}

const E164 = /^\+[1-9]\d{6,14}$/;

/** Strip the spaces and dashes people type; the server wants E.164. */
export function normalisePhone(raw: string): string {
  return raw.trim().replace(/[\s-]/g, '');
}

export const isValidPhone = (raw: string): boolean => E164.test(normalisePhone(raw));

export function FieldAccessButton({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [phone, setPhone] = useState('');
  const [invite, setInvite] = useState<FieldInvite | null>(null);
  const role = useAuthStore((s) => s.userRole);

  const grants = useQuery({
    queryKey: ['field-grants', projectId],
    queryFn: () => apiGet<{ items: FieldGrant[] }>(`/v1/field-diary/grants/?project_id=${encodeURIComponent(projectId)}`).then((r) => r.items),
    enabled: open && !!projectId,
  });

  const inviteMut = useMutation({
    mutationFn: () =>
      apiPost<FieldInvite>('/v1/field-diary/invitations/', { phone: normalisePhone(phone), project_id: projectId }),
    onSuccess: (res) => {
      setInvite(res);
      setPhone('');
      void qc.invalidateQueries({ queryKey: ['field-grants', projectId] });
    },
    onError: (err) =>
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(err) }),
  });

  const revokeMut = useMutation({
    mutationFn: (id: string) => apiDelete(`/v1/field-diary/grants/${id}/`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['field-grants', projectId] }),
    onError: (err) =>
      addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(err) }),
  });

  const copy = (text: string) => {
    void navigator.clipboard?.writeText(text).then(() =>
      addToast({ type: 'success', title: t('common.copied', { defaultValue: 'Copied' }) }),
    );
  };

  const phoneOk = isValidPhone(phone);
  // The server refuses everyone below manager; do not offer what would fail.
  if (role !== 'admin' && role !== 'manager') return null;

  return (
    <>
      <Button
        variant="secondary"
        size="sm"
        icon={<Smartphone size={14} />}
        onClick={() => setOpen(true)}
        disabled={!projectId}
        data-testid="field-access-open"
      >
        {t('field.access_button', { defaultValue: 'Field access' })}
      </Button>
      <WideModal
        open={open}
        onClose={() => {
          setOpen(false);
          setInvite(null);
        }}
        size="md"
        title={t('field.access_title', { defaultValue: 'Field app access' })}
        subtitle={t('field.access_hint', {
          defaultValue:
            "Enter a worker's mobile number to give them the field app. Pass on the one-time link and PIN; they expire soon.",
        })}
        testId="field-access-modal"
      >
        <div className="space-y-4">
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (phoneOk) inviteMut.mutate();
            }}
          >
            <label className="min-w-[14rem] flex-1 text-sm text-content-secondary">
              {t('field.access_phone', { defaultValue: 'Mobile number (with country code)' })}
              <input
                type="tel"
                inputMode="tel"
                autoComplete="off"
                placeholder="+49 170 1234567"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                aria-invalid={phone !== '' && !phoneOk}
                data-testid="field-access-phone"
                className="oe-input mt-1 h-9 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm"
              />
            </label>
            <Button type="submit" variant="primary" size="sm" disabled={!phoneOk} loading={inviteMut.isPending}>
              {t('field.access_invite', { defaultValue: 'Create link' })}
            </Button>
          </form>

          {invite && (
            <div className="space-y-2 rounded-lg border border-border bg-surface-secondary/40 p-3" data-testid="field-access-result">
              <p className="break-all text-sm text-content-primary">{invite.link_url}</p>
              <p className="text-sm text-content-secondary">
                PIN <span className="font-mono text-content-primary">{invite.pin}</span>
              </p>
              <div className="flex gap-2">
                <Button variant="ghost" size="sm" onClick={() => copy(invite.link_url)}>
                  {t('common.copy', { defaultValue: 'Copy' })}
                </Button>
                <Button variant="ghost" size="sm" onClick={() => copy(invite.pin)}>
                  PIN: {t('common.copy', { defaultValue: 'Copy' })}
                </Button>
              </div>
            </div>
          )}

          {grants.isError ? (
            <p className="text-sm text-semantic-error">{getErrorMessage(grants.error)}</p>
          ) : (grants.data ?? []).length === 0 ? (
            !grants.isLoading && (
              <p className="text-sm text-content-tertiary" data-testid="field-access-none">
                {t('field.access_none', { defaultValue: 'Nobody has field access to this project yet.' })}
              </p>
            )
          ) : (
            <ul className="divide-y divide-border-light" data-testid="field-access-list">
              {(grants.data ?? []).map((g) => (
                <li key={g.id} className="flex items-center justify-between gap-2 py-2 text-sm">
                  <span className="text-content-primary">{g.phone ?? g.id}</span>
                  <Button variant="ghost" size="sm" onClick={() => revokeMut.mutate(g.id)} loading={revokeMut.isPending}>
                    {t('common.revoke', { defaultValue: 'Revoke' })}
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </WideModal>
    </>
  );
}
