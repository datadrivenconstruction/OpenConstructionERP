// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The project's location tree: create, edit and delete locations, import levels from model storeys
 * or zones from a takt plan (kept linked to it), and the project's coding preset and evidence rule.
 */

import { useEffect, useMemo, useState } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Pencil, Plus, Trash2 } from 'lucide-react';

import { Button, Card, ConfirmDialog, EmptyState, Input, WideModal } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { fetchBIMModels } from '@/features/bim/api';
import { listMasterSchedules, listTaktSchedules } from '@/features/schedule-advanced/api';
import {
  LOCATION_KINDS,
  createLocation,
  deleteLocation,
  getLocationSettings,
  importBimStoreys,
  importTakt,
  listPresets,
  updateLocation,
  updateLocationSettings,
  type LocationInput,
  type LocationKind,
  type ProjectLocation,
} from './api';
import { LocationPicker } from './LocationPicker';

export function kindLabel(t: TFunction, kind: LocationKind): string {
  const labels: Record<LocationKind, string> = {
    site: t('locations.kind_site', { defaultValue: 'Site' }),
    building: t('locations.kind_building', { defaultValue: 'Building' }),
    level: t('locations.kind_level', { defaultValue: 'Level' }),
    zone: t('locations.kind_zone', { defaultValue: 'Zone' }),
    room: t('locations.kind_room', { defaultValue: 'Room' }),
    grid_area: t('locations.kind_grid_area', { defaultValue: 'Grid area' }),
  };
  return labels[kind];
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : '';
}

function LocationForm({
  open,
  onClose,
  projectId,
  editing,
}: {
  open: boolean;
  onClose: () => void;
  projectId: string;
  editing: ProjectLocation | null;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [form, setForm] = useState<LocationInput>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(
      editing
        ? {
            parent_id: editing.parent_id,
            kind: editing.kind,
            code: editing.code,
            name: editing.name,
            bim_storey: editing.bim_storey,
            area_sqm: editing.area_sqm,
          }
        : { kind: 'zone', code: '', name: '' },
    );
  }, [open, editing]);

  const set = (patch: LocationInput) => setForm((f) => ({ ...f, ...patch }));
  const valid = !!form.code?.trim() && !!form.name?.trim();

  const save = async () => {
    setSaving(true);
    try {
      const data: LocationInput = {
        ...form,
        code: form.code?.trim(),
        name: form.name?.trim(),
        bim_storey: form.bim_storey?.trim() || null,
        area_sqm: form.area_sqm || null,
      };
      if (editing) await updateLocation(editing.id, data);
      else await createLocation(projectId, data);
      await queryClient.invalidateQueries({ queryKey: ['locations', projectId] });
      await queryClient.invalidateQueries({ queryKey: ['progress', 'zones', projectId] });
      onClose();
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.save_failed', { defaultValue: 'Could not save the location' }),
        message: errorText(err),
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <WideModal
      open={open}
      onClose={onClose}
      size="md"
      busy={saving}
      title={
        editing
          ? t('locations.edit_title', { defaultValue: 'Edit location' })
          : t('locations.add_title', { defaultValue: 'Add location' })
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <label htmlFor="loc-parent" className="oe-label">
            {t('locations.parent', { defaultValue: 'Inside' })}
          </label>
          <LocationPicker
            id="loc-parent"
            projectId={projectId}
            value={form.parent_id ?? null}
            onChange={(id) => set({ parent_id: id })}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="loc-kind" className="oe-label">
            {t('locations.kind', { defaultValue: 'Kind' })}
          </label>
          <select
            id="loc-kind"
            className="oe-select w-full"
            value={form.kind ?? 'zone'}
            onChange={(e) => set({ kind: e.target.value as LocationKind })}
          >
            {LOCATION_KINDS.map((k) => (
              <option key={k} value={k}>
                {kindLabel(t, k)}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="loc-code" className="oe-label">
            {t('locations.code', { defaultValue: 'Code' })}
          </label>
          <Input id="loc-code" maxLength={64} value={form.code ?? ''} onChange={(e) => set({ code: e.target.value })} />
        </div>
        <div className="flex flex-col gap-1.5 sm:col-span-2">
          <label htmlFor="loc-name" className="oe-label">
            {t('locations.name', { defaultValue: 'Name' })}
          </label>
          <Input id="loc-name" maxLength={255} value={form.name ?? ''} onChange={(e) => set({ name: e.target.value })} />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="loc-storey" className="oe-label">
            {t('locations.bim_storey', { defaultValue: 'Model storey' })}
          </label>
          <Input
            id="loc-storey"
            maxLength={255}
            value={form.bim_storey ?? ''}
            onChange={(e) => set({ bim_storey: e.target.value })}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="loc-area" className="oe-label">
            {t('locations.area', { defaultValue: 'Area, m²' })}
          </label>
          <Input
            id="loc-area"
            type="number"
            min={0}
            step="any"
            value={form.area_sqm ?? ''}
            onChange={(e) => set({ area_sqm: e.target.value })}
          />
        </div>
      </div>
      <div className="mt-4 flex justify-end gap-2 border-t border-border-light pt-3">
        <Button size="sm" variant="secondary" onClick={onClose} disabled={saving}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </Button>
        <Button size="sm" onClick={() => void save()} disabled={!valid || saving}>
          {t('common.save', { defaultValue: 'Save' })}
        </Button>
      </div>
    </WideModal>
  );
}

function Imports({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const models = useQuery({ queryKey: ['bim', 'models', projectId], queryFn: () => fetchBIMModels(projectId) });
  const takts = useQuery({
    queryKey: ['locations', projectId, 'takt-schedules'],
    queryFn: async () => {
      const masters = await listMasterSchedules({ project_id: projectId });
      return (await Promise.all(masters.map((m) => listTaktSchedules(m.id)))).flat();
    },
  });
  const [modelId, setModelId] = useState('');
  const [taktId, setTaktId] = useState('');
  const [parentId, setParentId] = useState<string | null>(null);

  const run = async (fn: () => Promise<{ created: unknown[]; existing: number }>) => {
    try {
      const res = await fn();
      await queryClient.invalidateQueries({ queryKey: ['locations', projectId] });
      addToast({
        type: 'success',
        title: t('locations.import_done', {
          defaultValue: '{{created}} created, {{existing}} already there',
          created: res.created.length,
          existing: res.existing,
        }),
      });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.import_failed', { defaultValue: 'Import failed' }),
        message: errorText(err),
      });
    }
  };

  return (
    <Card className="flex flex-col gap-3 p-4">
      <h3 className="text-sm font-semibold text-content-primary">
        {t('locations.import_title', { defaultValue: 'Import' })}
      </h3>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="imp-parent" className="oe-label">
          {t('locations.import_parent', { defaultValue: 'Place imported locations inside' })}
        </label>
        <LocationPicker id="imp-parent" projectId={projectId} value={parentId} onChange={(id) => setParentId(id)} />
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <select
          className="oe-select min-w-[200px] flex-1"
          aria-label={t('locations.model', { defaultValue: 'Model' })}
          value={modelId}
          onChange={(e) => setModelId(e.target.value)}
        >
          <option value="">{t('locations.pick_model', { defaultValue: 'Choose a model' })}</option>
          {(models.data?.items ?? []).map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
        <Button
          size="sm"
          variant="secondary"
          disabled={!modelId}
          onClick={() => void run(() => importBimStoreys(projectId, modelId, parentId))}
        >
          {t('locations.import_storeys', { defaultValue: 'Import levels from model storeys' })}
        </Button>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <select
          className="oe-select min-w-[200px] flex-1"
          aria-label={t('locations.takt', { defaultValue: 'Takt plan' })}
          value={taktId}
          onChange={(e) => setTaktId(e.target.value)}
        >
          <option value="">{t('locations.pick_takt', { defaultValue: 'Choose a takt plan' })}</option>
          {(takts.data ?? []).map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        <Button
          size="sm"
          variant="secondary"
          disabled={!taktId}
          onClick={() => void run(() => importTakt(projectId, taktId, parentId))}
        >
          {t('locations.import_takt', { defaultValue: 'Import zones from takt plan' })}
        </Button>
      </div>
    </Card>
  );
}

function Settings({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const settings = useQuery({
    queryKey: ['locations', projectId, 'settings'],
    queryFn: () => getLocationSettings(projectId),
  });
  const presets = useQuery({ queryKey: ['locations', 'presets'], queryFn: listPresets, staleTime: Infinity });

  const save = async (patch: Parameters<typeof updateLocationSettings>[1]) => {
    try {
      await updateLocationSettings(projectId, patch);
      await queryClient.invalidateQueries({ queryKey: ['locations', projectId, 'settings'] });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.settings_failed', { defaultValue: 'Could not save the settings' }),
        message: errorText(err),
      });
    }
  };
  const s = settings.data;
  return (
    <Card className="flex flex-col gap-3 p-4">
      <h3 className="text-sm font-semibold text-content-primary">
        {t('locations.settings_title', { defaultValue: 'Settings' })}
      </h3>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="loc-preset" className="oe-label">
          {t('locations.preset', { defaultValue: 'Level coding' })}
        </label>
        <select
          id="loc-preset"
          className="oe-select w-full"
          value={s?.preset ?? ''}
          disabled={!s}
          onChange={(e) => void save({ preset: e.target.value })}
        >
          {(presets.data ?? []).map((p) => (
            <option key={p.code} value={p.code} title={p.basis}>
              {p.label}
            </option>
          ))}
        </select>
      </div>
      <label className="flex items-center gap-2 text-xs text-content-secondary">
        <input
          type="checkbox"
          checked={!!s?.require_progress_evidence}
          disabled={!s}
          onChange={(e) => void save({ require_progress_evidence: e.target.checked })}
        />
        {t('locations.require_evidence', { defaultValue: 'Every zone reading needs a photo or a note' })}
      </label>
      <label className="flex items-center gap-2 text-xs text-content-secondary">
        <input
          type="checkbox"
          checked={!!s?.auto_writeback}
          disabled={!s}
          onChange={(e) => void save({ auto_writeback: e.target.checked })}
        />
        {t('locations.auto_writeback', { defaultValue: 'Write the status to model elements after each reading' })}
      </label>
    </Card>
  );
}

export function LocationSetup({ projectId, locations }: { projectId: string; locations: ProjectLocation[] }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<ProjectLocation | null>(null);
  const [deleting, setDeleting] = useState<ProjectLocation | null>(null);
  const sorted = useMemo(() => [...locations].sort((a, b) => a.path.localeCompare(b.path)), [locations]);

  const remove = async () => {
    if (!deleting) return;
    try {
      await deleteLocation(deleting.id);
      await queryClient.invalidateQueries({ queryKey: ['locations', projectId] });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.delete_failed', { defaultValue: 'Could not delete the location' }),
        message: errorText(err),
      });
    } finally {
      setDeleting(null);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
      <Card className="p-4 lg:col-span-2">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-content-primary">
            {t('locations.tree_title', { defaultValue: 'Location tree' })}
          </h3>
          <Button
            size="sm"
            onClick={() => {
              setEditing(null);
              setFormOpen(true);
            }}
          >
            <Plus className="mr-1.5 h-3.5 w-3.5" />
            {t('locations.add', { defaultValue: 'Add location' })}
          </Button>
        </div>
        {sorted.length === 0 ? (
          <EmptyState
            title={t('locations.empty', { defaultValue: 'No locations yet' })}
            description={t('locations.empty_hint', {
              defaultValue: 'Add the site, buildings, levels and zones, or import them from the model or a takt plan.',
            })}
          />
        ) : (
          <ul className="divide-y divide-border-light">
            {sorted.map((l) => (
              <li
                key={l.id}
                id={`location-${l.id}`}
                className="flex items-center gap-2 py-1.5 text-xs"
                style={{ paddingInlineStart: `${(l.path.split(' / ').length - 1) * 16}px` }}
              >
                <span className="font-mono text-content-secondary">{l.code}</span>
                <span className="truncate text-content-primary">{l.name}</span>
                <span className="text-2xs text-content-tertiary">{kindLabel(t, l.kind)}</span>
                {l.takt_location_id && (
                  <span className="text-2xs text-content-tertiary">
                    {t('locations.linked_takt', { defaultValue: 'takt' })}
                  </span>
                )}
                <span className="ml-auto flex gap-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t('common.edit', { defaultValue: 'Edit' })}
                    onClick={() => {
                      setEditing(l);
                      setFormOpen(true);
                    }}
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t('common.delete', { defaultValue: 'Delete' })}
                    onClick={() => setDeleting(l)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <div className="flex flex-col gap-4">
        <Imports projectId={projectId} />
        <Settings projectId={projectId} />
      </div>
      <LocationForm open={formOpen} onClose={() => setFormOpen(false)} projectId={projectId} editing={editing} />
      <ConfirmDialog
        open={!!deleting}
        variant="danger"
        title={t('locations.delete_title', { defaultValue: 'Delete location' })}
        message={t('locations.delete_msg', {
          defaultValue: 'Delete {{code}} and everything inside it? Locations used by records cannot be deleted.',
          code: deleting?.code ?? '',
        })}
        onCancel={() => setDeleting(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
