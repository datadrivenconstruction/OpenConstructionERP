import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { KeyRound } from 'lucide-react';
import { useAuthStore } from '@/stores/useAuthStore';

const MISSING_KEY_PATTERNS = [/no ai (api )?key configured/i, /no ai provider (is )?configured/i, /ai_not_configured/i];

/** True when a server error means "no AI provider/key is set up", whatever endpoint said it. */
export function isAiKeyMissingError(message: string | null | undefined): boolean {
  if (!message) return false;
  return MISSING_KEY_PATTERNS.some((re) => re.test(message));
}

export function isAdminRole(role: string | null | undefined): boolean {
  return role === 'admin' || role === 'superuser' || role === 'owner';
}

/** End-user notice for a missing AI key: admins get a link to AI settings, others are told whom to ask. */
export function AiKeyMissingNotice({ className = '' }: { className?: string }) {
  const { t } = useTranslation();
  const role = useAuthStore((s) => s.userRole);
  const admin = isAdminRole(role);
  return (
    <div role="alert" data-testid="ai-key-missing" className={`flex flex-col gap-1.5 text-content-primary ${className}`}>
      <p className="flex items-center gap-1.5 font-medium">
        <KeyRound size={14} aria-hidden className="text-amber-500" />
        {t('ai.key_missing.title', { defaultValue: 'AI is not set up yet' })}
      </p>
      <p className="text-xs text-content-secondary">
        {admin
          ? t('ai.key_missing.admin_body', { defaultValue: 'Add an AI provider key once and everyone in this workspace can use AI features.' })
          : t('ai.key_missing.user_body', { defaultValue: 'Ask your administrator to set up an AI provider for this workspace.' })}
      </p>
      {admin && (
        <Link
          to="/settings?tab=ai"
          className="self-start rounded-md bg-oe-blue px-2.5 py-1 text-xs font-medium text-content-inverse hover:opacity-90"
        >
          {t('ai.key_missing.open_settings', { defaultValue: 'Open AI settings' })}
        </Link>
      )}
    </div>
  );
}
