// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The takeoff viewer's single entry point to this feature: an "Order
 * quantities" action for the selected measurement and a "Join sheets" action
 * for the open document. Everything else lives in this folder.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Layers, PackageCheck } from 'lucide-react';
import { WideModal } from '@/shared/ui/WideModal';
import { MaterialsPanel } from './MaterialsPanel';
import { StitchPanel, type StitchSheetSource } from './StitchPanel';
import { baseFromMeasurement, regionFromPoints, type ScaleLike } from './region';
import { pageSegments, vectorLayerAvailable } from './vectorSource';

interface PageLike {
  getViewport: (p: { scale: number }) => { width: number; height: number };
}
interface DocLike {
  numPages: number;
  getPage: (n: number) => Promise<PageLike>;
}
interface MeasurementLike {
  type: string;
  value: number;
  unit: string;
  points: { x: number; y: number }[];
}

const METRES: Record<string, number> = { m: 1, mm: 0.001, cm: 0.01, ft: 0.3048, in: 0.0254 };

export function TakeoffMaterialsMount({
  measurement,
  scale,
  scaleForPageNo,
  pdfDoc,
  projectId,
  docLabel,
}: {
  measurement: MeasurementLike | null;
  scale: ScaleLike;
  scaleForPageNo: (page: number) => ScaleLike;
  pdfDoc: DocLike | null;
  projectId?: string;
  docLabel?: string;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<'order' | 'stitch' | null>(null);
  const base = measurement ? baseFromMeasurement(measurement) : null;
  const region = measurement?.type === 'area' ? regionFromPoints(measurement.points, scale) : null;
  const canStitch = !!pdfDoc && pdfDoc.numPages > 1;

  return (
    <div className="space-y-1.5 rounded border border-border/60 bg-surface-secondary/30 p-2" data-testid="prop-materials">
      <p className="oe-overline">{t('takeoff_materials.section', { defaultValue: 'Materials and sheets' })}</p>
      <div className="flex flex-wrap gap-1.5">
        {base && (
          <button type="button" onClick={() => setOpen('order')} className="oe-btn oe-btn-secondary oe-btn-sm inline-flex items-center gap-1.5" data-testid="open-materials">
            <PackageCheck size={14} aria-hidden /> {t('takeoff_materials.open', { defaultValue: 'Order quantities' })}
          </button>
        )}
        {canStitch && (
          <button type="button" onClick={() => setOpen('stitch')} className="oe-btn oe-btn-secondary oe-btn-sm inline-flex items-center gap-1.5" data-testid="open-stitch">
            <Layers size={14} aria-hidden /> {t('takeoff_materials.stitch_open', { defaultValue: 'Join sheets' })}
          </button>
        )}
      </div>
      {open === 'order' && base && (
        <WideModal open onClose={() => setOpen(null)} size="xl" title={t('takeoff_materials.title', { defaultValue: 'Order quantities' })}>
          <MaterialsPanel region={region} base={base} projectId={projectId} />
        </WideModal>
      )}
      {open === 'stitch' && pdfDoc && (
        <StitchDialog doc={pdfDoc} scaleForPageNo={scaleForPageNo} projectId={projectId} docLabel={docLabel} onClose={() => setOpen(null)} />
      )}
    </div>
  );
}

function StitchDialog({ doc, scaleForPageNo, projectId, docLabel, onClose }: { doc: DocLike; scaleForPageNo: (p: number) => ScaleLike; projectId?: string; docLabel?: string; onClose: () => void }) {
  const { t } = useTranslation();
  const [pages, setPages] = useState<(PageLike | null)[]>([]);
  useEffect(() => {
    let live = true;
    void Promise.all(Array.from({ length: doc.numPages }, (_, i) => doc.getPage(i + 1).catch(() => null))).then((p) => live && setPages(p));
    return () => {
      live = false;
    };
  }, [doc]);
  const sheets = useMemo<StitchSheetSource[]>(
    () =>
      pages.flatMap((pg, i) => {
        const sc = scaleForPageNo(i + 1);
        const f = METRES[sc.unitLabel?.toLowerCase()] ?? 0;
        if (!pg || !(sc.pixelsPerUnit > 0) || !f) return [];
        const vp = pg.getViewport({ scale: 1 });
        return [
          {
            id: `p${i + 1}`,
            label: `${docLabel ? docLabel + ' · ' : ''}${t('takeoff_materials.page', { defaultValue: 'Sheet {{n}}', n: i + 1 })}`,
            width: vp.width,
            height: vp.height,
            scale: f / sc.pixelsPerUnit,
            loadSegments: () => pageSegments(pg),
          },
        ];
      }),
    [pages, scaleForPageNo, docLabel, t],
  );
  return (
    <WideModal open onClose={onClose} size="xl" title={t('takeoff_materials.stitch_title', { defaultValue: 'Join sheets' })} subtitle={vectorLayerAvailable ? undefined : t('takeoff_materials.no_vector', { defaultValue: 'Line work could not be read from these sheets, so seams will be reported as not verified.' })}>
      <StitchPanel sheets={sheets} projectId={projectId} />
    </WideModal>
  );
}
