// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Landing page after a SAML sign-in. The server validated the IdP response and sent a
 * one-time code; it is swapped here for the session tokens, never put in a cookie.
 */
import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { readRememberChoice, useAuthStore } from '@/stores/useAuthStore';
import { safeNextPath } from './nextPath';

export function SamlCallback() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const setTokens = useAuthStore((s) => s.setTokens);
  const [error, setError] = useState('');
  const { t } = useTranslation();
  const started = useRef(false); // StrictMode re-runs effects; the code opens once

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const failed = searchParams.get('error');
    if (failed) {
      setError(t(`saml.errors.${failed}`, { defaultValue: t('saml.errors.generic', { defaultValue: 'The identity provider sign-in could not be accepted.' }) }));
      return;
    }
    const code = searchParams.get('code');
    if (!code) {
      setError(t('saml.errors.no_code', { defaultValue: 'No sign-in code was received. Please try again.' }));
      return;
    }
    fetch('/api/v1/saml/exchange/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    })
      .then(async (res) => {
        if (!res.ok) {
          const detail = (await res.json().catch(() => ({})))?.detail;
          throw new Error(
            detail?.message_key
              ? t(detail.message_key, { defaultValue: detail.message })
              : t('saml.errors.generic', { defaultValue: 'The identity provider sign-in could not be accepted.' }),
          );
        }
        return res.json();
      })
      .then((data: { access_token: string; refresh_token: string; redirect_to?: string | null }) => {
        setTokens(data.access_token, data.refresh_token, readRememberChoice());
        const next = data.redirect_to ? safeNextPath(`?next=${encodeURIComponent(data.redirect_to)}`) : '/';
        navigate(next, { replace: true });
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [searchParams, navigate, setTokens, t]);

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-surface-primary">
        <div className="max-w-md rounded-xl border border-semantic-error/30 bg-semantic-error/10 px-6 py-4 text-center text-sm text-semantic-error" role="alert">
          <p className="mb-1 font-semibold">{t('saml.failed', { defaultValue: 'Single sign-on failed' })}</p>
          <p data-testid="saml-callback-error">{error}</p>
          <a href="/login" className="mt-3 inline-block text-xs text-oe-blue hover:underline">
            {t('auth.oidc_back_to_login', { defaultValue: 'Back to login' })}
          </a>
        </div>
      </div>
    );
  }
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-primary">
      <div className="flex items-center gap-2 text-sm text-content-secondary">
        <Loader2 size={16} className="animate-spin" />
        {t('saml.completing', { defaultValue: 'Completing single sign-on...' })}
      </div>
    </div>
  );
}
