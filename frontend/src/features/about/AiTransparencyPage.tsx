// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "AI in this product" - which features use AI, which provider this account
 * sends AI requests to, that every output is a suggestion a person confirms,
 * and how an administrator switches AI off (EU AI Act Art. 50).
 */
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Card, Badge, Breadcrumb } from '@/shared/ui';
import { PageHeader } from '@/shared/ui/PageHeader';
import { AiBadge } from '@/shared/ui/AiBadge';
import { apiGet } from '@/shared/lib/api';

export interface AiTransparencyStatus {
  enabled: boolean;
  provider: string | null;
  self_hosted: boolean;
}

/** One row per feature that can call an AI model. `path` is where the user meets it. */
export const AI_FEATURES: { key: string; label: string; path: string }[] = [
  { key: 'chat', label: 'AI assistant (chat and proposed actions)', path: '/chat' },
  { key: 'estimator', label: 'AI estimator and quick estimate', path: '/ai-estimator' },
  { key: 'boq', label: 'BOQ suggestions and position copilot', path: '/boq' },
  { key: 'match', label: 'Element to cost item matching', path: '/match-elements' },
  { key: 'advisor', label: 'Cost advisor and project intelligence', path: '/advisor' },
  { key: 'invoices', label: 'Invoice field extraction', path: '/finance' },
  { key: 'meetings', label: 'Meeting and phone call protocols (transcripts, proposed actions)', path: '/meetings' },
  { key: 'changeorders', label: 'Change order drafts', path: '/changeorders' },
  { key: 'clash', label: 'Clash grouping and triage', path: '/clash' },
  { key: 'compliance', label: 'Natural language compliance rules', path: '/compliance/builder' },
  { key: 'translation', label: 'Machine translation fallback', path: '/settings' },
  { key: 'voice', label: 'Voice entry', path: '/field-time' },
];

export function AiTransparencyPage() {
  const { t } = useTranslation();
  const { data, isLoading } = useQuery({
    queryKey: ['ai', 'transparency'],
    queryFn: () => apiGet<AiTransparencyStatus>('/v1/ai/transparency/'),
  });

  return (
    <div className="mx-auto max-w-3xl space-y-6" data-testid="ai-transparency-page">
      <Breadcrumb
        items={[
          { label: t('nav.about', { defaultValue: 'About' }), to: '/about' },
          { label: t('ai_transparency.title', { defaultValue: 'AI in this product' }) },
        ]}
      />
      <PageHeader title={t('ai_transparency.title', { defaultValue: 'AI in this product' })} />

      <Card padding="md" className="space-y-2">
        <h2 className="oe-section-title">{t('ai_transparency.status_title', { defaultValue: 'Status' })}</h2>
        {isLoading || !data ? null : data.enabled ? (
          <p className="text-sm text-content-secondary" data-testid="ai-status">
            <Badge variant="success" size="sm">
              {t('ai_transparency.on', { defaultValue: 'AI features are on' })}
            </Badge>{' '}
            {data.provider
              ? t('ai_transparency.provider', {
                  defaultValue: 'Your AI requests go to: {{provider}}.',
                  provider: data.provider,
                })
              : t('ai_transparency.no_provider', {
                  defaultValue: 'No AI provider is configured for your account, so AI features do not run.',
                })}{' '}
            {data.self_hosted &&
              t('ai_transparency.self_hosted', {
                defaultValue: 'It is a self-hosted endpoint, so your data stays on your own network.',
              })}
          </p>
        ) : (
          <p className="text-sm text-content-secondary" data-testid="ai-status">
            <Badge variant="neutral" size="sm">
              {t('ai_transparency.off', { defaultValue: 'AI features are off' })}
            </Badge>{' '}
            {t('ai_transparency.off_detail', {
              defaultValue: 'An administrator switched AI off. No data is sent to an AI provider.',
            })}
          </p>
        )}
      </Card>

      <Card padding="md" className="space-y-2">
        <h2 className="oe-section-title">{t('ai_transparency.rules_title', { defaultValue: 'How AI output is handled' })}</h2>
        <ul className="list-disc space-y-1 ps-5 text-sm text-content-secondary">
          <li>
            {t('ai_transparency.rule_suggest', {
              defaultValue: 'AI output is a suggestion. Nothing is applied to your project until a person confirms it.',
            })}
          </li>
          <li className="flex flex-wrap items-center gap-2">
            <AiBadge kind="generated" />
            {t('ai_transparency.rule_mark', {
              defaultValue: 'Content made by AI carries this mark, with a confidence where the feature has one.',
            })}
          </li>
          <li>
            {t('ai_transparency.rule_verify', {
              defaultValue: 'A qualified person must check quantities, prices and classifications before contractual use.',
            })}
          </li>
        </ul>
      </Card>

      <Card padding="md" className="space-y-2">
        <h2 className="oe-section-title">{t('ai_transparency.features_title', { defaultValue: 'Features that use AI' })}</h2>
        <ul className="space-y-1 text-sm" data-testid="ai-feature-list">
          {AI_FEATURES.map((f) => (
            <li key={f.key}>
              <Link to={f.path} className="text-oe-blue hover:underline">
                {t(`ai_transparency.feature_${f.key}`, { defaultValue: f.label })}
              </Link>
            </li>
          ))}
        </ul>
      </Card>

      <Card padding="md" className="space-y-2">
        <h2 className="oe-section-title">{t('ai_transparency.off_title', { defaultValue: 'Switching AI off' })}</h2>
        <p className="text-sm text-content-secondary">
          {t('ai_transparency.off_how', {
            defaultValue:
              'An administrator sets OE_AI_ENABLED=false on the server and restarts it. Every AI call is then refused, for all users. A single user can also leave Settings > AI empty, and no AI feature runs for that account.',
          })}
        </p>
      </Card>
    </div>
  );
}
