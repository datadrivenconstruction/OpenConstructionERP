// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Project Settings card: organisations working on the project (ISO 19650 parties).
 *
 * Invite an organisation with its originator code and party role, assign people to
 * its task team, and read the role matrix. Work in progress of one organisation is
 * hidden from the others on the server; this card only manages who belongs where.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Building2, Trash2, UserPlus } from 'lucide-react';

import { getErrorMessage } from '@/shared/lib/api';
import { Badge, Button, Card, CardHeader, EmptyState, Input, ProjectPeopleSelect, Skeleton } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';

import { cdeOrgApi, ORG_ROLES, type OrgRole, type ProjectOrganisation } from './organisationsApi';

const KEY = ['cde', 'organisations'];

function roleLabel(t: (k: string, o?: Record<string, unknown>) => string, role: string): string {
  const defaults: Record<string, string> = {
    appointing_party: 'Appointing party',
    lead_appointed_party: 'Lead appointed party',
    appointed_party: 'Appointed party (task team)',
  };
  return t(`cde.org_role_${role}`, { defaultValue: defaults[role] ?? role });
}

function OrgRow({ org, projectId, canManage }: { org: ProjectOrganisation; projectId: string; canManage: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [userId, setUserId] = useState('');
  const canMembers = org.can_manage_members ?? canManage;
  const refresh = () => qc.invalidateQueries({ queryKey: [...KEY, projectId] });
  const onError = (e: unknown) => addToast({ type: 'error', title: getErrorMessage(e) });
  const addMember = useMutation({
    mutationFn: () => cdeOrgApi.addMember(org.id, userId),
    onSuccess: () => {
      setUserId('');
      refresh();
    },
    onError,
  });
  const removeMember = useMutation({ mutationFn: (uid: string) => cdeOrgApi.removeMember(org.id, uid), onSuccess: refresh, onError });
  const accept = useMutation({ mutationFn: () => cdeOrgApi.accept(org.id), onSuccess: refresh, onError });
  const remove = useMutation({ mutationFn: () => cdeOrgApi.remove(org.id), onSuccess: refresh, onError });

  return (
    <div className="rounded-lg border border-border p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="blue" size="sm" className="font-mono">{org.code}</Badge>
        <span className="text-sm font-semibold text-content-primary">{org.name}</span>
        <Badge variant="neutral" size="sm">{roleLabel(t, org.role)}</Badge>
        <Badge variant={org.status === 'active' ? 'success' : 'warning'} size="sm">
          {t(`cde.org_status_${org.status}`, { defaultValue: org.status === 'active' ? 'Active' : 'Invited' })}
        </Badge>
        <span className="text-xs text-content-tertiary">
          {t('cde.org_container_count', { defaultValue: '{{count}} containers', count: org.container_count })}
        </span>
        <span className="ms-auto flex gap-2">
          {org.status === 'invited' && (
            <Button size="sm" variant="secondary" onClick={() => accept.mutate()} loading={accept.isPending}>
              {t('cde.org_accept', { defaultValue: 'Accept invitation' })}
            </Button>
          )}
          {canManage && (
            <Button
              size="sm"
              variant="ghost"
              icon={<Trash2 size={14} />}
              onClick={() => remove.mutate()}
              aria-label={t('cde.org_remove', { defaultValue: 'Remove organisation' })}
            />
          )}
        </span>
      </div>
      {org.warnings.includes('org_code_not_in_mask_list') && (
        <p className="text-xs text-semantic-warning">
          {t('cde.org_code_not_in_mask', { defaultValue: 'This code is not in the originator list of the naming mask.' })}
        </p>
      )}
      <ul className="text-xs text-content-secondary space-y-1">
        {org.members.map((m) => (
          <li key={m.user_id} className="flex items-center gap-2">
            <span>{m.full_name || m.email}</span>
            {m.role === 'lead' && (
              <Badge variant="neutral" size="sm">{t('cde.org_member_lead', { defaultValue: 'Lead' })}</Badge>
            )}
            {canMembers && (
            <button
              type="button"
              className="ms-auto text-content-tertiary hover:text-semantic-error"
              onClick={() => removeMember.mutate(m.user_id)}
              aria-label={t('cde.org_member_remove', { defaultValue: 'Remove from organisation' })}
            >
              <Trash2 size={12} />
            </button>
            )}
          </li>
        ))}
      </ul>
      {canMembers && (
      <div className="flex gap-2 items-center">
        <ProjectPeopleSelect
          value={userId}
          projectId={projectId}
          onChange={(id) => setUserId(id)}
          placeholder={t('cde.org_member_pick', { defaultValue: 'Assign a person...' })}
          className="flex-1"
        />
        <Button size="sm" icon={<UserPlus size={14} />} disabled={!userId} loading={addMember.isPending} onClick={() => addMember.mutate()}>
          {t('cde.org_member_add', { defaultValue: 'Assign' })}
        </Button>
      </div>
      )}
    </div>
  );
}

export function CDEOrganisationsCard({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [role, setRole] = useState<OrgRole>('appointed_party');
  const [lead, setLead] = useState('');
  const orgsQ = useQuery({ queryKey: [...KEY, projectId], queryFn: () => cdeOrgApi.list(projectId) });
  const mineQ = useQuery({ queryKey: [...KEY, projectId, 'mine'], queryFn: () => cdeOrgApi.mine(projectId) });
  const matrixQ = useQuery({ queryKey: [...KEY, 'roles'], queryFn: () => cdeOrgApi.roles(), staleTime: Infinity });
  const canManage = mineQ.data?.can_manage ?? false;

  const invite = useMutation({
    mutationFn: () =>
      cdeOrgApi.invite({ project_id: projectId, name, code, role, lead_user_id: lead || undefined }),
    onSuccess: () => {
      setName('');
      setCode('');
      setLead('');
      qc.invalidateQueries({ queryKey: [...KEY, projectId] });
      addToast({ type: 'success', title: t('cde.org_invited', { defaultValue: 'Organisation invited' }) });
    },
    onError: (e) => addToast({ type: 'error', title: getErrorMessage(e) }),
  });

  return (
    <Card padding="lg" id="organisations">
      <CardHeader
        title={t('cde.org_title', { defaultValue: 'Organisations' })}
        subtitle={t('cde.org_subtitle', {
          defaultValue:
            'Companies on this project and their ISO 19650 role. Work in progress stays inside each task team; shared and published information follows the project rules.',
        })}
      />
      <div className="space-y-3 mt-3">
        {orgsQ.isLoading ? (
          <Skeleton className="h-20" />
        ) : (orgsQ.data ?? []).length === 0 ? (
          <EmptyState
            icon={<Building2 size={40} />}
            title={t('cde.org_empty', { defaultValue: 'No organisations yet' })}
            description={t('cde.org_empty_hint', {
              defaultValue: 'Without organisations every project member sees all containers.',
            })}
          />
        ) : (
          (orgsQ.data ?? []).map((o) => <OrgRow key={o.id} org={o} projectId={projectId} canManage={canManage} />)
        )}

        {canManage && (
          <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_8rem_14rem_minmax(0,1fr)_auto] items-end">
            <Input
              label={t('cde.org_name', { defaultValue: 'Organisation' })}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <Input
              label={t('cde.org_code', { defaultValue: 'Originator code' })}
              value={code}
              maxLength={20}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
            />
            <label className="text-xs text-content-secondary flex flex-col gap-1">
              {t('cde.org_role', { defaultValue: 'Role' })}
              <select
                className="h-8 rounded-lg border border-border bg-surface-primary px-2 text-sm"
                value={role}
                onChange={(e) => setRole(e.target.value as OrgRole)}
              >
                {ORG_ROLES.map((r) => (
                  <option key={r} value={r}>{roleLabel(t, r)}</option>
                ))}
              </select>
            </label>
            <ProjectPeopleSelect
              value={lead}
              projectId={projectId}
              onChange={(id) => setLead(id)}
              placeholder={t('cde.org_lead_pick', { defaultValue: 'Lead (optional)' })}
            />
            <Button disabled={!name || !code} loading={invite.isPending} onClick={() => invite.mutate()}>
              {t('cde.org_invite', { defaultValue: 'Invite' })}
            </Button>
          </div>
        )}

        {matrixQ.data && (
          <table className="oe-table w-full text-xs">
            <thead>
              <tr>
                <th className="text-start">{t('cde.org_role', { defaultValue: 'Role' })}</th>
                {['wip', 'shared', 'published'].map((s) => (
                  <th key={s} className="text-start">{t(`cde.state_${s}`, { defaultValue: s.toUpperCase() })}</th>
                ))}
                <th className="text-start">{t('cde.org_gates', { defaultValue: 'Gate' })}</th>
              </tr>
            </thead>
            <tbody>
              {matrixQ.data.map((r) => (
                <tr key={r.key}>
                  <td>{roleLabel(t, r.key)}</td>
                  {['wip', 'shared', 'published'].map((s) => (
                    <td key={s}>
                      {r.states[s] === 'own'
                        ? t('cde.org_sees_own', { defaultValue: 'Own only' })
                        : t('cde.org_sees_all', { defaultValue: 'All' })}
                    </td>
                  ))}
                  <td>{fmtList(r.gates)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </Card>
  );
}
