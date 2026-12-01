// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Settings > Identity: connect SAML 2.0 identity providers.
 *
 * The admin pastes a metadata URL or the metadata XML, copies the SP values into the IdP,
 * maps groups to roles and switches the IdP on. When the server lacks the optional
 * `saml` extra the panel says so and stays read-only.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Copy, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { Badge, Button, Card, CardContent, CardHeader, Skeleton } from '@/shared/ui';
import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';

const ROLES = ['viewer', 'editor', 'manager', 'admin'] as const;

export interface SamlCertificate {
  subject: string;
  not_after: string;
  fingerprint_sha256: string;
}

export interface SamlIdp {
  id: string;
  slug: string;
  display_name: string;
  enabled: boolean;
  entity_id: string;
  sso_url: string;
  slo_url: string | null;
  metadata_url: string | null;
  metadata_refreshed_at: string | null;
  group_role_map: Record<string, string>;
  attribute_map: Record<string, string>;
  default_role: string;
  allow_admin_role: boolean;
  auto_create_users: boolean;
  link_by_email: boolean;
  allow_idp_initiated: boolean;
  require_signed_assertion: boolean;
  email_domains: string[];
  certificates: SamlCertificate[];
  sp_metadata_url: string;
  acs_url: string;
  sp_entity: string;
  warnings: string[];
}

interface AdminStatus {
  available: boolean;
  reason: string | null;
  clock_skew_seconds: number;
  idps: SamlIdp[];
}

const STATUS_KEY = ['saml', 'admin-status'];

/** "Group=role" lines <-> mapping object; unknown roles are dropped. */
export function parseGroupMap(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of text.split('\n')) {
    const idx = line.lastIndexOf('=');
    if (idx <= 0) continue;
    const group = line.slice(0, idx).trim();
    const role = line.slice(idx + 1).trim().toLowerCase();
    if (group && (ROLES as readonly string[]).includes(role)) out[group] = role;
  }
  return out;
}

export function formatGroupMap(map: Record<string, string>): string {
  return Object.entries(map)
    .map(([g, r]) => `${g}=${r}`)
    .join('\n');
}

function errorText(e: unknown, t: (k: string, o?: Record<string, unknown>) => string): string {
  const detail = (e as { detail?: { message_key?: string; message?: string } })?.detail;
  if (detail?.message_key) return t(detail.message_key, { defaultValue: detail.message ?? '' });
  return e instanceof Error ? e.message : String(e);
}

function CopyRow({ label, value, testId }: { label: string; value: string; testId: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <div>
      <div className="text-xs font-medium text-content-secondary">{label}</div>
      <div className="mt-1 flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded-lg bg-surface-secondary px-3 py-1.5 text-xs" data-testid={testId}>
          {value}
        </code>
        <Button
          variant="secondary"
          size="sm"
          icon={copied ? <Check size={14} /> : <Copy size={14} />}
          onClick={() => {
            void navigator.clipboard
              ?.writeText(value)
              .then(() => {
                setCopied(true);
                window.setTimeout(() => setCopied(false), 2000);
              })
              .catch(() => undefined);
          }}
        >
          {copied ? t('saml.copied', { defaultValue: 'Copied' }) : t('saml.copy', { defaultValue: 'Copy' })}
        </Button>
      </div>
    </div>
  );
}

function IdpCard({ idp, disabled }: { idp: SamlIdp; disabled: boolean }) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [groups, setGroups] = useState(formatGroupMap(idp.group_role_map));
  const [domains, setDomains] = useState(idp.email_domains.join(', '));
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: STATUS_KEY });
  const onError = (e: unknown) => addToast({ type: 'error', title: errorText(e, t) });

  const patch = useMutation({
    mutationFn: (body: Partial<SamlIdp>) => apiPatch<SamlIdp>(`/v1/saml/admin/idps/${idp.id}/`, body),
    onSuccess: () => {
      invalidate();
      addToast({ type: 'success', title: t('saml.saved', { defaultValue: 'Identity provider saved' }) });
    },
    onError,
  });
  const refresh = useMutation({
    mutationFn: () => apiPost<SamlIdp>(`/v1/saml/admin/idps/${idp.id}/refresh/`, {}),
    onSuccess: invalidate,
    onError,
  });
  const remove = useMutation({
    mutationFn: () => apiDelete(`/v1/saml/admin/idps/${idp.id}/`),
    onSuccess: invalidate,
    onError,
  });

  const toggle = (field: keyof SamlIdp, label: string) => (
    <label className="flex items-center gap-2 text-sm text-content-primary">
      <input
        type="checkbox"
        checked={Boolean(idp[field])}
        disabled={disabled || patch.isPending}
        onChange={(e) => patch.mutate({ [field]: e.target.checked } as Partial<SamlIdp>)}
      />
      {label}
    </label>
  );

  return (
    <Card data-testid={`saml-idp-${idp.slug}`}>
      <CardHeader
        title={idp.display_name}
        subtitle={idp.entity_id}
        action={
          <Badge variant={idp.enabled ? 'success' : 'neutral'}>
            {idp.enabled ? t('saml.enabled', { defaultValue: 'Enabled' }) : t('saml.disabled', { defaultValue: 'Disabled' })}
          </Badge>
        }
      />
      <CardContent className="space-y-4">
        <div className="grid gap-3 md:grid-cols-2">
          <CopyRow label={t('saml.sp_entity_id', { defaultValue: 'SP entity ID (audience)' })} value={idp.sp_entity} testId="saml-sp-entity" />
          <CopyRow label={t('saml.acs_url', { defaultValue: 'Assertion consumer URL (reply URL)' })} value={idp.acs_url} testId="saml-acs" />
          <CopyRow label={t('saml.sp_metadata_url', { defaultValue: 'SP metadata URL' })} value={idp.sp_metadata_url} testId="saml-sp-metadata" />
        </div>

        <div className="text-xs text-content-secondary">
          {idp.certificates.map((c) => (
            <div key={c.fingerprint_sha256}>
              {t('saml.certificate_line', {
                defaultValue: 'Signing certificate {{subject}}, valid until {{date}}',
                subject: c.subject,
                date: new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(new Date(c.not_after)),
              })}
            </div>
          ))}
          {idp.warnings.includes('certificate_expiring') && (
            <div className="text-semantic-warning">
              {t('saml.certificate_expiring', { defaultValue: 'A signing certificate expires within 30 days. Refresh the metadata after the IdP rolls it over.' })}
            </div>
          )}
        </div>

        <div className="grid gap-2 md:grid-cols-2">
          {toggle('enabled', t('saml.toggle_enabled', { defaultValue: 'Offer this IdP on the sign-in page' }))}
          {toggle('auto_create_users', t('saml.toggle_auto_create', { defaultValue: 'Create accounts on first sign-in' }))}
          {toggle('link_by_email', t('saml.toggle_link_email', { defaultValue: 'Link existing accounts by email' }))}
          {toggle('allow_idp_initiated', t('saml.toggle_idp_initiated', { defaultValue: 'Allow sign-in started at the IdP' }))}
          {toggle('require_signed_assertion', t('saml.toggle_signed_assertion', { defaultValue: 'Require the assertion itself to be signed' }))}
          {toggle('allow_admin_role', t('saml.toggle_admin_role', { defaultValue: 'Allow a group to grant the admin role' }))}
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <label className="block text-sm">
            <span className="text-xs font-medium text-content-secondary">
              {t('saml.group_map', { defaultValue: 'Group to role (one per line: Group=role)' })}
            </span>
            <textarea
              className="mt-1 w-full rounded-lg border border-border-light bg-surface-primary px-3 py-2 text-sm"
              rows={4}
              value={groups}
              disabled={disabled}
              onChange={(e) => setGroups(e.target.value)}
              data-testid="saml-group-map"
            />
          </label>
          <div className="space-y-3">
            <label className="block text-sm">
              <span className="text-xs font-medium text-content-secondary">
                {t('saml.default_role', { defaultValue: 'Role when no group matches' })}
              </span>
              <select
                className="mt-1 w-full rounded-lg border border-border-light bg-surface-primary px-3 py-1.5 text-sm"
                value={idp.default_role}
                disabled={disabled}
                onChange={(e) => patch.mutate({ default_role: e.target.value })}
              >
                {ROLES.filter((r) => r !== 'admin').map((r) => (
                  <option key={r} value={r}>
                    {t(`scim.role_${r}`, { defaultValue: r })}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-sm">
              <span className="text-xs font-medium text-content-secondary">
                {t('saml.email_domains', { defaultValue: 'Allowed email domains (comma separated, empty = any)' })}
              </span>
              <input
                className="mt-1 w-full rounded-lg border border-border-light bg-surface-primary px-3 py-1.5 text-sm"
                value={domains}
                disabled={disabled}
                onChange={(e) => setDomains(e.target.value)}
              />
            </label>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            size="sm"
            disabled={disabled}
            loading={patch.isPending}
            onClick={() =>
              patch.mutate({
                group_role_map: parseGroupMap(groups),
                email_domains: domains.split(',').map((d) => d.trim()).filter(Boolean),
              })
            }
          >
            {t('saml.save_mapping', { defaultValue: 'Save mapping' })}
          </Button>
          {idp.metadata_url && (
            <Button variant="secondary" size="sm" icon={<RefreshCw size={14} />} disabled={disabled} loading={refresh.isPending} onClick={() => refresh.mutate()}>
              {t('saml.refresh_metadata', { defaultValue: 'Refresh metadata' })}
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            icon={<Trash2 size={14} />}
            loading={remove.isPending}
            onClick={() => {
              if (window.confirm(t('saml.delete_confirm', { defaultValue: 'Remove this identity provider? Accounts stay.' }))) remove.mutate();
            }}
          >
            {t('saml.delete', { defaultValue: 'Remove' })}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export function SamlPanel() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [slug, setSlug] = useState('');
  const [name, setName] = useState('');
  const [metadataUrl, setMetadataUrl] = useState('');
  const [metadataXml, setMetadataXml] = useState('');

  const { data, isLoading, isError } = useQuery({
    queryKey: STATUS_KEY,
    queryFn: () => apiGet<AdminStatus>('/v1/saml/admin/status/'),
  });

  const create = useMutation({
    mutationFn: () =>
      apiPost<SamlIdp>('/v1/saml/admin/idps/', {
        slug: slug.trim().toLowerCase(),
        display_name: name.trim(),
        ...(metadataUrl.trim() ? { metadata_url: metadataUrl.trim() } : {}),
        ...(metadataXml.trim() ? { metadata_xml: metadataXml.trim() } : {}),
      }),
    onSuccess: () => {
      setSlug('');
      setName('');
      setMetadataUrl('');
      setMetadataXml('');
      void queryClient.invalidateQueries({ queryKey: STATUS_KEY });
      addToast({ type: 'success', title: t('saml.created', { defaultValue: 'Identity provider added. Copy the SP values into it, then enable it.' }) });
    },
    onError: (e: unknown) => addToast({ type: 'error', title: errorText(e, t) }),
  });

  const unavailable = data !== undefined && !data.available;

  return (
    <div className="space-y-4" data-testid="saml-panel">
      <Card>
        <CardHeader
          title={t('saml.title', { defaultValue: 'Single sign-on (SAML 2.0)' })}
          subtitle={t('saml.subtitle', {
            defaultValue: 'People sign in with their company account. Works next to OpenID Connect and enforced SSO domains.',
          })}
        />
        <CardContent className="space-y-3">
          {unavailable && (
            <p className="rounded-lg border border-semantic-warning/40 bg-semantic-warning-bg p-3 text-sm" role="status" data-testid="saml-unavailable">
              {t('saml.extra_missing', {
                defaultValue: 'SAML is off on this server: install the optional extra with pip install "openconstructionerp[saml]" and restart.',
              })}
            </p>
          )}
          <div className="grid gap-3 md:grid-cols-2">
            <input
              className="rounded-lg border border-border-light bg-surface-primary px-3 py-1.5 text-sm"
              placeholder={t('saml.slug_placeholder', { defaultValue: 'Short id, e.g. corp' })}
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              data-testid="saml-new-slug"
            />
            <input
              className="rounded-lg border border-border-light bg-surface-primary px-3 py-1.5 text-sm"
              placeholder={t('saml.name_placeholder', { defaultValue: 'Button label, e.g. Company account' })}
              value={name}
              onChange={(e) => setName(e.target.value)}
              data-testid="saml-new-name"
            />
            <input
              className="rounded-lg border border-border-light bg-surface-primary px-3 py-1.5 text-sm md:col-span-2"
              placeholder={t('saml.metadata_url_placeholder', { defaultValue: 'IdP metadata URL' })}
              value={metadataUrl}
              onChange={(e) => setMetadataUrl(e.target.value)}
            />
            <textarea
              className="rounded-lg border border-border-light bg-surface-primary px-3 py-2 text-xs md:col-span-2"
              rows={3}
              placeholder={t('saml.metadata_xml_placeholder', { defaultValue: '...or paste the IdP metadata XML' })}
              value={metadataXml}
              onChange={(e) => setMetadataXml(e.target.value)}
            />
          </div>
          <Button
            variant="primary"
            size="sm"
            icon={<Plus size={14} />}
            disabled={unavailable || !slug.trim() || !name.trim() || (!metadataUrl.trim() && !metadataXml.trim())}
            loading={create.isPending}
            onClick={() => create.mutate()}
            data-testid="saml-add"
          >
            {t('saml.add', { defaultValue: 'Add identity provider' })}
          </Button>
        </CardContent>
      </Card>

      {isLoading && <Skeleton className="h-40 w-full rounded-2xl" />}
      {isError && (
        <p className="text-sm text-semantic-error" role="alert">
          {t('saml.load_failed', { defaultValue: 'Could not load the SAML configuration.' })}
        </p>
      )}
      {data?.idps.map((idp) => <IdpCard key={idp.id} idp={idp} disabled={unavailable} />)}
    </div>
  );
}
