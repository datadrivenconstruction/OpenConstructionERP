// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Settings > Profile: the account's second factor (authenticator app + recovery
 * codes), and for admins the roles that must use one.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ShieldCheck } from 'lucide-react';
import { Button, Card, CardContent, CardHeader, Input } from '@/shared/ui';
import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import { formatDateValue } from '@/shared/lib/formatters';
import { useToastStore } from '@/stores/useToastStore';
import { createPasskey, passkeysSupported } from '@/features/auth/passkey';

interface Passkey {
  id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
}

function PasskeysSection({ onCodes }: { onCodes: (codes: string[]) => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [name, setName] = useState('');
  const [removing, setRemoving] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const { data: keys = [] } = useQuery({
    queryKey: ['me', 'mfa', 'passkeys'],
    queryFn: async () => (await apiGet<{ items: Passkey[]; total: number }>('/v1/users/me/mfa/passkeys/')).items,
  });
  const refresh = () => void qc.invalidateQueries({ queryKey: ['me', 'mfa'] });
  const onError = (e: Error) => addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: e.message });
  const add = useMutation({
    mutationFn: async () => {
      const o = await apiPost<{ options: Record<string, unknown>; state: string }>('/v1/users/me/mfa/passkeys/options/', {});
      const credential = await createPasskey(o.options);
      return apiPost<{ recovery_codes: string[] }>('/v1/users/me/mfa/passkeys/', { state: o.state, credential, name: name.trim() });
    },
    onSuccess: (d) => {
      setName('');
      if (d.recovery_codes.length) onCodes(d.recovery_codes);
      refresh();
    },
    onError,
  });
  const remove = useMutation({
    mutationFn: (id: string) => apiPost(`/v1/users/me/mfa/passkeys/${id}/delete/`, { password }),
    onSuccess: () => {
      setRemoving(null);
      setPassword('');
      refresh();
    },
    onError,
  });

  return (
    <div className="space-y-2 border-t border-border-light pt-3" data-testid="passkeys">
      <p className="text-sm font-medium text-content-primary">{t('settings.passkeys_title', { defaultValue: 'Passkeys' })}</p>
      <p className="text-xs text-content-secondary">
        {t('settings.passkeys_hint', {
          defaultValue: 'Use your device (fingerprint, face, PIN) or a security key instead of typing a code.',
        })}
      </p>
      {keys.map((k) => (
        <div key={k.id} className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-content-primary">{k.name}</span>
          <span className="text-content-tertiary text-xs">{formatDateValue(k.created_at, { dateStyle: 'medium' })}</span>
          {removing === k.id ? (
            <>
              <Input
                type="password"
                label={t('settings.current_password', { defaultValue: 'Current password' })}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
              />
              <Button variant="danger" size="sm" onClick={() => remove.mutate(k.id)} loading={remove.isPending} disabled={!password}>
                {t('settings.passkey_remove', { defaultValue: 'Remove' })}
              </Button>
            </>
          ) : (
            <Button variant="ghost" size="sm" onClick={() => setRemoving(k.id)}>
              {t('settings.passkey_remove', { defaultValue: 'Remove' })}
            </Button>
          )}
        </div>
      ))}
      {passkeysSupported() ? (
        <div className="flex flex-wrap items-end gap-2">
          <Input
            label={t('settings.passkey_name', { defaultValue: 'Name (e.g. work laptop)' })}
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={100}
          />
          <Button variant="secondary" onClick={() => add.mutate()} loading={add.isPending}>
            {t('settings.passkey_add', { defaultValue: 'Add a passkey' })}
          </Button>
        </div>
      ) : (
        <p className="text-xs text-content-tertiary">
          {t('settings.passkeys_unsupported', { defaultValue: 'This browser does not support passkeys.' })}
        </p>
      )}
    </div>
  );
}

interface MfaStatus {
  totp_enabled: boolean;
  passkeys: number;
  recovery_codes_left: number;
  required: boolean;
  locked: boolean;
}

const ROLES = ['admin', 'manager', 'editor', 'viewer'] as const;

function RecoveryCodes({ codes }: { codes: string[] }) {
  const { t } = useTranslation();
  return (
    <div className="space-y-2" data-testid="mfa-new-recovery-codes">
      <p className="text-sm text-content-secondary">
        {t('auth.mfa_recovery_save', {
          defaultValue: 'Save these recovery codes somewhere safe. Each works once if you lose your phone. They are not shown again.',
        })}
      </p>
      <pre className="rounded-lg bg-surface-secondary p-3 text-sm font-mono">{codes.join('\n')}</pre>
    </div>
  );
}

export function MfaCard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { data: status } = useQuery({ queryKey: ['me', 'mfa'], queryFn: () => apiGet<MfaStatus>('/v1/users/me/mfa/') });
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null);
  const [disabling, setDisabling] = useState(false);
  const onError = (e: Error) => addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: e.message });
  const done = () => {
    setCode('');
    setPassword('');
    void qc.invalidateQueries({ queryKey: ['me', 'mfa'] });
  };

  const start = useMutation({
    mutationFn: () => apiPost<{ secret: string; otpauth_uri: string }>('/v1/users/me/mfa/totp/setup/', {}),
    onSuccess: (d) => {
      setCodes(null);
      setSetup(d);
    },
    onError,
  });
  const enable = useMutation({
    mutationFn: () => apiPost<{ recovery_codes: string[] }>('/v1/users/me/mfa/totp/enable/', { code: code.trim() }),
    onSuccess: (d) => {
      setSetup(null);
      setCodes(d.recovery_codes);
      done();
    },
    onError,
  });
  const disable = useMutation({
    mutationFn: () => apiPost('/v1/users/me/mfa/totp/disable/', { password, code: code.trim() }),
    onSuccess: () => {
      setDisabling(false);
      done();
    },
    onError,
  });
  const regenerate = useMutation({
    mutationFn: () => apiPost<{ recovery_codes: string[] }>('/v1/users/me/mfa/recovery-codes/', { code: code.trim() }),
    onSuccess: (d) => {
      setCodes(d.recovery_codes);
      done();
    },
    onError,
  });

  return (
    <Card className="lg:col-span-2" data-testid="mfa-card">
      <CardHeader
        title={t('settings.mfa_title', { defaultValue: 'Two-factor authentication' })}
        subtitle={t('settings.mfa_subtitle', {
          defaultValue: 'A code from an authenticator app is asked after your password. Single sign-on uses your identity provider instead.',
        })}
        action={<ShieldCheck size={20} className="text-content-tertiary" aria-hidden="true" />}
      />
      <CardContent className="space-y-3">
        {status && (
          <p className="text-sm text-content-primary">
            {status.totp_enabled || status.passkeys > 0
              ? t('settings.mfa_on', {
                  defaultValue: 'On. Recovery codes left: {{count}}.',
                  count: status.recovery_codes_left,
                })
              : status.required
                ? t('settings.mfa_required_off', { defaultValue: 'Off. Your role requires it: you will set it up at your next sign-in.' })
                : t('settings.mfa_off', { defaultValue: 'Off.' })}
          </p>
        )}
        {codes && <RecoveryCodes codes={codes} />}
        <PasskeysSection onCodes={setCodes} />

        {status && !status.totp_enabled && !setup && (
          <Button variant="secondary" onClick={() => start.mutate()} loading={start.isPending}>
            {t('settings.mfa_set_up', { defaultValue: 'Set up authenticator app' })}
          </Button>
        )}
        {setup && (
          <div className="space-y-2">
            <p className="text-sm text-content-secondary">
              {t('auth.mfa_enrol_hint', {
                defaultValue: 'Your organisation requires a second factor. Add this key to an authenticator app, then enter the 6-digit code it shows.',
              })}
            </p>
            <code className="block break-all rounded bg-surface-secondary p-2 font-mono">{setup.secret}</code>
            <a className="text-sm text-oe-blue underline" href={setup.otpauth_uri}>
              {t('auth.mfa_open_app', { defaultValue: 'Open in authenticator app' })}
            </a>
            <Input label={t('auth.mfa_code_label', { defaultValue: 'Code' })} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" inputMode="numeric" />
            <Button variant="primary" onClick={() => enable.mutate()} loading={enable.isPending} disabled={code.trim().length < 6}>
              {t('settings.mfa_turn_on', { defaultValue: 'Turn on' })}
            </Button>
          </div>
        )}

        {status?.totp_enabled && (
          <div className="space-y-2">
            <Input label={t('auth.mfa_code_label', { defaultValue: 'Code' })} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" />
            {disabling && (
              <Input
                type="password"
                label={t('settings.current_password', { defaultValue: 'Current password' })}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
              />
            )}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => regenerate.mutate()} loading={regenerate.isPending} disabled={code.trim().length < 6}>
                {t('settings.mfa_new_codes', { defaultValue: 'New recovery codes' })}
              </Button>
              {disabling ? (
                <Button variant="danger" onClick={() => disable.mutate()} loading={disable.isPending} disabled={code.trim().length < 6 || !password}>
                  {t('settings.mfa_turn_off', { defaultValue: 'Turn off' })}
                </Button>
              ) : (
                <Button variant="ghost" onClick={() => setDisabling(true)}>
                  {t('settings.mfa_turn_off', { defaultValue: 'Turn off' })}
                </Button>
              )}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function MfaPolicyPanel() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const { data } = useQuery({
    queryKey: ['mfa-policy'],
    queryFn: () => apiGet<{ required_roles: string[] }>('/v1/users/auth/mfa-policy/'),
  });
  const save = useMutation({
    mutationFn: (roles: string[]) => apiPut<{ required_roles: string[] }>('/v1/users/auth/mfa-policy/', { required_roles: roles }),
    onSuccess: (d) => qc.setQueryData(['mfa-policy'], d),
    onError: (e: Error) => addToast({ type: 'error', title: t('toasts.error', { defaultValue: 'Error' }), message: e.message }),
  });
  const current = new Set(data?.required_roles ?? []);
  return (
    <Card data-testid="mfa-policy">
      <CardHeader
        title={t('settings.mfa_policy_title', { defaultValue: 'Require two-factor authentication' })}
        subtitle={t('settings.mfa_policy_subtitle', {
          defaultValue: 'Password sign-ins of these roles must use an authenticator app. People without one set it up at their next sign-in.',
        })}
      />
      <CardContent className="flex flex-wrap gap-4">
        {ROLES.map((role) => (
          <label key={role} className="flex items-center gap-2 text-sm text-content-primary">
            <input
              type="checkbox"
              checked={current.has(role)}
              disabled={!data || save.isPending}
              onChange={(e) => {
                const next = new Set(current);
                if (e.target.checked) next.add(role);
                else next.delete(role);
                save.mutate([...next]);
              }}
            />
            {t(`users.roles.${role}`, { defaultValue: role.charAt(0).toUpperCase() + role.slice(1) })}
          </label>
        ))}
      </CardContent>
    </Card>
  );
}
