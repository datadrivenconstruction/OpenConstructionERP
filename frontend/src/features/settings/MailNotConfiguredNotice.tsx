// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Admin-only warning shown when the server cannot deliver e-mail. */
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle } from 'lucide-react';

import { apiGet } from '@/shared/lib/api';

export interface EmailStatus {
  configured: boolean;
  backend: string;
  problem: string | null;
  setup_doc: string;
}

export const EMAIL_STATUS_URL = '/v1/users/auth/email-status/';

export function MailNotConfiguredNotice() {
  const { t } = useTranslation();
  const { data } = useQuery({
    queryKey: ['email-status'],
    queryFn: () => apiGet<EmailStatus>(EMAIL_STATUS_URL),
    staleTime: 60_000,
    retry: false,
  });
  if (!data || data.configured) return null;
  return (
    <div
      role="alert"
      data-testid="mail-not-configured-notice"
      className="mt-3 flex gap-3 rounded-lg border border-semantic-warning/40 bg-semantic-warning-bg px-4 py-3"
    >
      <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-warning" />
      <div className="min-w-0">
        <p className="text-sm font-medium text-content-primary">
          {t('settings.mail_not_configured_title', { defaultValue: 'E-mail is not configured' })}
        </p>
        <p className="mt-0.5 text-xs text-content-secondary">
          {t('settings.mail_not_configured_body', {
            defaultValue:
              'This server cannot send e-mail: password resets, invitations and notifications will not be delivered. Set EMAIL_BACKEND=smtp, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM (docs/email-setup.md)',
          })}
        </p>
      </div>
    </div>
  );
}
