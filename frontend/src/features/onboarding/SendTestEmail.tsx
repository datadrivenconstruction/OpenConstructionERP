import { useMutation } from '@tanstack/react-query';
import { Loader2, Mail } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/shared/ui';
import { apiPost } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';

/**
 * First-run check that outbound mail works: sends one message to the signed-in
 * user through the server's mail settings and shows the transport's own reason
 * when it fails, so a missing e-mail is found during setup, not weeks later.
 */
export function SendTestEmail() {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const send = useMutation({
    mutationFn: () =>
      apiPost<{ success: boolean; message: string }>('/v1/integrations/email/send-test/', {}),
    onSuccess: (data) => {
      addToast({
        type: data.success ? 'success' : 'error',
        title: data.success
          ? t('integrations.test_email_sent', 'Test email sent')
          : t('integrations.test_email_failed', 'Test email not sent'),
        message: data.message,
      });
    },
    onError: () => {
      addToast({
        type: 'error',
        title: t('integrations.test_email_failed', 'Test email not sent'),
      });
    },
  });

  return (
    <div className="flex flex-wrap items-center gap-3" data-testid="onboarding-send-test-email">
      <Button
        variant="secondary"
        size="sm"
        onClick={() => send.mutate()}
        disabled={send.isPending}
        icon={send.isPending ? <Loader2 size={14} className="animate-spin" /> : <Mail size={14} />}
      >
        {t('integrations.send_test_email', 'Send test email')}
      </Button>
      <span className="text-xs text-content-tertiary">
        {t(
          'integrations.send_test_email_hint',
          'Sends a message to your own address through the server mail settings',
        )}
      </span>
    </div>
  );
}
