// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Second sign-in step after a correct password: a code from the authenticator
 * app (or one recovery code), or, when the role must use MFA and has none yet,
 * the authenticator setup itself.
 */
import { useEffect, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input } from '@/shared/ui';
import { extractErrorMessageFromBody } from '@/shared/lib/api';
import { getPasskey, passkeysSupported } from './passkey';

export interface MfaChallenge {
  mfa_required: true;
  mfa_token: string;
  step: 'verify' | 'enrol';
  methods: string[];
  expires_in: number;
}

export interface MfaTokens {
  access_token: string;
  refresh_token: string;
  recovery_codes?: string[];
}

export function isMfaChallenge(data: unknown): data is MfaChallenge {
  return Boolean(data && typeof data === 'object' && (data as { mfa_required?: unknown }).mfa_required === true);
}

async function post<T>(path: string, body: unknown): Promise<{ ok: boolean; data: T | null; error: string }> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  return { ok: res.ok, data: res.ok ? (data as T) : null, error: res.ok ? '' : extractErrorMessageFromBody(data) || '' };
}

export function MfaLoginStep({
  challenge,
  onSuccess,
  onCancel,
}: {
  challenge: MfaChallenge;
  onSuccess: (tokens: MfaTokens) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [codes, setCodes] = useState<MfaTokens | null>(null);
  const enrol = challenge.step === 'enrol';

  useEffect(() => {
    if (!enrol) return;
    void post<{ secret: string; otpauth_uri: string }>('/api/v1/users/auth/mfa/enrol/start/', { mfa_token: challenge.mfa_token }).then(
      (r) => (r.ok ? setSetup(r.data) : setError(r.error || t('auth.mfa_expired', { defaultValue: 'Sign-in step expired. Sign in again.' }))),
    );
  }, [enrol, challenge.mfa_token, t]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    const r = await post<MfaTokens>(enrol ? '/api/v1/users/auth/mfa/enrol/complete/' : '/api/v1/users/auth/mfa/verify/', {
      mfa_token: challenge.mfa_token,
      code: code.trim(),
    });
    setBusy(false);
    if (!r.ok || !r.data) {
      setError(r.error || t('auth.mfa_code_invalid', { defaultValue: 'The code is not valid.' }));
      return;
    }
    if (r.data.recovery_codes?.length) setCodes(r.data);
    else onSuccess(r.data);
  };

  const usePasskey = async () => {
    setBusy(true);
    setError('');
    try {
      const o = await post<{ options: Record<string, unknown>; state: string }>('/api/v1/users/auth/mfa/webauthn/options/', {
        mfa_token: challenge.mfa_token,
      });
      if (!o.ok || !o.data) throw new Error(o.error);
      const credential = await getPasskey(o.data.options);
      const r = await post<MfaTokens>('/api/v1/users/auth/mfa/webauthn/verify/', {
        mfa_token: challenge.mfa_token,
        state: o.data.state,
        credential,
      });
      if (!r.ok || !r.data) throw new Error(r.error);
      onSuccess(r.data);
    } catch (err) {
      // The browser's own errors (cancelled, timed out) are English prose with a link to the specification.
      const msg = err instanceof Error && !(err instanceof DOMException) ? err.message : '';
      setError(msg ? msg : t('auth.passkey_failed', { defaultValue: 'The passkey was not accepted. Try again or use a code.' }));
    } finally {
      setBusy(false);
    }
  };
  const canPasskey = !enrol && challenge.methods.includes('webauthn') && passkeysSupported();

  if (codes) {
    return (
      <div className="space-y-3" data-testid="mfa-recovery-codes">
        <p className="text-sm text-content-secondary">
          {t('auth.mfa_recovery_save', {
            defaultValue: 'Save these recovery codes somewhere safe. Each works once if you lose your phone. They are not shown again.',
          })}
        </p>
        <pre className="rounded-lg bg-surface-secondary p-3 text-sm font-mono grid grid-cols-2 gap-1">
          {codes.recovery_codes?.join('\n')}
        </pre>
        <Button variant="primary" className="w-full" onClick={() => onSuccess(codes)}>
          {t('auth.mfa_recovery_saved', { defaultValue: 'I have saved them, continue' })}
        </Button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4" data-testid="mfa-step">
      <h2 className="text-lg font-semibold text-content-primary">
        {enrol
          ? t('auth.mfa_enrol_title', { defaultValue: 'Set up two-factor authentication' })
          : t('auth.mfa_verify_title', { defaultValue: 'Two-factor authentication' })}
      </h2>
      {enrol ? (
        <div className="space-y-2 text-sm text-content-secondary">
          <p>
            {t('auth.mfa_enrol_hint', {
              defaultValue: 'Your organisation requires a second factor. Add this key to an authenticator app, then enter the 6-digit code it shows.',
            })}
          </p>
          {setup && (
            <>
              <code className="block break-all rounded bg-surface-secondary p-2 font-mono text-content-primary" data-testid="mfa-secret">
                {setup.secret}
              </code>
              <a className="text-oe-blue underline" href={setup.otpauth_uri}>
                {t('auth.mfa_open_app', { defaultValue: 'Open in authenticator app' })}
              </a>
            </>
          )}
        </div>
      ) : (
        <p className="text-sm text-content-secondary">
          {t('auth.mfa_verify_hint', {
            defaultValue: 'Enter the 6-digit code from your authenticator app, or one of your recovery codes.',
          })}
        </p>
      )}
      {canPasskey && (
        <Button type="button" variant="primary" className="w-full" onClick={usePasskey} loading={busy} data-testid="mfa-passkey">
          {t('auth.passkey_use', { defaultValue: 'Use a passkey' })}
        </Button>
      )}
      <Input
        label={t('auth.mfa_code_label', { defaultValue: 'Code' })}
        value={code}
        onChange={(e) => setCode(e.target.value)}
        autoComplete="one-time-code"
        inputMode={enrol ? 'numeric' : 'text'}
        autoFocus
        required
        error={error || undefined}
      />
      <div className="flex gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>
          {t('common.back', { defaultValue: 'Back' })}
        </Button>
        <Button type="submit" variant="primary" className="flex-1" loading={busy} disabled={code.trim().length < 6}>
          {t('auth.mfa_verify_submit', { defaultValue: 'Verify' })}
        </Button>
      </div>
    </form>
  );
}
