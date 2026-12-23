// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Confirms a second-factor change: the password, plus a code or passkey once the account has a factor. */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input } from '@/shared/ui';
import { apiPost } from '@/shared/lib/api';
import { getPasskey, passkeysSupported } from '@/features/auth/passkey';

export interface StepUpProof {
  password: string;
  code?: string;
  passkey?: { state: string; credential: Record<string, unknown> };
}

export interface FactorStatus {
  totp_enabled: boolean;
  passkeys: number;
}

export function StepUpForm({
  status,
  submitLabel,
  danger = false,
  allowRecovery = true,
  busy,
  onConfirm,
  onCancel,
}: {
  status: FactorStatus;
  submitLabel: string;
  danger?: boolean;
  allowRecovery?: boolean;
  busy: boolean;
  onConfirm: (proof: StepUpProof) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [asking, setAsking] = useState(false);
  const hasFactor = status.totp_enabled || status.passkeys > 0;
  const askCode = hasFactor && (allowRecovery || status.totp_enabled);
  const canPasskey = status.passkeys > 0 && passkeysSupported();

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError('');
    onConfirm(askCode ? { password, code: code.trim() } : { password });
    // A code works once, so a retry needs another one.
    setCode('');
  };

  const confirmWithPasskey = async () => {
    setAsking(true);
    setError('');
    try {
      const o = await apiPost<{ options: Record<string, unknown>; state: string }>('/v1/users/me/mfa/step-up/options/', {});
      onConfirm({ password, passkey: { state: o.state, credential: await getPasskey(o.options) } });
    } catch {
      setError(t('auth.passkey_failed', { defaultValue: 'The passkey was not accepted. Try again or use a code.' }));
    } finally {
      setAsking(false);
    }
  };

  return (
    <form onSubmit={submit} className="w-full space-y-2 rounded-lg border border-border-light p-3" data-testid="step-up">
      <p className="text-sm text-content-secondary">
        {hasFactor
          ? t('settings.step_up_hint', {
              defaultValue: 'Confirm with your password and a second factor: a code from your authenticator app, a recovery code or a passkey.',
            })
          : t('settings.step_up_password_hint', { defaultValue: 'Enter your password to continue.' })}
      </p>
      {hasFactor && !allowRecovery && (
        <p className="text-xs text-content-tertiary">
          {t('settings.step_up_no_recovery', { defaultValue: 'A recovery code is not accepted for this step.' })}
        </p>
      )}
      <Input
        type="password"
        label={t('settings.current_password', { defaultValue: 'Current password' })}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        autoComplete="current-password"
      />
      {askCode && (
        <Input
          label={t('auth.mfa_code_label', { defaultValue: 'Code' })}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          autoComplete="one-time-code"
        />
      )}
      {error && (
        <p role="alert" className="text-sm text-semantic-error">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {(askCode || !hasFactor) && (
          <Button
            type="submit"
            size="sm"
            variant={danger ? 'danger' : 'primary'}
            loading={busy}
            disabled={asking || !password || (askCode && code.trim().length < 6)}
          >
            {submitLabel}
          </Button>
        )}
        {canPasskey && (
          <Button type="button" size="sm" variant="secondary" onClick={() => void confirmWithPasskey()} loading={asking} disabled={busy || !password}>
            {t('auth.passkey_use', { defaultValue: 'Use a passkey' })}
          </Button>
        )}
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
      </div>
    </form>
  );
}
