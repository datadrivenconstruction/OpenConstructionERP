import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { fetchDrawings } from '@/features/dwg-takeoff/api';
import { fetchBIMModels } from '@/features/bim/api';
import { isModuleLoaded } from '@/shared/lib/moduleProbe';
import { formatFileSize } from '@/shared/lib/formatters';
import { projectFileFormat, type ProjectFileItem, type ProjectFileStatus } from '@/shared/ui/ProjectFilesRail';

export interface OtherProjectDrawing extends ProjectFileItem {
  href: string;
}

function drawingStatus(status: string | undefined): ProjectFileStatus {
  if (status === 'processing' || status === 'uploaded' || status === 'converting') return 'processing';
  if (status === 'error' || status === 'failed') return 'failed';
  if (status === 'empty' || status === 'needs_converter') return 'attention';
  return 'ready';
}

/** The project's DWG drawings and 3D models, as rows the PDF takeoff rail lists
 *  next to its own sheets. A module that is switched off contributes nothing. */
export function useOtherProjectDrawings(projectId: string | null | undefined) {
  const { t } = useTranslation();
  const dwg = useQuery({
    queryKey: ['dwg-drawings', projectId],
    queryFn: () => fetchDrawings(projectId ?? ''),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  const models = useQuery({
    queryKey: ['takeoff-rail-models', projectId],
    queryFn: async () => ((await isModuleLoaded('oe_bim_hub')) ? fetchBIMModels(projectId ?? '') : null),
    enabled: !!projectId,
    staleTime: 5 * 60_000,
  });

  const items = useMemo<OtherProjectDrawing[]>(() => {
    const out: OtherProjectDrawing[] = [];
    const statusText = (s: ProjectFileStatus) =>
      s === 'processing'
        ? t('project_files.status_processing', { defaultValue: 'Processing' })
        : s === 'failed'
          ? t('project_files.status_failed', { defaultValue: 'Conversion failed' })
          : s === 'attention'
            ? t('project_files.status_attention', { defaultValue: 'Needs attention' })
            : undefined;
    for (const d of dwg.data ?? []) {
      const status = drawingStatus(d.status);
      out.push({
        id: `dwg:${d.id}`,
        name: d.name || d.filename,
        format: projectFileFormat(d.filename) === 'dxf' ? 'dxf' : 'dwg',
        facts: [
          d.entity_count > 0
            ? t('project_files.objects', { defaultValue: 'Objects: {{n}}', n: d.entity_count })
            : null,
          d.layer_count > 0
            ? t('project_files.layers', { defaultValue: 'Layers: {{n}}', n: d.layer_count })
            : null,
        ].filter((x): x is string => !!x),
        status,
        statusLabel: statusText(status),
        opensIn: t('project_files.opens_in_dwg', { defaultValue: 'Opens in DWG takeoff' }),
        href: `/dwg-takeoff?drawingId=${encodeURIComponent(d.id)}`,
      });
    }
    for (const m of models.data?.items ?? []) {
      const status = drawingStatus(m.status);
      out.push({
        id: `bim:${m.id}`,
        name: m.name || m.filename,
        format: projectFileFormat(m.model_format || m.format || m.filename),
        facts: [
          m.element_count
            ? t('project_files.elements', { defaultValue: 'Elements: {{n}}', n: m.element_count })
            : null,
          m.file_size ? formatFileSize(m.file_size) : null,
        ].filter((x): x is string => !!x),
        status,
        statusLabel: statusText(status),
        opensIn: t('project_files.opens_in_bim', { defaultValue: 'Opens in the BIM viewer' }),
        href: `/bim/${encodeURIComponent(m.id)}`,
      });
    }
    return out;
  }, [dwg.data, models.data, t]);

  return { items, isLoading: dwg.isLoading || models.isLoading };
}
