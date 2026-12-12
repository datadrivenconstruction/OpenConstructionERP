// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Mail preflight on the wizard's last step.
 *
 * Without an SMTP server the app only logs account e-mails, so sign-up
 * confirmations and password resets never arrive and nothing on screen says
 * why. One button sends a real test message to the signed-in user through the
 * server's mail settings and shows the transport's own answer. It never blocks
 * the wizard: mail can be set up later (Settings > Integrations).
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Mail } from 'lucide-react';
import { Button } from '@/shared/ui';
import { apiPost } from '@/shared/lib/api';

type Outcome = { ok: boolean; message: string };

export function MailCheckCard() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const run = async () => {
    setBusy(true);
    try {
      const res = await apiPost<{ success: boolean; message: string }>(
        '/v1/integrations/email/send-test/',
        {},
      );
      setOutcome({ ok: res.success, message: res.message });
    } catch {
      setOutcome({
        ok: false,
        message: t('onboarding.mail_check_denied', {
          defaultValue:
            'The test could not run. Only an administrator can test the mail server: ask one to open Settings > Integrations.',
        }),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      data-testid="mail-check"
      className="mt-5 w-full max-w-md rounded-xl border border-border-light bg-surface-secondary p-4 text-start"
    >
      <h3 className="flex items-center gap-2 text-sm font-semibold text-content-primary">
        <Mail size={15} aria-hidden="true" />
        {t('onboarding.mail_check_title', { defaultValue: 'E-mail delivery' })}
      </h3>
      <p className="mt-1 text-xs text-content-secondary">
        {t('onboarding.mail_check_hint', {
          defaultValue:
            'Sign-up confirmations and password resets are only sent when a mail server is configured. Send a test message to your own address to check. You can also do this later in Settings > Integrations.',
        })}
      </p>
      <Button variant="secondary" size="sm" className="mt-3" onClick={run} loading={busy}>
        {t('onboarding.mail_check_button', { defaultValue: 'Send test e-mail' })}
      </Button>
      {outcome && (
        <p
          role="status"
          data-testid="mail-check-result"
          className={outcome.ok ? 'mt-3 text-xs text-semantic-success' : 'mt-3 text-xs text-semantic-error'}
        >
          {outcome.message}
        </p>
      )}
    </section>
  );
}
