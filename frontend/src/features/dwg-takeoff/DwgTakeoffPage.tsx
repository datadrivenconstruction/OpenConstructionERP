// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * DWG Takeoff page - upload DWG/DXF drawings, view entities in a Canvas2D
 * renderer, toggle layers, and create measurement annotations.
 *
 * Layout:
 *  - Top toolbar: annotation tool palette
 *  - Center: DXF canvas viewer (or empty state)
 *  - Right panel: layers, annotations, selected entity properties
 *  - Bottom filmstrip: drawing list + upload (like BIM page)
 */

import {
  useState,
  useMemo,
  useCallback,
  useRef,
  useEffect,
  useLayoutEffect,
  type ReactNode,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import {
  calculateArea,
  calculateAreaSafe,
  type AreaDegeneracy,
  calculateDistance,
  calculatePerimeter,
  getSegmentLengths,
  formatMeasurement,
  unitFactorToMetres,
} from './lib/measurement';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useApplyProjectUnits } from '@/shared/hooks/useWeatherUnits';
import { DrawingFilmstrip } from './components/DrawingFilmstrip';
import { useHasPermission } from '@/shared/lib/permissionGates';
import { usePermissionReason } from '@/shared/lib/permissionReason';
import { useSearchParams, useNavigate } from 'react-router-dom';
import clsx from 'clsx';
import {
  Upload,
  FileUp,
  Trash2,
  Loader2,
  FileText,
  Zap,
  MessageSquare,
  Info,
  Plus,
  X,
  ShieldCheck,
  Link2,
  EyeOff,
  Eye,
  FolderPlus,
  Sigma,
  Wifi,
  WifiOff,
  BarChart3,
  Download,
  CheckSquare,
  CalendarDays,
  ClipboardCheck,
  ListChecks,
  Ruler,
  FileDown,
  RotateCcw,
  GitCompare,
  FileStack,
  FolderOpen,
  Layers,
} from 'lucide-react';
import { linkConversion } from '../takeoff/lib/link-units';
import { useTakeoffLinkGuard } from '../takeoff/components/useTakeoffLinkGuard';
import { Badge, Button, ConfirmDialog, DismissibleInfo, ElementInfoPopover, ModuleGuideButton, PageHeader, ProjectFilePicker, pickedProjectFileToFile, type DWGElementPayload, type PickedProjectFile } from '@/shared/ui';
import { DWG_TAKEOFF_FORMATS } from '@/shared/lib/projectFileFormats';
import type { FileKind } from '@/features/file-manager/types';
import { formatDuration } from '@/shared/lib/duration';
import { useConfirm } from '@/shared/hooks/useConfirm';
import { useToastStore } from '@/stores/useToastStore';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { useDisplayQuantity } from '@/shared/hooks/useDisplayQuantity';
import { useDwgUploadStore } from '@/stores/useDwgUploadStore';
import { apiGet } from '@/shared/lib/api';
import { boqApi, normalizePositions, type Position } from '@/features/boq/api';
import { BillRowPicker } from '@/features/boq/BillRowPicker';
import { nextPositionOrdinal } from '@/features/boq/nextOrdinal';
import { isSectionHeader, rememberSection, rememberedSection, sectionOptions } from '@/features/boq/sectionChoice';
import { projectsApi } from '@/features/projects/api';
import { installBIMConverter } from '@/features/bim/api';
import { converterPlatformMessage } from '@/features/bim/converterText';
import { useConverterRanges } from '@/features/bim/useConverterRanges';
import { ConverterInstallProgressBar } from '@/features/bim/ConverterInstallProgressBar';
import { AutoInstallConverterNotice } from '@/features/bim/AutoInstallConverterNotice';
import { useAutoInstallConverter } from '@/features/bim/useAutoInstallConverter';
import { ElementCostMatchPanel } from '@/features/match';
import {
  fetchDrawing,
  fetchDrawings,
  deleteDrawing,
  fetchEntities,
  retryDrawingConversion,
  fetchAnnotations,
  createAnnotation,
  deleteAnnotation,
  updateAnnotation,
  linkAnnotationToBoq,
  linkGroupToBoq,
  createEntityGroup,
  fetchOfflineReadiness,
  updateDrawingScale,
  importDrawingFromDocument,
  uploadDrawingRevision,
  USER_MARKUP_LAYER,
} from './api';
import { layersOfNewMarks, layersToRequest, seedVisibleLayerNames } from './lib/layer-seed';
import { groupBookingQuantity } from './lib/group-quantity';
import { linkQuantity, linkUnitSystem } from './lib/link-quantity';
import { linkedElsewhere, pinOfEntity } from './lib/linked-marks';
import { takeoffUpdateToast } from '../boq/updateFromTakeoff';
import { projectUnitSystem } from '@/features/projects/ProjectUnitSystemCard';
import { AnnotationLinkedBadge } from './AnnotationLinkedBadge';
import { Undo2, Redo2, Magnet, Search, ChevronUp, ChevronDown, PanelRightOpen, PanelRightClose, BotMessageSquare, ListPlus, FileSpreadsheet } from 'lucide-react';
import { MEASURE_ICON } from '@/shared/ui/icons/conceptIcons';
import type {
  DxfEntity,
  DxfLayer,
  DwgAnnotation,
  CreateAnnotationPayload,
  DwgOfflineReadiness,
  DwgScaleMode,
} from './api';
import {
  DxfViewer,
  type EntitySelectEvent,
  type EntityContextMenuEvent,
} from './components/DxfViewer';
import { aggregateEntities } from './lib/group-aggregation';
import { getNumberLocale } from '@/stores/usePreferencesStore';
import { effectiveLayout, layoutNames, normalizeSheets, sceneEntities } from './lib/dxf-renderer';
import { expandBlockReferences, groupBlockDefinitions } from './lib/blocks';
import { findTextMatches, type DwgTextMatch } from './lib/dwg-textsearch';
import {
  quantifyByLayer,
  quantityFor,
  unitForMeasure,
  type LayerQuantity,
  type QuantifyMeasure,
} from './lib/auto-quantify';
import { exportQuantifyToExcel } from './lib/dwg-quantify-export';
import { annotationRealValue, annotationTotals, exportUnitLabel, quantifyTotals } from './lib/takeoff-totals';
import { DocumentChatPanel } from '@/features/erp-chat/DocumentChat/DocumentChatPanel';
import {
  bboxOf,
  decimatePolygon,
  outlineOf,
  polygonArea,
  useChatRegionStore,
  storeRegionHost,
  type RegionMode,
} from '@/features/erp-chat/DocumentChat/useChatRegionStore';
import { formatQuantity as formatDisplayQuantity } from '@/features/takeoff/lib/takeoff-display-units';
import { regionOutlineOn } from '@/features/erp-chat/DocumentChat/regionOutline';
import { countEntitiesInRegion } from './lib/region-select';
import { useDocumentChatStore, useDocumentPreviewShapes } from '@/features/erp-chat/DocumentChat/useDocumentChatStore';
import { ghostKey } from '@/features/erp-chat/DocumentChat/ghostShapes';
import { DWG_CHAT_OPEN_KEY, dwgChatDock, dwgChatState, readDwgChatOpen } from './lib/dwgChatDock';
import { conversionErrorText } from './lib/conversion-error';
import { ViewerLoadProgress } from './components/ViewerLoadProgress';
import type { EntityLoadProgress } from './lib/entity-load-progress';
import { ConverterReleaseNotice } from '@/shared/ui/ConverterReleaseNotice';
import { ConversionStages } from '@/shared/ui/ConversionStages';
import { DWG_STAGES, stageFromServer, type ConversionStageId } from '@/shared/lib/conversionStages';
import { exportCanvasToPdf } from './lib/pdf-export';
import { ToolPalette, DWG_NAVIGATE_TOOLS, dwgToolLabel, type DwgTool } from './components/ToolPalette';
import { CalibrationDialog, type CalibrationStep } from './components/CalibrationDialog';
import { SheetStrip } from './components/SheetStrip';
import {
  DwgDrawingCompareDrawer,
  type DwgCompareOverlayState,
} from './DwgDrawingCompareDrawer';
import { dwgTakeoffGuide } from './dwgTakeoffGuide';
import {
  deriveScale as deriveCalibration,
  type CalibrationState,
  type CalibrationUnit,
} from './lib/calibration';
import {
  calibrationKey,
  loadCalibration,
  saveCalibration,
} from './lib/calibration-store';
import {
  canRedo as canRedoFn,
  canUndo as canUndoFn,
  emptyUndoState,
  popRedo,
  popUndo,
  pushUndo,
  snapshotFrom,
  type UndoEntry,
  type UndoState,
} from './lib/undo-stack';
import type { SnapModes } from './lib/snap';
import { LayerPanel } from './components/LayerPanel';
import { EntityNameFilter, entityDisplayName } from './components/EntityNameFilter';
import { TextDisplayControl } from './components/TextDisplayControl';
import type { TextDisplayState } from './lib/text-display-store';
import { loadLineWeights, loadTextDisplay, saveLineWeights, saveTextDisplay } from './lib/text-display-store';
import CreateTaskFromDwgModal from './CreateTaskFromDwgModal';
import LinkDocumentToDwgModal from './LinkDocumentToDwgModal';
import LinkActivityToDwgModal from './LinkActivityToDwgModal';
import LinkRequirementToDwgModal from './LinkRequirementToDwgModal';
import { fmtFixed, fmtList, fmtPrecision, formatFileSize } from '@/shared/lib/formatters';
import { computeExtents, isImplausibleSpan } from './lib/viewport';
import { compareNames } from '@/shared/lib/collator';
import { DesignOffer } from '@/modules/design/DesignOffer';
// boqApi / Position import removed - BOQ picker now handled via ElementInfoPopover callback

/** The stores "Open from project files" reads in this module. The documents
 *  module is always included by the picker; this names the one beside it. */
const DWG_PICKER_KINDS: readonly FileKind[] = ['dwg_drawing'];

/** Where "Manual install instructions" sends someone.
 *
 *  Pinned to the same commit the installer fetches, not to the branch tip.
 *  The backend pins the same SHA in `_DDC_DEFAULT_REF`
 *  (`backend/app/modules/takeoff/router.py`); the two have to stay equal.
 *  This link used to point at `/tree/main/`, so anyone following the manual
 *  route by hand got a different build from the one the Install button would
 *  have fetched, and then reported bugs against a version we could not
 *  reproduce. If the backend pin moves, move this with it. */
const DWG_CONVERTER_MANUAL_URL =
  'https://github.com/datadrivenconstruction/cad2data-Revit-IFC-DWG/releases/tag/v2026.10.0';

/* ── Helpers ─────────────────────────────────────────────────────────── */

function extractLayers(
  entities: DxfEntity[],
  annotations: DwgAnnotation[] = [],
): DxfLayer[] {
  const map = new Map<string, { color: string | number; count: number }>();
  for (const e of entities) {
    const existing = map.get(e.layer);
    if (existing) {
      existing.count++;
    } else {
      map.set(e.layer, { color: e.color, count: 1 });
    }
  }
  // Virtual layers (USER_MARKUP / ANNOTATIONS) - one entry per distinct
  // ``layer_name`` found on the annotation list, so estimators can toggle
  // hand-drawn markups separately from DXF entity layers. Default fallback
  // is USER_MARKUP for legacy annotations without a layer_name.
  const annLayerCounts = new Map<string, number>();
  for (const ann of annotations) {
    const name = ann.layer_name || USER_MARKUP_LAYER;
    annLayerCounts.set(name, (annLayerCounts.get(name) ?? 0) + 1);
  }
  for (const [name, count] of annLayerCounts.entries()) {
    if (!map.has(name)) {
      // Use a neutral accent color that stands out from DXF defaults.
      map.set(name, { color: '#f59e0b', count });
    } else {
      map.get(name)!.count += count;
    }
  }

  return Array.from(map.entries())
    .map(([name, { color, count }]) => ({
      name,
      color,
      visible: true,
      entity_count: count,
    }))
    .sort((a, b) => compareNames(a.name, b.name));
}

/** Convert a DxfEntity into the shared ElementInfoPopover payload shape.
 *
 *  ``effectiveScale`` converts raw DXF units to real metres (combines the
 *  DXF $INSUNITS factor with the user-picked paper scale). Without it the
 *  popover shows raw coordinate numbers - e.g. ``3580.2 m`` for a 3.58 m
 *  wall that is stored in a mm-unit file. */
function toDWGElementPayload(
  entity: DxfEntity,
  effectiveScale: number,
  opts?: {
    calculatePerimeter?: (verts: { x: number; y: number }[], closed: boolean) => number;
    calculateArea?: (verts: { x: number; y: number }[]) => number;
    calculateDistance?: (a: { x: number; y: number }, b: { x: number; y: number }) => number;
  },
): DWGElementPayload {
  const measurements: Record<string, { value: number; unit: string }> = {};
  const s = effectiveScale;
  const s2 = s * s;

  // Polyline measurements
  if (entity.type === 'LWPOLYLINE' && entity.vertices && entity.vertices.length >= 2) {
    const closed = !!entity.closed;
    if (opts?.calculatePerimeter) {
      measurements['Perimeter'] = {
        value: opts.calculatePerimeter(entity.vertices, closed) * s,
        unit: 'm',
      };
    }
    if (closed && opts?.calculateArea) {
      const area = opts.calculateArea(entity.vertices) * s2;
      if (area > 0) {
        measurements['Area'] = { value: area, unit: 'm\u00B2' };
      }
    }
    measurements['Segments'] = {
      value: closed ? entity.vertices.length : entity.vertices.length - 1,
      unit: '',
    };
  }

  // Line length
  if (entity.type === 'LINE' && entity.start && entity.end && opts?.calculateDistance) {
    measurements['Length'] = {
      value: opts.calculateDistance(entity.start, entity.end) * s,
      unit: 'm',
    };
  }

  // Circle measurements
  if (entity.type === 'CIRCLE' && entity.radius != null) {
    const r = entity.radius * s;
    measurements['Radius'] = { value: r, unit: 'm' };
    measurements['Circumference'] = {
      value: 2 * Math.PI * r,
      unit: 'm',
    };
    measurements['Area'] = {
      value: Math.PI * r ** 2,
      unit: 'm\u00B2',
    };
  }

  // ARC radius
  if (entity.type === 'ARC' && entity.radius != null) {
    measurements['Radius'] = { value: entity.radius * s, unit: 'm' };
  }

  // Extra properties
  const properties: Record<string, unknown> = {};
  if (entity.text) properties['Text'] = entity.text;
  if (entity.block_name) properties['Block'] = entity.block_name;
  if (entity.closed !== undefined) properties['Closed'] = entity.closed ? 'Yes' : 'No';
  if (entity.height != null) properties['Height'] = entity.height;
  if (entity.rotation != null) properties['Rotation'] = entity.rotation;

  return {
    source: 'dwg',
    id: entity.id,
    type: entity.type,
    layer: entity.layer,
    color: entity.color,
    measurements,
    properties,
  };
}

/**
 * Compute a geometric centroid for a DXF entity. Used as the insertion
 * point for the `text_pin` annotation that backs a BOQ link.  Falls back
 * sensibly when the entity doesn't carry the shape it "should" (defensive -
 * DXF files in the wild are messy).
 */
function computeEntityCentroid(entity: DxfEntity): { x: number; y: number } {
  if (entity.type === 'LINE' && entity.start && entity.end) {
    return {
      x: (entity.start.x + entity.end.x) / 2,
      y: (entity.start.y + entity.end.y) / 2,
    };
  }
  if (entity.vertices && entity.vertices.length > 0) {
    const n = entity.vertices.length;
    const sum = entity.vertices.reduce(
      (acc, v) => ({ x: acc.x + v.x, y: acc.y + v.y }),
      { x: 0, y: 0 },
    );
    return { x: sum.x / n, y: sum.y / n };
  }
  if (entity.start) return entity.start;
  return { x: 0, y: 0 };
}

/**
 * Derive the primary BOQ-relevant measurement from a DXF entity.
 * Returns the canonical backend unit (`m` / `m2`) and rounded value,
 * or null when the entity carries no measurable geometry.
 *
 * ``effectiveScale`` converts raw DXF units to real metres. Combines
 * the DXF header's $INSUNITS (mm/cm/m/…) with the user-chosen paper
 * scale. Callers must pass this so the value that gets pushed to BOQ
 * matches what the user sees on the canvas.
 */
/** A linked quantity as text: grouped, at most the two decimals it was rounded to. */
function formatLinkQuantity(value: number): string {
  return value.toLocaleString(getNumberLocale(), { maximumFractionDigits: 2 });
}

function extractEntityMeasurement(
  entity: DxfEntity,
  effectiveScale: number,
): { value: number; unit: string; kind: 'length' | 'area' | 'radius' } | null {
  const s = effectiveScale;
  const s2 = s * s;
  if (entity.type === 'LWPOLYLINE' && entity.vertices && entity.vertices.length >= 2) {
    const closed = !!entity.closed;
    if (closed) {
      const area = calculateArea(entity.vertices) * s2;
      if (area > 0) {
        return { value: area, unit: 'm2', kind: 'area' };
      }
    }
    const perimeter = calculatePerimeter(entity.vertices, closed) * s;
    return { value: perimeter, unit: 'm', kind: 'length' };
  }
  if (entity.type === 'LINE' && entity.start && entity.end) {
    const len = calculateDistance(entity.start, entity.end) * s;
    return { value: len, unit: 'm', kind: 'length' };
  }
  if (entity.type === 'CIRCLE' && entity.radius != null) {
    const area = Math.PI * (entity.radius * s) ** 2;
    return { value: area, unit: 'm2', kind: 'area' };
  }
  if (entity.type === 'ARC' && entity.radius != null) {
    return { value: entity.radius * s, unit: 'm', kind: 'radius' };
  }
  return null;
}

/* ── Offline Ready badge (R3 #9) ──────────────────────────────────── */

/**
 * Small pill that surfaces the backend "offline-readiness" probe.
 *
 * Traffic-light states:
 *   🟢 ``ready`` - local DWG converter present; everything runs offline.
 *   🟡 ``converter_available=false`` - DXF-only mode; hint to install
 *      the binary to unlock ``.dwg`` upload. Also surfaced when the
 *      probe failed to reach the backend (treated as "unknown").
 * Clicking the pill reveals a concise install hint; the tooltip on
 * hover conveys the 80 % case without any interaction.
 */
function OfflineReadyBadge({
  readiness,
  isLoading,
  placement = 'down',
  'data-testid': testId,
}: {
  readiness: DwgOfflineReadiness | undefined;
  isLoading: boolean;
  /** Where the hint opens; 'up' for the status bar at the bottom edge. */
  placement?: 'down' | 'up';
  'data-testid'?: string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [showHint, setShowHint] = useState(false);

  // One-click DDC DWG converter install. Hits the same
  // /v1/takeoff/converters/dwg/install/ endpoint the BIM page uses, then
  // invalidates `dwg-offline-readiness` so the green "Offline Ready" pill
  // appears without a manual refresh.
  const installMutation = useMutation({
    mutationFn: () => installBIMConverter('dwg'),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ['dwg-offline-readiness'] });
      queryClient.invalidateQueries({ queryKey: ['bim-converters'] });
      if (result.installed) {
        addToast({
          type: 'success',
          title: t('dwg_takeoff.converter_install_success_title', {
            defaultValue: 'DWG converter installed',
          }),
          message:
            result.message ||
            t('dwg_takeoff.converter_install_success_msg', {
              defaultValue: '.dwg uploads will now run locally.',
            }),
        });
        setShowHint(false);
      } else if (result.platform_unsupported) {
        addToast({
          type: 'warning',
          title: t('dwg_takeoff.converter_install_partial_title', {
            defaultValue: 'Install needs attention',
          }),
          message: converterPlatformMessage(t, 'dwg'),
        });
      } else {
        addToast({
          type: 'warning',
          title: t('dwg_takeoff.converter_install_partial_title', {
            defaultValue: 'Install needs attention',
          }),
          message: result.message || 'Could not finish the install.',
        });
      }
    },
    onError: (error: unknown) => {
      const message =
        error instanceof Error ? error.message : String(error ?? 'Unknown error');
      addToast({
        type: 'error',
        title: t('dwg_takeoff.converter_install_error_title', {
          defaultValue: 'Install failed',
        }),
        message,
      });
    },
  });

  if (isLoading) {
    return (
      <div
        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-surface-secondary border border-border-light text-2xs text-content-tertiary"
        data-testid={testId}
      >
        <Loader2 size={12} className="animate-spin" />
        {t('dwg_takeoff.offline_checking', { defaultValue: 'Checking...' })}
      </div>
    );
  }

  const ready = readiness?.ready ?? false;
  const converterMissing = readiness && !readiness.converter_available;
  // Only claim "runs on your machine" when the server is genuinely a
  // same-machine, non-hosted deployment. On the hosted demo we tell the
  // honest truth: processing happens on the user's OpenConstructionERP
  // server and is never forwarded to a third party.
  const localOnly = readiness?.local_only ?? false;
  const readyTooltip = localOnly
    ? t('dwg_takeoff.offline_ready_tooltip_local', {
        defaultValue:
          'This tool works fully offline - conversions run on your machine.',
      })
    : t('dwg_takeoff.offline_ready_tooltip_server', {
        defaultValue:
          'Conversions run on your OpenConstructionERP server and are never sent to third parties.',
      });

  return (
    <div className="relative" data-testid={testId}>
      <button
        type="button"
        onClick={() => setShowHint((v) => !v)}
        className={clsx(
          'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-2xs font-medium transition-colors',
          ready
            ? 'bg-semantic-success/10 border-semantic-success/30 text-semantic-success hover:bg-semantic-success/15'
            : 'bg-semantic-warning/10 border-semantic-warning/30 text-semantic-warning hover:bg-semantic-warning/15',
        )}
        title={
          ready
            ? readyTooltip
            : t('dwg_takeoff.offline_install_tooltip', {
                defaultValue:
                  'Install the local DWG converter to enable offline .dwg conversion. DXF files already work.',
              })
        }
        aria-label={
          ready
            ? t('dwg_takeoff.offline_ready', { defaultValue: 'Offline Ready' })
            : t('dwg_takeoff.offline_install', { defaultValue: 'Install converter' })
        }
      >
        {ready ? <Wifi size={12} /> : <WifiOff size={12} />}
        <span className="relative flex h-1.5 w-1.5">
          <span
            className={clsx(
              'absolute inline-flex h-full w-full rounded-full opacity-75',
              ready ? 'bg-semantic-success animate-ping' : 'bg-semantic-warning',
            )}
          />
          <span
            className={clsx(
              'relative inline-flex h-1.5 w-1.5 rounded-full',
              ready ? 'bg-semantic-success' : 'bg-semantic-warning',
            )}
          />
        </span>
        {ready
          ? t('dwg_takeoff.offline_ready', { defaultValue: 'Offline Ready' })
          : t('dwg_takeoff.offline_install', { defaultValue: 'Install converter' })}
      </button>

      {showHint && (
        <div
          className={clsx(
            'absolute right-0 z-dropdown w-72 rounded-xl border border-border-light bg-surface-elevated shadow-md p-3 text-2xs',
            placement === 'up' ? 'bottom-full mb-1.5' : 'top-full mt-1.5',
          )}
          data-testid="dwg-offline-hint"
        >
          <div className="flex items-start justify-between gap-2 mb-1.5">
            <div className="font-semibold text-content-primary">
              {ready
                ? t('dwg_takeoff.offline_ready', { defaultValue: 'Offline Ready' })
                : t('dwg_takeoff.offline_install', { defaultValue: 'Install converter' })}
            </div>
            <button
              type="button"
              onClick={() => setShowHint(false)}
              aria-label={t('common.close', { defaultValue: 'Close' })}
              title={t('common.close', { defaultValue: 'Close' })}
              className="text-content-tertiary hover:text-content-primary"
            >
              <X size={12} />
            </button>
          </div>
          <p className="text-content-secondary leading-relaxed">
            {readiness?.message ?? readyTooltip}
          </p>
          {converterMissing && (
            <>
              <div className="mt-2 rounded-md bg-semantic-warning/10 border border-semantic-warning/20 px-2 py-1.5 text-2xs text-semantic-warning">
                {t('dwg_takeoff.offline_install_hint', {
                  defaultValue:
                    'Upload DXF files to continue without the converter, or install it to enable .dwg support.',
                })}
              </div>
              <button
                type="button"
                onClick={() => installMutation.mutate()}
                disabled={installMutation.isPending}
                data-testid="dwg-converter-install-btn"
                className="mt-2 w-full inline-flex items-center justify-center gap-1.5 rounded-md bg-oe-blue text-white text-2xs font-semibold px-2.5 py-2 hover:bg-oe-blue-dark disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
              >
                {installMutation.isPending ? (
                  <>
                    <Loader2 size={12} className="animate-spin" />
                    {t('dwg_takeoff.converter_installing', {
                      defaultValue: 'Installing…',
                    })}
                  </>
                ) : (
                  <>
                    <Download size={12} />
                    {t('dwg_takeoff.converter_install_now', {
                      defaultValue: 'Install latest DWG converter',
                    })}
                  </>
                )}
              </button>
              {installMutation.isPending && (
                <div className="mt-2">
                  <ConverterInstallProgressBar
                    converterId="dwg"
                    installing={installMutation.isPending}
                  />
                </div>
              )}
              <a
                href={DWG_CONVERTER_MANUAL_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="mt-1.5 block text-center text-2xs text-content-tertiary hover:text-content-secondary underline"
              >
                {t('dwg_takeoff.converter_install_manual', {
                  defaultValue: 'Manual install instructions',
                })}
              </a>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/* ── Component ─────────────────────────────────────────────────────── */

export function DwgTakeoffPage() {
  const { t } = useTranslation();
  const dwgRange = useConverterRanges(['dwg']);
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  // Display measurement system for the auto-quantify Excel export (write-only
  // boundary). Storage stays metric-canonical; the export helper converts the
  // headers + values to imperial when this preference is "imperial".
  const measurementSystem = usePreferencesStore((s) => s.measurementSystem);
  // Measurement-system seam for the read-only summary surfaces + the
  // CSV/PDF summary exports. Every quantity these render/write is metric-
  // canonical; ``q.convert``/``q.unitFor`` relabel (and, for imperial, scale)
  // them at the display boundary. Storage / BOQ-link values are never touched.
  const q = useDisplayQuantity();
  const navigate = useNavigate();
  const activeProjectId = useProjectContextStore((s) => s.activeProjectId);
  const setActiveProject = useProjectContextStore((s) => s.setActiveProject);

  // Fallback: if no project is currently active (e.g. first load after
  // ``clearProject`` wiped a stale id from localStorage), use the first
  // project from the server list. Without this, ``fetchDrawings('')``
  // short-circuits to ``[]`` and the DWG panel looks empty on every
  // reload, reported as losing every document on reload.
  // The drawings themselves are always persisted server-side; only the
  // client-side project context was lost.
  const {
    data: projects = [],
    isLoading: projectsLoading,
    isError: projectsFailed,
  } = useQuery({
    queryKey: ['projects'],
    queryFn: projectsApi.list,
    staleTime: 5 * 60_000,
  });
  const projectId = activeProjectId || projects[0]?.id || '';
  useApplyProjectUnits(projectId);
  // Same cache entry as useApplyProjectUnits; the link dialog follows the project's units.
  const { data: activeProject } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => projectsApi.get(projectId),
    enabled: !!projectId,
    staleTime: 60_000,
  });
  // The default above turns a failed request into an empty array, so this must
  // require the query to have SUCCEEDED before it calls the account empty.
  // Otherwise an unreachable backend renders "Create a project first" to
  // someone who already has projects, and the obvious response to that advice
  // is to create a duplicate.
  const noProjects = !projectsLoading && !projectsFailed && projects.length === 0;

  // Persist the fallback choice so subsequent reloads and sibling
  // modules (BIM, BOQ, CDE) see the same active project instead of each
  // picking the "first" independently.
  useEffect(() => {
    if (!activeProjectId && projectId) {
      const picked = projects.find((p) => p.id === projectId);
      if (picked) setActiveProject(picked.id, picked.name);
    }
  }, [activeProjectId, projectId, projects, setActiveProject]);

  // Deep-link support: ?drawingId=xxx opens a specific drawing.
  // From the Documents / File Manager "Open in DWG Takeoff" action we also
  // accept ?docId=xxx (+ optional ?docName=xxx). When a document has no
  // matching drawing yet we import one on demand (see the effect below) so
  // the document opens immediately instead of showing a blank viewer.
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkDrawingId = searchParams.get('drawingId');
  const deepLinkDocId = searchParams.get('docId');
  const deepLinkDocName = searchParams.get('docName');
  /** Tracks the in-flight on-demand import from a document deep-link so the
   *  viewer shows an honest "Opening document…" card instead of the empty
   *  upload hero while the drawing is being created server-side. Latched by
   *  document id so a single deep-link is imported exactly once even under
   *  StrictMode's double-effect-invoke in dev. */
  const [importingDocId, setImportingDocId] = useState<string | null>(null);
  const importedDocRef = useRef<string | null>(null);

  // State
  const [selectedDrawingId, setSelectedDrawingId] = useState<string | null>(null);
  // Revision compare (Item 17) - drawer visibility + onion-skin overlay hint.
  const [showCompare, setShowCompare] = useState(false);
  const [compareOverlay, setCompareOverlay] = useState<DwgCompareOverlayState>({
    enabled: false,
    opacity: 0.5,
  });
  const [activeTool, setActiveTool] = useState<DwgTool>('select');
  const [activeColor, setActiveColor] = useState('#ef4444');

  /* ── Q1 UX #2: Undo / redo stack ────────────────────────────────────
   * Holds the last 50 annotation mutations (create / delete / edit).
   * Reset when the selected drawing changes - an undo from drawing A
   * should not delete something on drawing B. */
  const [undoState, setUndoState] = useState<UndoState>(() => emptyUndoState());
  useEffect(() => {
    setUndoState(emptyUndoState());
  }, [selectedDrawingId]);

  /* ── Q1 UX #4: Snap modes ──────────────────────────────────────────
   * Estimators who want endpoint-only usually work across large plans,
   * so both modes default off. Persisted to localStorage so the user's
   * last choice survives a reload - snap mode is a preference, not a
   * per-drawing setting. */
  const [snapModes, setSnapModes] = useState<SnapModes>(() => {
    try {
      const raw = localStorage.getItem('dwg:snap_modes');
      if (raw) return JSON.parse(raw) as SnapModes;
    } catch {
      /* fall through */
    }
    return { endpoint: false, midpoint: false, intersection: false };
  });
  useEffect(() => {
    try {
      localStorage.setItem('dwg:snap_modes', JSON.stringify(snapModes));
    } catch {
      /* storage quota / disabled - acceptable fallback is in-memory only */
    }
  }, [snapModes]);
  const [snapMenuOpen, setSnapMenuOpen] = useState(false);
  const snapToggleRef = useRef<HTMLButtonElement>(null);
  const [snapMenuPos, setSnapMenuPos] = useState<{ top: number; left: number } | null>(null);
  useLayoutEffect(() => {
    if (!snapMenuOpen || !snapToggleRef.current) return;
    const r = snapToggleRef.current.getBoundingClientRect();
    setSnapMenuPos({ top: r.bottom + 4, left: Math.max(8, Math.min(r.left, window.innerWidth - 232)) });
  }, [snapMenuOpen]);
  // The workspace fills the viewport below wherever the page starts, so
  // banners above it (demo, trial) never push the drawing list off screen.
  const pageRootRef = useRef<HTMLDivElement>(null);
  const [pageHeight, setPageHeight] = useState<string>('calc(100vh - 56px)');
  useLayoutEffect(() => {
    const measure = () => {
      const el = pageRootRef.current;
      if (!el) return;
      const top = el.getBoundingClientRect().top + window.scrollY;
      // Below md the app shows a fixed bottom navigation bar.
      const bottomNav = window.innerWidth < 768 ? 64 : 0;
      setPageHeight(`${Math.max(420, window.innerHeight - top - bottomNav)}px`);
    };
    measure();
    window.addEventListener('resize', measure);
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    ro?.observe(document.body);
    return () => {
      window.removeEventListener('resize', measure);
      ro?.disconnect();
    };
  }, []);

  /* ── Text display ──────────────────────────────────────────────────
   * Hide every label on the sheet, or draw them smaller / larger than the
   * drawing asks for. Stored globally like the snap modes rather than per
   * drawing: it says how big this person wants to read, not anything about
   * the file. Display only - the entity list the viewer measures, hit-tests
   * and quantifies is the same list either way. */
  const [textDisplay, setTextDisplay] = useState<TextDisplayState>(() => loadTextDisplay());
  const [showLineWeights, setShowLineWeights] = useState<boolean>(() => loadLineWeights());
  useEffect(() => {
    saveLineWeights(showLineWeights);
  }, [showLineWeights]);
  useEffect(() => {
    saveTextDisplay(textDisplay);
  }, [textDisplay]);
  /**
   * Drawing scale denominator (RFC 13 #13). `1` = use raw DXF units as
   * meters. `50` = the drawing is 1:50, so a 0.20-unit segment represents
   * 10 metres in the real world. Persisted per-drawing in localStorage so
   * the estimator doesn't have to re-enter it every time they reopen a
   * site plan.
   */
  const [drawingScale, setDrawingScale] = useState<number>(1);
  const [scaleMode, setScaleMode] = useState<DwgScaleMode>('preset');
  const [isCalibrating, setIsCalibrating] = useState(false);
  const [calibrationPixels, setCalibrationPixels] = useState<number | null>(null);

  /* ── Two-click calibration (Goal 1) ──────────────────────────────────
   * Independent of the pre-existing scale/calibration UI in the right
   * panel. Driven by the "Calibrate" (K) tool in the palette:
   *   - ``calibStep`` walks the state machine: 1 = waiting for A,
   *     2 = waiting for B, 3 = modal open with length input.
   *   - ``calibPointA`` / ``calibPointB`` are world-space coordinates
   *     captured from the viewer's ``onCalibrationPoint`` callback.
   *   - ``calibration`` is the active (persisted) scale for the current
   *     drawing + layout, loaded from localStorage on select/layout change. */
  const [calibStep, setCalibStep] = useState<CalibrationStep>(0);
  const [calibPointA, setCalibPointA] = useState<{ x: number; y: number } | null>(null);
  const [calibPointB, setCalibPointB] = useState<{ x: number; y: number } | null>(null);
  const [calibration, setCalibration] = useState<CalibrationState | null>(null);

  // Persist the scale per drawing ID - switching drawings restores its scale.
  useEffect(() => {
    if (!selectedDrawingId) return;
    const raw = localStorage.getItem(`dwg:scale:${selectedDrawingId}`);
    const parsed = raw ? Number(raw) : NaN;
    setDrawingScale(Number.isFinite(parsed) && parsed > 0 ? parsed : 1);
    setScaleMode(
      (localStorage.getItem(`dwg:scale_mode:${selectedDrawingId}`) as DwgScaleMode | null) ?? 'preset',
    );
    // Reset transient calibration state when the user switches drawing.
    setIsCalibrating(false);
    setCalibrationPixels(null);
  }, [selectedDrawingId]);

  useEffect(() => {
    if (!selectedDrawingId) return;
    localStorage.setItem(`dwg:scale:${selectedDrawingId}`, String(drawingScale));
    localStorage.setItem(`dwg:scale_mode:${selectedDrawingId}`, scaleMode);
  }, [selectedDrawingId, drawingScale, scaleMode]);

  /* ── DWG upload store subscription ───────────────────────────────────
   * When a store-based upload finishes, invalidate the drawings list and
   * auto-select the new one. Runs outside React so a job that completes
   * while the user is on another page still refreshes their list on
   * return. */
  useEffect(() => {
    const unsub = useDwgUploadStore.subscribe((state, prevState) => {
      if (!projectId) return;
      for (const [id, job] of state.jobs) {
        const prev = prevState.jobs.get(id);
        // As soon as the upload POST returns and the backend's drawing
        // row exists (drawingId is set), auto-select it so the user
        // immediately sees the ConversionProgressCard bound to *their*
        // specific drawing - instead of staring at the upload card with
        // a vague corner dock. The card itself drives the 3-8 minute
        // wait honestly, with elapsed time + step list.
        if (
          job.drawingId
          && !prev?.drawingId
          && job.projectId === projectId
        ) {
          queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
          setSelectedDrawingId(job.drawingId);
        }
        if (prev?.status !== 'ready' && job.status === 'ready' && job.projectId === projectId) {
          queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
          queryClient.invalidateQueries({ queryKey: ['documents'] });
          queryClient.invalidateQueries({ queryKey: ['dwg-entities', job.drawingId] });
          if (job.drawingId) setSelectedDrawingId(job.drawingId);
          addToast({
            type: 'success',
            title: t('dwg_takeoff.upload_success', { defaultValue: 'Drawing uploaded' }),
          });
        }
        if (prev?.status !== 'error' && job.status === 'error' && job.projectId === projectId) {
          addToast({
            type: 'error',
            title: t('dwg_takeoff.upload_error', { defaultValue: 'Upload failed' }),
            message: conversionErrorText(job.errorCode, job.errorMessage, t) ?? undefined,
          });
        }
      }
    });
    return unsub;
  }, [projectId, queryClient, addToast, t]);
  const [visibleLayers, setVisibleLayers] = useState<Set<string>>(new Set());
  const [visibleNames, setVisibleNames] = useState<Set<string>>(new Set());
  /**
   * Full layer roster for the drawing, accumulated across server-filtered
   * entity fetches. The entities query only ships the layers the user has
   * toggled on (perf - a medium DWG carries 50k+ entities), which means the
   * `layers` list derived from those entities would otherwise lose every
   * hidden layer's row and the user could never re-enable it. We remember
   * the union of layer names + metadata ever seen so the LayerPanel keeps
   * the complete, toggle-able roster regardless of what the last fetch
   * filtered out. Reset whenever the selected drawing changes.
   */
  const [allLayers, setAllLayers] = useState<DxfLayer[]>([]);
  /**
   * Multi-entity selection (RFC 11). A single-click produces a one-item set;
   * Shift+click toggles membership; Escape clears. `primarySelectedEntityId`
   * below is the first element of the set and drives the single-entity UI
   * affordances (properties panel, link-to-BOQ popover).
   */
  const [selectedEntityIds, setSelectedEntityIds] = useState<Set<string>>(new Set());
  /** Per-entity hide state (RFC 11). Filter is applied in DxfViewer. */
  const [hiddenEntityIds, setHiddenEntityIds] = useState<Set<string>>(new Set());
  const [selectedAnnotationId, setSelectedAnnotationId] = useState<string | null>(null);
  /** Right-click context menu state. */
  const [contextMenu, setContextMenu] = useState<
    { entityId: string; screenX: number; screenY: number } | null
  >(null);
  const [rightTab, setRightTab] = useState<
    'layers' | 'annotations' | 'properties' | 'summary' | 'scale'
  >('layers');

  /** Inline cross-module link modals (mirrors the BIM page pattern).
   *  Each holds the selected DWG entity + drawing context for the
   *  corresponding modal - null when the modal is closed. */
  const [createTaskFor, setCreateTaskFor] = useState<{
    entityIds: string[];
    drawingId: string;
    entityLabel?: string;
  } | null>(null);
  const [linkDocumentFor, setLinkDocumentFor] = useState<{
    entityIds: string[];
    drawingId: string;
    entityLabel?: string;
  } | null>(null);
  const [linkActivityFor, setLinkActivityFor] = useState<{
    entityIds: string[];
    drawingId: string;
    entityLabel?: string;
  } | null>(null);
  const [linkRequirementFor, setLinkRequirementFor] = useState<{
    entityIds: string[];
    drawingId: string;
    entityLabel?: string;
  } | null>(null);
  const [showUpload, setShowUpload] = useState(false);
  // Below md the side panel would take most of the screen, so it opens on demand.
  const [mobilePanelOpen, setMobilePanelOpen] = useState(false);
  /** Document chat docked beside the side panel, persisted like the PDF takeoff. */
  const [showChat, setShowChat] = useState<boolean>(readDwgChatOpen);
  useEffect(() => {
    try { localStorage.setItem(DWG_CHAT_OPEN_KEY, String(showChat)); } catch { /* ignore */ }
  }, [showChat]);
  /** Width of the row that holds drawing, side panel and chat; drives dwgChatDock. */
  const [workspaceWidth, setWorkspaceWidth] = useState(0);
  const workspaceObserver = useRef<ResizeObserver | null>(null);
  const measureWorkspace = useCallback((row: HTMLDivElement | null) => {
    workspaceObserver.current?.disconnect();
    workspaceObserver.current = null;
    if (!row || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setWorkspaceWidth(row.clientWidth));
    ro.observe(row);
    setWorkspaceWidth(row.clientWidth);
    workspaceObserver.current = ro;
  }, []);
  // The global chat docks beside the page and the row shrinks with it, so the chat takes
  // no width inside the row: the layers panel still gives way below 60% for the drawing.
  const chatDock = dwgChatDock({
    workspace: workspaceWidth,
    chat: 0,
    panelOpen: true,
    chatOpen: showChat,
  });
  const [uploadName, setUploadName] = useState('');
  const [uploadDiscipline, setUploadDiscipline] = useState('architectural');
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // Separate picker for the toolbar "Upload new revision" action so it never
  // collides with the main new-drawing upload flow above.
  const revisionInputRef = useRef<HTMLInputElement>(null);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  /** "Open from project files" picker: lists the DWG/DXF already filed in
   *  this project so the user does not have to find the drawing on their own
   *  machine again. Picking one downloads its bytes into the SAME
   *  `uploadFile` state a local pick fills, so the rest of the upload flow
   *  (name, discipline, converter auto-install) is untouched. */
  const [showProjectFilePicker, setShowProjectFilePicker] = useState(false);
  const [pickingFileId, setPickingFileId] = useState<string | null>(null);
  /** Visual drop-zone hover state - flips on `dragenter`/`dragover` and
   *  back on `dragleave`/`drop`. The hero card and modal both bind to it
   *  so the dashed border highlights while a real file is hovering, not
   *  only on mouse-hover. */
  const [isDragActive, setIsDragActive] = useState(false);
  const { confirm: confirmAnnotDelete, ...annotDeleteConfirmProps } = useConfirm();
  // filmstripExpanded removed in v1.8.3 - drawings are always visible
  // per UX feedback. No auto-hide, no collapse toggle.
  /** Screen position for floating entity info popup. */
  const [entityPopup, setEntityPopup] = useState<{ x: number; y: number } | null>(null);

  /* ── BOQ-link picker state ─────────────────────────────────────────
   * Mirrors the self-contained picker from the PDF takeoff module
   * (frontend/src/modules/pdf-takeoff/TakeoffViewerModule.tsx).  The picker
   * can discover project + BOQ on its own and supports creating a new
   * position inline. */
  const [linkingEntityId, setLinkingEntityId] = useState<string | null>(null);
  const [linkPickerProjectId, setLinkPickerProjectId] = useState('');
  const [linkPickerBoqId, setLinkPickerBoqId] = useState('');
  const { plan: planLink, dialogs: linkDialogs } = useTakeoffLinkGuard();
  const [linkPickerProjects, setLinkPickerProjects] = useState<{ id: string; name: string }[]>([]);
  const [linkPickerBoqs, setLinkPickerBoqs] = useState<{ id: string; name: string }[]>([]);
  const [linkBoqPositions, setLinkBoqPositions] = useState<Position[]>([]);
  const [linkBoqsLoading, setLinkBoqsLoading] = useState(false);
  const [linkPositionsLoading, setLinkPositionsLoading] = useState(false);
  const [linkingInProgress, setLinkingInProgress] = useState(false);
  const [linkPickerSearch, setLinkPickerSearch] = useState('');
  const [linkPickerMode, setLinkPickerMode] = useState<'pick' | 'create'>('pick');
  /** Section a created position goes under; '' is the top level. */
  const [linkPickerSectionId, setLinkPickerSectionId] = useState('');

  // Queries
  const { data: drawings = [], isLoading: loadingDrawings } = useQuery({
    queryKey: ['dwg-drawings', projectId],
    queryFn: () => fetchDrawings(projectId),
    enabled: !!projectId,
  });


  /**
   * Layers to request from the backend. While `visibleLayers` is empty the
   * full roster is not yet known (it is reset on every drawing switch), so
   * we fetch ALL layers unfiltered to discover them. Once the user has a
   * concrete visible set the backend filters the entity payload before
   * serialising - only the toggled-on layers come over the wire. Sorted so
   * the array is a stable React Query cache key (toggling A then B yields
   * the same key as B then A).
   */
  // Which drawing `visibleLayers` was seeded for; see `layersToRequest`.
  const [layersSeededFor, setLayersSeededFor] = useState<string | null>(null);
  const requestedLayers = useMemo(
    () => layersToRequest(visibleLayers, layersSeededFor, selectedDrawingId),
    [visibleLayers, layersSeededFor, selectedDrawingId],
  );

  const [entityLoad, setEntityLoad] = useState<EntityLoadProgress | null>(null);
  const {
    data: entities = [],
    isLoading: loadingEntities,
    isSuccess: entitiesLoaded,
    isFetching: entitiesFetching,
  } = useQuery({
    queryKey: ['dwg-entities', selectedDrawingId, requestedLayers],
    queryFn: () =>
      fetchEntities(
        selectedDrawingId!,
        requestedLayers.length > 0 ? requestedLayers : undefined,
        setEntityLoad,
      ),
    select: normalizeSheets,
    enabled: !!selectedDrawingId,
  });

  const { data: annotations = [] } = useQuery({
    queryKey: ['dwg-annotations', selectedDrawingId],
    queryFn: () => fetchAnnotations(selectedDrawingId!),
    enabled: !!selectedDrawingId,
  });

  /* ── Honest progress: backend status polling ────────────────────────
   * The /drawings list reflects the row at first paint, but for .dwg
   * uploads the backend dispatches conversion as an asyncio.create_task
   * and immediately returns `status="processing"` - that row can stay
   * "processing" for 3-8 minutes on a medium DWG. Without active
   * polling the user previously saw the empty DxfViewer (entities=[])
   * and assumed it was "loaded but broken". Poll every 3.5 s while the
   * drawing is not yet ready so we can render an honest conversion
   * card and invalidate the entities query when it flips to `ready`.
   *
   * The query reads its own dedicated `dwg-drawing` queryKey so we
   * don't keep refetching the whole drawings list (which would also
   * trash the SheetStrip thumbnails). */
  const selectedDrawingFromList = useMemo(
    () => drawings.find((d) => d.id === selectedDrawingId),
    [drawings, selectedDrawingId],
  );
  const { data: liveDrawing } = useQuery({
    queryKey: ['dwg-drawing', selectedDrawingId],
    queryFn: () => fetchDrawing(selectedDrawingId!),
    // Always fetch the single drawing (not just while converting): the
    // /drawings LIST response never carries the resolved unit, so the
    // single-drawing fetch (which embeds latest_version.units) is the only
    // place the frontend learns the drawing's unit and can apply the
    // mm→m factor. The refetchInterval below stops polling once the status
    // is terminal, so a ready drawing is fetched exactly once.
    enabled: !!selectedDrawingId,
    refetchInterval: (q) => {
      const s = (q.state.data as { status?: string } | undefined)?.status;
      // Stop polling once the backend has reached a terminal state.
      // `needs_conversion` is terminal: nothing on the server will move it
      // until the user installs the converter and re-uploads.
      if (s === 'ready' || s === 'error' || s === 'empty' || s === 'needs_conversion') return false;
      return 3500;
    },
    // Keep polling even when the tab is backgrounded so a long DWG/IFC
    // conversion that completes while the user is on another tab is reflected
    // the moment they return, instead of staying pinned on "Converting your
    // drawing…" until a manual reload.
    refetchIntervalInBackground: true,
    refetchOnWindowFocus: true,
    staleTime: 0,
    gcTime: 0,
  });

  // Raw DXF unit → real metres factor. Combined with ``drawingScale`` (paper
  // ratio) it produces ``effectiveScale``, the single number every
  // measurement multiplies by. Without it mm-unit files read as "12 000 m
  // walls".
  //
  // Unit resolution order:
  //   1. The single-drawing fetch (``liveDrawing.latest_version.units``) -
  //      the only response that carries the backend-resolved/backfilled unit
  //      (the /drawings LIST never serialises it).
  //   2. The cached list row (kept for the rare first-paint window before the
  //      single-drawing fetch resolves).
  //   3. Belt-and-suspenders: when the unit is still unknown/"unitless",
  //      guess from the drawing's own extent. A plan whose largest extent is
  //      >= 1000 raw units is almost certainly authored in millimetres (the
  //      same heuristic the backend uses), so fall back to the mm factor.
  const knownUnits =
    liveDrawing?.latest_version?.units ??
    selectedDrawingFromList?.units ??
    null;
  const linkSystem = linkUnitSystem(projectUnitSystem(activeProject), knownUnits, q.system);
  /** Largest extent of the loaded entities, in raw drawing units. Used only
   *  for the units guess; ``0`` while entities are still loading. */
  const entitiesMaxDim = useMemo(() => {
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    const expand = (x: number, y: number): void => {
      if (x < minX) minX = x;
      if (y < minY) minY = y;
      if (x > maxX) maxX = x;
      if (y > maxY) maxY = y;
    };
    for (const e of entities) {
      if (e.start) expand(e.start.x, e.start.y);
      if (e.end) expand(e.end.x, e.end.y);
      if (e.vertices) {
        for (const v of e.vertices) expand(v.x, v.y);
      }
      if (e.start && typeof e.radius === 'number') {
        expand(e.start.x - e.radius, e.start.y - e.radius);
        expand(e.start.x + e.radius, e.start.y + e.radius);
      }
    }
    if (!Number.isFinite(minX) || !Number.isFinite(maxX)) return 0;
    return Math.max(maxX - minX, maxY - minY);
  }, [entities]);
  const unitFactor = useMemo(() => {
    const normalised = (knownUnits ?? '').toLowerCase();
    // Honour an explicitly known unit (do NOT override the user's data).
    if (normalised && normalised !== 'unitless') {
      return unitFactorToMetres(knownUnits);
    }
    // Unknown unit → extents-based guess (mm for large drawings).
    if (entitiesMaxDim >= 1000) return 0.001;
    return unitFactorToMetres(knownUnits);
  }, [knownUnits, entitiesMaxDim]);
  const effectiveScale = drawingScale * unitFactor;
  // What the chat shows on this drawing: proposals waiting for a decision and the objects an answer names.
  const allChatGhosts = useDocumentPreviewShapes(null, 'dwg_world');
  const chatGhosts = useMemo(
    () => allChatGhosts.filter((g) => !g.documentId || g.documentId === selectedDrawingId),
    [allChatGhosts, selectedDrawingId],
  );
  const focusedGhost = useDocumentChatStore((s) => s.focusedPreview);
  const chatHighlight = useDocumentChatStore((s) => s.highlightEntities);
  const chatHighlightIds = useMemo(
    () => (chatHighlight && chatHighlight.drawingId === selectedDrawingId ? new Set(chatHighlight.ids) : undefined),
    [chatHighlight, selectedDrawingId],
  );
  /** Width and height of the placed geometry in metres at the current scale,
   *  so a wrong declared unit (a 14 cm "floor plan") is visible, not silent. */
  const drawingSpanMetres = useMemo(() => {
    const placed = entities.filter((e) => !e.block);
    if (placed.length === 0) return null;
    const ext = computeExtents(placed);
    return { w: (ext.maxX - ext.minX) * effectiveScale, h: (ext.maxY - ext.minY) * effectiveScale };
  }, [entities, effectiveScale]);
  /** Effective backend status. A terminal status (ready/error/empty) from
   *  EITHER the live poll or the cached drawings list wins, so a stale
   *  "processing" left over in one source after the other has already reached
   *  "ready" can no longer pin the conversion card open until a manual reload.
   *  Otherwise prefer the live-poll value, then the list value, so we don't
   *  briefly drop back into "loading…" between first paint and first poll. */
  const _listStatus = selectedDrawingFromList?.status;
  const _pollStatus = liveDrawing?.status;
  // `needs_conversion` is terminal too: a .dwg with no entities and no
  // converter on the server will never transition on its own, so it must win
  // over a stale `processing`/`uploaded` and surface the convert CTA instead
  // of pinning the spinner open.
  const _isTerminalStatus = (s: string | null | undefined) =>
    s === 'ready' || s === 'error' || s === 'empty' || s === 'needs_conversion';
  const drawingStatus =
    (_isTerminalStatus(_listStatus) ? _listStatus : undefined) ??
    (_isTerminalStatus(_pollStatus) ? _pollStatus : undefined) ??
    _pollStatus ??
    _listStatus ??
    null;
  const isConverting =
    !!selectedDrawingId &&
    (drawingStatus === 'processing' || drawingStatus === 'uploaded');
  // When the server began converting; the row's creation time is the honest fallback.
  const dwgConversionStartedAt = (() => {
    const iso = (selectedDrawingFromList?.metadata?.conversion_started_at as string | undefined) || selectedDrawingFromList?.created_at;
    const ms = iso ? Date.parse(iso) : NaN;
    return Number.isFinite(ms) ? ms : Date.now();
  })();
  const isNeedsConversion = drawingStatus === 'needs_conversion';
  const isErrorStatus = drawingStatus === 'error';
  const isEmptyStatus = drawingStatus === 'empty';
  const drawingErrorMessage =
    liveDrawing?.error_message ?? selectedDrawingFromList?.error_message ?? null;
  const drawingErrorCode =
    liveDrawing?.metadata?.error_code ?? selectedDrawingFromList?.metadata?.error_code ?? null;
  const drawingConverterError =
    liveDrawing?.metadata?.converter_error ?? selectedDrawingFromList?.metadata?.converter_error ?? null;
  /** External references the converted drawing could not resolve. */
  const unresolvedXrefs = liveDrawing?.latest_version?.metadata?.xrefs ?? [];

  // When the backend finishes conversion, invalidate the entities and
  // drawings list queries so the canvas renders the freshly-parsed
  // entities without waiting for the next stale-time cycle.
  useEffect(() => {
    if (drawingStatus === 'ready' && selectedDrawingId) {
      queryClient.invalidateQueries({ queryKey: ['dwg-entities', selectedDrawingId] });
      queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
    }
  }, [drawingStatus, selectedDrawingId, projectId, queryClient]);

  /**
   * Offline-readiness probe (R3 #9). 60 s staleTime - the binary either
   * is or isn't on disk; polling would only add noise. Retry once on
   * network error, then fall through to the yellow "install converter"
   * state which is still a correct user signal.
   */
  const { data: offlineReadiness, isLoading: loadingOfflineReadiness } = useQuery({
    queryKey: ['dwg-offline-readiness'],
    queryFn: fetchOfflineReadiness,
    staleTime: 60_000,
    retry: 1,
  });

  // Auto-install the DWG converter in the background the moment the user
  // picks a .dwg file and the local converter is missing - no click. DXF
  // files parse without a converter, so this is scoped to .dwg only. The
  // notice + progress render inline in the upload modal below; the manual
  // "Install converter" CTA stays as a fallback only.
  const uploadNeedsDwgConverter =
    !!uploadFile &&
    uploadFile.name.toLowerCase().endsWith('.dwg') &&
    !!offlineReadiness &&
    !offlineReadiness.converter_available;
  const dwgAutoInstall = useAutoInstallConverter(
    uploadNeedsDwgConverter ? 'dwg' : null,
    uploadNeedsDwgConverter,
  );

  /** Strip the deep-link params off the URL after one shot so a refresh
   *  doesn't re-trigger selection / import. */
  const clearDeepLinkParams = useCallback(() => {
    const next = new URLSearchParams(searchParams);
    next.delete('drawingId');
    next.delete('docId');
    next.delete('docName');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  /* ── On-demand import from a Documents / File Manager deep-link ───────────
   * The Documents page links here as ?docId=<uuid>&docName=<name> for a CAD
   * file that lives only as a Document. Such a file has no drawing to render,
   * so the viewer used to sit blank. We create (or reuse) a drawing from the
   * document via POST /drawings/from-document/ - idempotent server-side - and
   * select the result. Mirrors the BIM page's graceful fallback: on failure
   * we open the upload panel rather than leaving the user on a blank page. */
  const importFromDocumentMutation = useMutation({
    mutationFn: (docId: string) => importDrawingFromDocument(docId, deepLinkDocName ?? undefined),
    onSuccess: (drawing) => {
      queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
      setImportingDocId(null);
      handleSelectDrawing(drawing.id);
      clearDeepLinkParams();
    },
    onError: (err: Error) => {
      setImportingDocId(null);
      // Graceful fallback (BIM-page pattern): surface the reason and open the
      // upload panel pre-filled with the document name so the user can still
      // get the file into the viewer - never a silent blank page.
      addToast({
        type: 'error',
        title: t('dwg_takeoff.import_doc_failed', {
          defaultValue: 'Could not open this document in DWG Takeoff',
        }),
        message: err.message || undefined,
      });
      if (deepLinkDocName) setUploadName(decodeURIComponent(deepLinkDocName).replace(/\.[^.]+$/, ''));
      setShowUpload(true);
      clearDeepLinkParams();
    },
  });

  // Toolbar "Upload new revision": append a new parsed version to the CURRENT
  // drawing (distinct from the new-drawing upload, which creates a fresh
  // drawing). Refresh the version list so the revision-compare drawer sees it,
  // and the drawings list so the existing status poll refreshes the viewer once
  // the new revision finishes parsing.
  const revisionUploadMutation = useMutation({
    mutationFn: ({ drawingId, file }: { drawingId: string; file: File }) =>
      uploadDrawingRevision(drawingId, file),
    onSuccess: (drawing) => {
      queryClient.invalidateQueries({ queryKey: ['dwg-versions', drawing.id] });
      queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.revision_uploaded', { defaultValue: 'New revision uploaded' }),
        message: t('dwg_takeoff.revision_uploaded_hint', {
          defaultValue: 'It is being processed. Open Compare to diff it against the previous revision.',
        }),
      });
    },
    onError: (err: Error) => {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.revision_upload_failed', {
          defaultValue: 'Could not upload the revision',
        }),
        message: err.message || undefined,
      });
    },
  });

  // Deep-link: auto-select drawing when ?drawingId= / ?docName= is in URL, or
  // import on demand when ?docId= points at a document with no drawing yet.
  useEffect(() => {
    let target: typeof drawings[number] | undefined;

    // 1. Try matching by exact drawing ID.
    if (deepLinkDrawingId) {
      target = drawings.find((d) => d.id === deepLinkDrawingId);
    }

    // 2. Fallback: match by document name from the Documents page (?docName=).
    //    Covers the case where the file was uploaded through the takeoff
    //    module (so a drawing with the same name already exists).
    if (!target && deepLinkDocName) {
      const docNameLower = decodeURIComponent(deepLinkDocName).toLowerCase();
      const docNameNoExt = docNameLower.replace(/\.[^.]+$/, '');
      target = drawings.find(
        (d) =>
          d.name.toLowerCase() === docNameLower ||
          d.name.toLowerCase() === docNameNoExt ||
          d.filename?.toLowerCase() === docNameLower,
      );
    }

    if (target) {
      if (selectedDrawingId !== target.id) {
        handleSelectDrawing(target.id);
        clearDeepLinkParams();
      }
      return;
    }

    // 3. No existing drawing matched. Materialise one on demand from the
    //    source document. We import when either:
    //      - ?docId= is present (the canonical Documents / File Manager
    //        link), or
    //      - ?drawingId= is present but matched nothing AND there's no
    //        ?docId=. The Files page historically passed a Document id as
    //        ?drawingId= (the blank-page bug), and stale bookmarks may
    //        still carry it - treating it as a document id recovers them.
    //    The backend is idempotent (returns the existing drawing if the
    //    document already has one) and 404s a truly bogus id, where the
    //    mutation's onError opens the upload panel instead of staying
    //    blank. Wait for the drawings list to load first so we don't fire
    //    an import for an id that simply hadn't arrived in the list yet.
    const importCandidateId =
      deepLinkDocId || (deepLinkDrawingId && !deepLinkDocName ? deepLinkDrawingId : null);
    if (
      importCandidateId &&
      !loadingDrawings &&
      importedDocRef.current !== importCandidateId &&
      !importFromDocumentMutation.isPending
    ) {
      importedDocRef.current = importCandidateId;
      setImportingDocId(importCandidateId);
      importFromDocumentMutation.mutate(importCandidateId);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deepLinkDrawingId, deepLinkDocId, deepLinkDocName, drawings, loadingDrawings]);

  // Layout support. What the reader picked in the sheet strip, which is not
  // the same thing as which sheet is on screen: see `selectedLayout` below.
  const [pickedLayout, setPickedLayout] = useState<string | null>(null);

  // Unique layout names from entities, model space first.
  const layouts = useMemo(() => layoutNames(entities), [entities]);

  /**
   * The sheet on screen. Derived during render, not latched by an effect.
   *
   * An effect runs after commit, so latching "no pick yet -> first sheet" left
   * the first painted frame of every drawing showing whatever the un-picked
   * state rendered as - and that was the union of every sheet, model space and
   * paper space fitted into one box. Deriving it means there is no frame in
   * which no sheet is chosen.
   */
  const selectedLayout = useMemo(
    () => effectiveLayout(layouts, pickedLayout),
    [layouts, pickedLayout],
  );

  /**
   * Load the persisted two-click calibration whenever the drawing or
   * layout changes. The key combines projectId + filename + layout so
   * multi-layout files keep a scale per sheet - the same floor plan
   * can appear at 1:50 on one sheet and 1:100 on another.
   */
  useEffect(() => {
    if (!selectedDrawingId) {
      setCalibration(null);
      return;
    }
    const d = drawings.find((x) => x.id === selectedDrawingId);
    if (!d) {
      setCalibration(null);
      return;
    }
    const k = calibrationKey(projectId, d.filename, selectedLayout);
    setCalibration(loadCalibration(k));
  }, [selectedDrawingId, selectedLayout, drawings, projectId]);

  // Abort an in-flight two-click calibration when the user switches tool
  // away from "calibrate" - prevents a stranded Point A from leaking
  // into a subsequent calibration.
  useEffect(() => {
    if (activeTool !== 'calibrate' && calibStep > 0 && calibStep < 3) {
      setCalibStep(0);
      setCalibPointA(null);
      setCalibPointB(null);
    }
  }, [activeTool, calibStep]);

  // Open step 1 as soon as the user picks the tool.
  useEffect(() => {
    if (activeTool === 'calibrate' && calibStep === 0) {
      setCalibStep(1);
      setCalibPointA(null);
      setCalibPointB(null);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTool]);

  /** Step machine driver - receives world-space clicks from DxfViewer. */
  const handleCalibrationPoint = useCallback(
    (pt: { x: number; y: number }) => {
      if (calibStep === 1) {
        setCalibPointA(pt);
        setCalibStep(2);
      } else if (calibStep === 2) {
        setCalibPointB(pt);
        setCalibStep(3);
      }
    },
    [calibStep],
  );

  /** Confirm handler from the dialog: derive scale, persist, reset. */
  const handleCalibrationConfirm = useCallback(
    (realLength: number, unit: CalibrationUnit) => {
      if (!calibPointA || !calibPointB || !selectedDrawingId) {
        setCalibStep(0);
        return;
      }
      const d = drawings.find((x) => x.id === selectedDrawingId);
      if (!d) {
        setCalibStep(0);
        return;
      }
      try {
        const { unitsPerPixel } = deriveCalibration(
          [calibPointA.x, calibPointA.y],
          [calibPointB.x, calibPointB.y],
          realLength,
          unit,
        );
        const state: CalibrationState = {
          unitsPerPixel,
          unit,
          calibratedAt: Date.now(),
          pointA: [calibPointA.x, calibPointA.y],
          pointB: [calibPointB.x, calibPointB.y],
        };
        const k = calibrationKey(projectId, d.filename, selectedLayout);
        saveCalibration(k, state);
        setCalibration(state);
        addToast({
          type: 'success',
          title: t('dwg_takeoff.cal_success', {
            defaultValue: 'Scale calibrated',
          }) as string,
        });
      } catch {
        addToast({
          type: 'error',
          title: t('dwg_takeoff.cal_error_generic', {
            defaultValue: 'Calibration failed - try clicking two distinct points.',
          }) as string,
        });
      }
      setCalibStep(0);
      setCalibPointA(null);
      setCalibPointB(null);
      setActiveTool('select');
    },
    [
      calibPointA,
      calibPointB,
      selectedDrawingId,
      drawings,
      projectId,
      selectedLayout,
      addToast,
      t,
    ],
  );

  /** Cancel handler - drops any captured points and closes the dialog. */
  const handleCalibrationCancel = useCallback(() => {
    setCalibStep(0);
    setCalibPointA(null);
    setCalibPointB(null);
    // Fall back to the select tool so a stray click doesn't immediately
    // re-open step 1 (which would surprise the user).
    setActiveTool('select');
  }, []);

  /**
   * Area-cache entities at load time so the ranked hit-test (RFC 11 §4.1) can
   * score candidates in O(1) per entity without recomputing the polygon
   * area on every click. The cached ``_area`` field is an internal,
   * non-API detail - consumed only by ``DxfViewer``'s ``collectHitCandidates``.
   */
  const annotatedEntities = useMemo<DxfEntity[]>(() => {
    if (entities.length === 0) return entities;
    return entities.map((e) => {
      if (e.type === 'LWPOLYLINE' && e.closed && e.vertices && e.vertices.length >= 3) {
        return { ...e, _area: calculateArea(e.vertices) } as DxfEntity & { _area: number };
      }
      return e;
    });
  }, [entities]);

  // Block definitions, grouped off the flat wire list before any layout
  // filtering. Their members carry `block` instead of `layout`, so they belong
  // to no sheet and every sheet at once - whichever one places them.
  const blockDefs = useMemo(() => groupBlockDefinitions(entities), [entities]);

  // The scene: one sheet's entities, minus the definition members that are
  // drawn only through the INSERTs placing them. `sceneEntities` keeps the
  // union for a drawing that has no sheets at all, which is the one case where
  // the union is the right answer.
  const filteredEntities = useMemo(
    () => sceneEntities(annotatedEntities, layouts, pickedLayout),
    [annotatedEntities, layouts, pickedLayout],
  );

  // Block content as drawn: every INSERT on every sheet, placed in the world.
  // A survey's trees, walls and property lines often live only inside blocks,
  // so layer rows, sheet counts and quantities read these copies, not the
  // definitions, which are counted once however often they are placed.
  const placedAll = useMemo(
    () => (blockDefs.size > 0 ? expandBlockReferences(annotatedEntities, blockDefs) : []),
    [annotatedEntities, blockDefs],
  );
  const drawnEntities = useMemo(
    () => annotatedEntities.filter((e) => !e.block).concat(placedAll),
    [annotatedEntities, placedAll],
  );
  // This sheet's entities plus the block geometry placed on it: what the
  // summary and auto-quantify measure.
  const quantifiedEntities = useMemo(
    () => (placedAll.length > 0 ? filteredEntities.concat(sceneEntities(placedAll, layouts, pickedLayout)) : filteredEntities),
    [filteredEntities, placedAll, layouts, pickedLayout],
  );

  // Per-layout entity counts for the SheetStrip. Memoised so a hover on
  // the strip doesn't re-walk the entity list.
  const entityCountByLayout = useMemo(() => {
    const out: Record<string, number> = {};
    for (const e of drawnEntities) {
      const key = e.layout ?? '__default__';
      out[key] = (out[key] ?? 0) + 1;
    }
    return out;
  }, [drawnEntities]);

  // Layers present in THIS (possibly server-filtered) fetch + the virtual
  // USER_MARKUP layer so it gets a LayerPanel row once users start drawing.
  // Read from every sheet, not the picked one: seeding the roster from one
  // sheet's 1-2 layers would make the server filter the whole drawing to them.
  const fetchedLayers = useMemo(
    () => extractLayers(drawnEntities, annotations),
    [drawnEntities, annotations],
  );

  // Merge the layers from the latest fetch into the persistent full roster.
  // Because the entity fetch is filtered by `visibleLayers`, hidden layers
  // are absent from `fetchedLayers` - the union preserves their rows so the
  // user can re-enable them. Entity counts/colours are refreshed from the
  // most recent fetch that included the layer.
  useEffect(() => {
    if (fetchedLayers.length === 0) return;
    setAllLayers((prev) => {
      const byName = new Map(prev.map((l) => [l.name, l]));
      for (const l of fetchedLayers) byName.set(l.name, l);
      const merged = Array.from(byName.values()).sort((a, b) =>
        compareNames(a.name, b.name),
      );
      // Skip the state write when nothing changed to avoid a render loop.
      if (
        merged.length === prev.length &&
        merged.every(
          (l, i) =>
            prev[i]?.name === l.name && prev[i]?.entity_count === l.entity_count,
        )
      ) {
        return prev;
      }
      return merged;
    });
  }, [fetchedLayers]);

  // Full, toggle-able layer roster shown in the LayerPanel and used by the
  // summary/canvas. Falls back to the current fetch before the roster has
  // been seeded on first paint.
  const layers = allLayers.length > 0 ? allLayers : fetchedLayers;

  /**
   * Annotations filtered by the virtual layer toggle. If the annotation
   * carries a `layer_name` and that layer is hidden, drop it from the
   * viewer. Falls back to USER_MARKUP for legacy records without the
   * field (migration default already covers future rows).
   */
  const visibleAnnotations = useMemo(() => {
    if (annotations.length === 0) return annotations;
    return annotations.filter((ann) => {
      const name = ann.layer_name || USER_MARKUP_LAYER;
      // Until the layers are seeded for this drawing - show everything.
      if (layersSeededFor !== selectedDrawingId) return true;
      return visibleLayers.has(name);
    });
  }, [annotations, visibleLayers, layersSeededFor, selectedDrawingId]);

  // What the canvas shows: the seeded set, or every fetched layer until this
  // drawing is seeded, so a reopen never paints with another drawing's set.
  const canvasVisibleLayers = useMemo(
    () => (layersSeededFor === selectedDrawingId ? visibleLayers : new Set(fetchedLayers.map((l) => l.name))),
    [layersSeededFor, selectedDrawingId, visibleLayers, fetchedLayers],
  );

  // Seed visible layers from the full roster the FIRST time it is known for
  // the current drawing. A per-drawing latch (not a `visibleLayers.size === 0`
  // check) so that a deliberate "Hide All" - which also empties the set - is
  // never silently undone by this effect on the next render.
  const seededLayersForDrawingRef = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedDrawingId) return;
    if (seededLayersForDrawingRef.current === selectedDrawingId) return;
    const seed = seedVisibleLayerNames(
      { settled: entitiesLoaded && !entitiesFetching, drawingEntities: entities.length },
      layers,
      fetchedLayers,
    );
    if (!seed) return;
    seededLayersForDrawingRef.current = selectedDrawingId;
    setVisibleLayers(seed);
    setLayersSeededFor(selectedDrawingId);
  }, [layers, fetchedLayers, entitiesLoaded, entitiesFetching, entities.length, selectedDrawingId]);

  // A mark added from outside the canvas tools (an accepted chat drawing) sits on a virtual layer
  // the seeded set may not know; show its layer, as the canvas does for a hand-drawn one.
  const knownMarksRef = useRef<{ drawing: string; ids: Set<string> } | null>(null);
  useEffect(() => {
    if (!selectedDrawingId || layersSeededFor !== selectedDrawingId) return;
    const known = knownMarksRef.current?.drawing === selectedDrawingId ? knownMarksRef.current.ids : null;
    knownMarksRef.current = { drawing: selectedDrawingId, ids: new Set(annotations.map((a) => a.id)) };
    if (!known) return;
    const added = layersOfNewMarks(known, annotations);
    if (added.length) setVisibleLayers((prev) => (added.every((l) => prev.has(l)) ? prev : new Set([...prev, ...added])));
  }, [annotations, layersSeededFor, selectedDrawingId]);

  // Initialize visible entity names when entities/layout change
  useEffect(() => {
    if (filteredEntities.length > 0) {
      const names = new Set<string>();
      for (const e of filteredEntities) {
        names.add(entityDisplayName(e));
      }
      setVisibleNames(names);
    }
  }, [filteredEntities]);

  // Mutations (upload itself is now dispatched via useDwgUploadStore so
  // it survives navigation - see the subscription above).
  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteDrawing(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
      if (selectedDrawingId === confirmDeleteId) setSelectedDrawingId(null);
      setConfirmDeleteId(null);
      addToast({ type: 'success', title: t('dwg_takeoff.deleted', 'Drawing deleted') });
    },
  });

  /** When true, the next successful create/delete is a replay from an
   *  undo/redo operation and should NOT push a new entry onto the
   *  stack. Uses a ref so the flag survives across re-renders without
   *  triggering re-renders itself. */
  const skipUndoRef = useRef(false);

  const createAnnotationMutation = useMutation({
    mutationFn: (data: CreateAnnotationPayload) => createAnnotation(data),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ['dwg-annotations', selectedDrawingId] });
      // Feed the unified Markups hub so the new annotation shows up there
      // without a manual reload (Option B aggregator).
      queryClient.invalidateQueries({ queryKey: ['unified-markups'] });
      // Q1 UX #2: push a "create" entry so Ctrl+Z can delete the just-
      // persisted annotation. ``skipUndoRef`` suppresses this during
      // replay paths to avoid doubling up entries during redo.
      if (skipUndoRef.current) {
        skipUndoRef.current = false;
        return;
      }
      setUndoState((prev) =>
        pushUndo(prev, {
          kind: 'create',
          id: created.id,
          snapshot: snapshotFrom(created),
        }),
      );
    },
    onError: (err: Error) => {
      skipUndoRef.current = false;
      // Surface the failure - silent 500s previously left users thinking
      // nothing happened.
      addToast({
        type: 'error',
        title: t('dwg_takeoff.annotation_failed', {
          defaultValue: 'Annotation could not be saved',
        }),
        message: err.message || String(err),
      });
    },
  });

  // Writing the scale needs the module's editor-level write permission
  // (the PATCH route checks dwg_takeoff.create). A viewer keeps the scale in
  // local state and still measures with it; the effect below fires on every
  // drawing selection, so without this gate simply opening a drawing as a
  // viewer sent a refused PATCH.
  const canPersistScale = useHasPermission('dwg_takeoff.create');
  const uploadReason = usePermissionReason('dwg_takeoff.create');
  const canDelete = useHasPermission('dwg_takeoff.delete');

  // Persist drawing scale + mode to the backend so a page reload on another
  // device restores exactly what the estimator picked. Kept separate from
  // the localStorage sync above so an offline user still gets instant UI
  // feedback - the backend call fires when the network comes back.
  const updateScaleMutation = useMutation({
    mutationFn: (data: { drawingId: string; denom: number; mode: DwgScaleMode }) =>
      updateDrawingScale(data.drawingId, {
        scale_denominator: data.denom,
        scale_mode: data.mode,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['dwg-drawings'] });
    },
  });

  // Debounce backend sync so the user can type "1:50" one character at a time
  // without firing four PATCH requests.
  useEffect(() => {
    if (!selectedDrawingId || !canPersistScale) return;
    const handle = window.setTimeout(() => {
      updateScaleMutation.mutate({
        drawingId: selectedDrawingId,
        denom: drawingScale,
        mode: scaleMode,
      });
    }, 600);
    return () => window.clearTimeout(handle);
    // intentionally excludes updateScaleMutation from deps - it's a stable ref
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedDrawingId, drawingScale, scaleMode, canPersistScale]);

  // When the drawings list refreshes, hydrate local scale state from the
  // server-persisted fields (falling back to localStorage / defaults).
  useEffect(() => {
    if (!selectedDrawingId) return;
    const d = drawings.find((x) => x.id === selectedDrawingId);
    if (!d) return;
    if (typeof d.scale_denominator === 'number' && d.scale_denominator > 0) {
      setDrawingScale(d.scale_denominator);
    }
    if (d.scale_mode === 'preset' || d.scale_mode === 'calibrated' || d.scale_mode === 'per_annotation') {
      setScaleMode(d.scale_mode);
    }
  }, [selectedDrawingId, drawings]);

  const handleStartCalibration = useCallback(() => {
    setIsCalibrating(true);
    setCalibrationPixels(null);
    // Switch to the distance tool so the canvas captures two-point clicks
    // using the existing well-tested code path; `handleAnnotationCreated`
    // intercepts the resulting measurement below.
    setActiveTool('distance');
    addToast({
      type: 'info',
      title: t('dwg_takeoff.scale_calibrate_started_title', { defaultValue: 'Calibration armed' }),
      message: t('dwg_takeoff.scale_calibrate_started_msg', {
        defaultValue: 'Click two points on the drawing whose real-world distance you know.',
      }),
    });
  }, [addToast, t]);

  const handleCancelCalibration = useCallback(() => {
    setIsCalibrating(false);
    setActiveTool('select');
  }, []);

  const deleteAnnotationMutation = useMutation<
    void,
    Error,
    { id: string; snapshotForUndo?: ReturnType<typeof snapshotFrom> | null }
  >({
    mutationFn: ({ id }) => deleteAnnotation(id),
    onSuccess: (_res, vars) => {
      // A linked mark takes its share out of the bill.
      queryClient.invalidateQueries({ queryKey: ['boq'] });
      queryClient.invalidateQueries({ queryKey: ['dwg-annotations', selectedDrawingId] });
      queryClient.invalidateQueries({ queryKey: ['unified-markups'] });
      setSelectedAnnotationId(null);
      if (skipUndoRef.current) {
        skipUndoRef.current = false;
        return;
      }
      if (vars.snapshotForUndo) {
        setUndoState((prev) =>
          pushUndo(prev, { kind: 'delete', snapshot: vars.snapshotForUndo! }),
        );
      }
    },
    onError: () => {
      skipUndoRef.current = false;
    },
  });

  /* ── Q1 UX #2: Undo / redo handlers ────────────────────────────────
   *
   * Executes the inverse mutation for the entry. All backend calls are
   * wrapped in skipUndoRef guards so the reducer's bookkeeping stays
   * consistent (the entry was moved to the redo/undo stack synchronously
   * - the mutation's onSuccess should NOT push a fresh entry on top). */
  const replayUndo = useCallback(
    (entry: UndoEntry) => {
      if (!selectedDrawingId) return;
      const drawing = drawings.find((d) => d.id === selectedDrawingId);
      const effectiveProjectId = drawing?.project_id || projectId;

      switch (entry.kind) {
        case 'create': {
          // Inverse of create → delete.
          skipUndoRef.current = true;
          deleteAnnotationMutation.mutate({ id: entry.id });
          break;
        }
        case 'delete': {
          if (!effectiveProjectId) return;
          const s = entry.snapshot;
          skipUndoRef.current = true;
          createAnnotationMutation.mutate({
            project_id: effectiveProjectId,
            drawing_id: selectedDrawingId,
            annotation_type: s.annotation_type,
            geometry: { points: s.points },
            text: s.text ?? undefined,
            color: s.color,
            thickness: s.thickness ?? 2,
            line_width: s.line_width ?? 2,
            layer_name: s.layer_name ?? undefined,
            measurement_value: s.measurement_value ?? undefined,
            measurement_unit: s.measurement_unit ?? undefined,
            scale_override: s.scale_override ?? null,
            metadata: s.metadata,
          });
          break;
        }
        case 'edit': {
          // Edits are not yet wired to the page-level stack; no-op.
          break;
        }
      }
    },
    [
      selectedDrawingId,
      drawings,
      projectId,
      createAnnotationMutation,
      deleteAnnotationMutation,
    ],
  );

  const replayRedo = useCallback(
    (entry: UndoEntry) => {
      if (!selectedDrawingId) return;
      const drawing = drawings.find((d) => d.id === selectedDrawingId);
      const effectiveProjectId = drawing?.project_id || projectId;

      switch (entry.kind) {
        case 'create': {
          // Redo of a create → re-create from the captured snapshot.
          if (!effectiveProjectId) return;
          const s = entry.snapshot;
          skipUndoRef.current = true;
          createAnnotationMutation.mutate({
            project_id: effectiveProjectId,
            drawing_id: selectedDrawingId,
            annotation_type: s.annotation_type,
            geometry: { points: s.points },
            text: s.text ?? undefined,
            color: s.color,
            thickness: s.thickness ?? 2,
            line_width: s.line_width ?? 2,
            layer_name: s.layer_name ?? undefined,
            measurement_value: s.measurement_value ?? undefined,
            measurement_unit: s.measurement_unit ?? undefined,
            scale_override: s.scale_override ?? null,
            metadata: s.metadata,
          });
          break;
        }
        case 'delete': {
          // Redo of a delete → delete again (id may no longer exist if
          // the undone create produced a new id; best-effort).
          skipUndoRef.current = true;
          deleteAnnotationMutation.mutate({ id: entry.snapshot.id });
          break;
        }
        case 'edit': {
          break;
        }
      }
    },
    [
      selectedDrawingId,
      drawings,
      projectId,
      createAnnotationMutation,
      deleteAnnotationMutation,
    ],
  );

  const handleUndo = useCallback(() => {
    setUndoState((prev) => {
      const { state: next, entry } = popUndo(prev);
      if (entry) replayUndo(entry);
      return next;
    });
  }, [replayUndo]);

  const handleRedo = useCallback(() => {
    setUndoState((prev) => {
      const { state: next, entry } = popRedo(prev);
      if (entry) replayRedo(entry);
      return next;
    });
  }, [replayRedo]);

  // Handlers
  const handleToggleLayer = useCallback((name: string) => {
    setVisibleLayers((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);

  const handleShowAllLayers = useCallback(() => {
    setVisibleLayers(new Set(layers.map((l) => l.name)));
  }, [layers]);

  const handleHideAllLayers = useCallback(() => {
    setVisibleLayers(new Set());
  }, []);

  // Entity name filter handlers
  const handleToggleName = useCallback((name: string) => {
    setVisibleNames((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);

  const handleShowAllNames = useCallback(() => {
    const names = new Set<string>();
    for (const e of filteredEntities) {
      names.add(entityDisplayName(e));
    }
    setVisibleNames(names);
  }, [filteredEntities]);

  const handleHideAllNames = useCallback(() => {
    setVisibleNames(new Set());
  }, []);

  // Entities filtered by both layer AND name visibility
  // Chat area selection: the person drags a rectangle or a loop on the drawing and the chat answers about that part.
  const chatRegionArmed = useChatRegionStore((st) => st.armed);
  const chatRegionHost = storeRegionHost;
  const chatRegion = useChatRegionStore((st) => st.region);
  const chatRegionOutline = useMemo(
    () => regionOutlineOn(chatRegion, { kind: 'dwg', docId: selectedDrawingId }),
    [chatRegion, selectedDrawingId],
  );
  const cancelChatRegion = useCallback(() => useChatRegionStore.getState().cancel(), []);
  // A region belongs to one drawing and one of its layouts.
  useEffect(() => {
    const st = useChatRegionStore.getState();
    if (st.region?.kind === 'dwg' || st.armed) st.clear();
  }, [selectedDrawingId, selectedLayout]);

  const viewerEntities = useMemo(() => {
    // If all names are visible (or no names extracted yet), skip the name check
    const allNames = new Set<string>();
    for (const e of filteredEntities) {
      allNames.add(entityDisplayName(e));
    }
    const nameFilterActive = visibleNames.size < allNames.size;

    if (!nameFilterActive) return filteredEntities;
    return filteredEntities.filter((e) => visibleNames.has(entityDisplayName(e)));
  }, [filteredEntities, visibleNames]);

  const finishChatRegion = useCallback(
    (world: { x: number; y: number }[], mode: RegionMode) => {
      if (!selectedDrawingId) return;
      const outline = outlineOf(world, mode);
      // World Y points up, so the box is the min/max of the converted points.
      const bbox = bboxOf(outline);
      const count = countEntitiesInRegion(viewerEntities, visibleLayers, hiddenEntityIds, outline);
      const area = formatDisplayQuantity(polygonArea(outline) * effectiveScale * effectiveScale, 'm2', measurementSystem);
      const round = (n: number) => Math.round(n * 1000) / 1000;
      useChatRegionStore.getState().setRegion(
        {
          kind: 'dwg',
          doc_id: selectedDrawingId,
          space: 'dwg_world',
          bbox: bbox.map(round) as [number, number, number, number],
          ...(mode === 'lasso' ? { polygon: decimatePolygon(outline).map((p) => ({ x: round(p.x), y: round(p.y) })) } : {}),
        },
        t('chat.region.chip_dwg', {
          defaultValue: '{{count}} objects · {{area}}',
          count,
          area,
        }),
      );
    },
    [selectedDrawingId, viewerEntities, visibleLayers, hiddenEntityIds, effectiveScale, measurementSystem, t],
  );

  /* ── Find text on drawing ───────────────────────────────────────────
   * Parity with the PDF takeoff "find on sheet". Searches the TEXT/MTEXT
   * entities currently rendered (visible layers only, so highlights match
   * what's on screen), highlights every hit, and pans/zooms to the active
   * one. MTEXT is normalised to TEXT by the backend, so both are covered. */
  const [findOpen, setFindOpen] = useState(false);
  const [findQuery, setFindQuery] = useState('');
  const [activeMatchIdx, setActiveMatchIdx] = useState(0);
  const [findFocusNonce, setFindFocusNonce] = useState(0);
  const findInputRef = useRef<HTMLInputElement>(null);
  const findOpenRef = useRef(false);
  findOpenRef.current = findOpen;

  const textMatches = useMemo<DwgTextMatch[]>(() => {
    if (!findOpen || !findQuery.trim()) return [];
    const searchable = viewerEntities.filter((e) => !e.block && visibleLayers.has(e.layer));
    // Text inside blocks (room tags, title blocks, dimension values) is found
    // where its INSERT or dimension places it, not at block-local coordinates.
    const placedText =
      blockDefs.size > 0 ? expandBlockReferences(searchable, blockDefs).filter((e) => e.type === 'TEXT') : [];
    return findTextMatches(placedText.length > 0 ? searchable.concat(placedText) : searchable, findQuery);
  }, [findOpen, findQuery, viewerEntities, visibleLayers, blockDefs]);

  // Reset to the first hit (and zoom to it) whenever the query changes.
  useEffect(() => {
    if (!findOpen) return;
    setActiveMatchIdx(0);
    if (textMatches.length > 0) setFindFocusNonce((n) => n + 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [findQuery, findOpen]);

  const gotoMatch = useCallback(
    (idx: number) => {
      const n = textMatches.length;
      if (n === 0) return;
      setActiveMatchIdx(((idx % n) + n) % n);
      setFindFocusNonce((x) => x + 1);
    },
    [textMatches.length],
  );
  const nextMatch = useCallback(() => gotoMatch(activeMatchIdx + 1), [gotoMatch, activeMatchIdx]);
  const prevMatch = useCallback(() => gotoMatch(activeMatchIdx - 1), [gotoMatch, activeMatchIdx]);

  const handleFindKeyDown = useCallback(
    (e: ReactKeyboardEvent<HTMLInputElement>) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        if (e.shiftKey) prevMatch();
        else nextMatch();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        setFindOpen(false);
        setFindQuery('');
      }
    },
    [prevMatch, nextMatch],
  );

  // Index used for display + the active highlight, clamped to the live set so a
  // shrinking result list never points past the end for a render.
  const safeMatchIdx = textMatches.length === 0 ? 0 : Math.min(activeMatchIdx, textMatches.length - 1);
  const activeMatch = textMatches[safeMatchIdx] ?? null;
  const searchBoxes = useMemo(() => textMatches.map((m) => m.box), [textMatches]);
  const findFocusTarget = useMemo(
    () => (activeMatch ? { box: activeMatch.box, nonce: findFocusNonce } : null),
    [activeMatch, findFocusNonce],
  );

  // Focus the input when the bar opens.
  useEffect(() => {
    if (!findOpen) return;
    const id = window.setTimeout(() => findInputRef.current?.focus(), 0);
    return () => window.clearTimeout(id);
  }, [findOpen]);

  const handleAnnotationCreated = useCallback(
    (ann: {
      type: DwgAnnotation['type'];
      points: { x: number; y: number }[];
      text?: string;
      color?: string;
      fontSize?: number;
      measurement_value?: number;
      measurement_unit?: string;
    }) => {
      if (!selectedDrawingId) return;

      // Calibration interception: if the user armed "Pick two points", the
      // first distance measurement they draw feeds the calibration widget
      // instead of becoming a persistent annotation.
      if (isCalibrating && ann.type === 'distance' && ann.points.length >= 2) {
        const a = ann.points[0]!;
        const b = ann.points[1]!;
        const pixels = Math.hypot(b.x - a.x, b.y - a.y);
        setCalibrationPixels(pixels);
        setIsCalibrating(false);
        setActiveTool('select');
        return;
      }

      // Pull project_id from the drawing itself - the global
      // ProjectContext store is only populated if the user opened a
      // project first, and deep-linking straight to /dwg-takeoff would
      // previously make the save silently no-op.
      const drawing = drawings.find((d) => d.id === selectedDrawingId);
      const effectiveProjectId = drawing?.project_id || projectId;
      if (!effectiveProjectId) {
        addToast({
          type: 'error',
          title: t('dwg_takeoff.annotation_failed', {
            defaultValue: 'Annotation could not be saved',
          }),
          message: t('dwg_takeoff.no_project_context', {
            defaultValue: 'No active project - open this drawing from its project first.',
          }),
        });
        return;
      }
      // Primitive tools (line/rectangle/circle/polyline/arrow/text_pin) get
      // stamped with the virtual USER_MARKUP layer so they can be grouped
      // and toggled as a single unit in the LayerPanel. The canvas
      // renderer looks at `thickness` for stroke width; we default to 2 px
      // so existing backend records (line_width=2) render identically.
      const isPrimitive =
        ann.type === 'line' ||
        ann.type === 'rectangle' ||
        ann.type === 'circle' ||
        ann.type === 'polyline' ||
        ann.type === 'arrow' ||
        ann.type === 'text_pin' ||
        ann.type === 'count';
      const layerName = isPrimitive ? USER_MARKUP_LAYER : 'ANNOTATIONS';
      // A freshly drawn markup must show up the instant it is placed. The
      // visible-layer set is seeded ONCE per drawing from the entity layers
      // present at load (see seededLayersForDrawingRef), so a virtual markup
      // layer (USER_MARKUP / ANNOTATIONS) that only comes into existence after
      // the user starts drawing is absent from that set - and
      // `visibleAnnotations` would filter the new mark straight back out,
      // leaving the user staring at a canvas where nothing appears. Add the
      // target layer to the visible set up front so the mark is never hidden
      // by its own brand-new layer.
      // Before the roster is seeded the set is empty and means "fetch every layer";
      // adding the markup layer then would filter the drawing down to it.
      if (seededLayersForDrawingRef.current === selectedDrawingId) {
        setVisibleLayers((prev) => (prev.has(layerName) ? prev : new Set(prev).add(layerName)));
      }
      createAnnotationMutation.mutate({
        project_id: effectiveProjectId,
        drawing_id: selectedDrawingId,
        annotation_type: ann.type,
        geometry: { points: ann.points },
        text: ann.text,
        color: ann.color ?? activeColor,
        thickness: 2,
        line_width: 2,
        layer_name: layerName,
        measurement_value: ann.measurement_value,
        measurement_unit: ann.measurement_unit,
        // Per-annotation scale override - carries the detail-view scale on
        // every annotation drawn while the user is in per_annotation mode,
        // so mixed-scale sheets compute quantities correctly at read time.
        scale_override: scaleMode === 'per_annotation' ? drawingScale : null,
        metadata: ann.fontSize ? { font_size: ann.fontSize } : undefined,
      });
    },
    [
      selectedDrawingId,
      projectId,
      drawings,
      activeColor,
      createAnnotationMutation,
      addToast,
      t,
      isCalibrating,
      scaleMode,
      drawingScale,
    ],
  );

  /**
   * Click handler. Shift+Click toggles the entity in/out of the selection;
   * a plain click replaces the selection with a one-item set. Clicking
   * empty space with no modifier clears the selection.
   */
  const handleSelectEntity = useCallback((id: string | null, event?: EntitySelectEvent) => {
    if (id == null) {
      if (!event?.shiftKey) {
        setSelectedEntityIds(new Set());
        setEntityPopup(null);
      }
      return;
    }

    setContextMenu(null);

    if (event?.shiftKey) {
      setSelectedEntityIds((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
      // Don't open the single-entity popup when building a multi-selection -
      // the group aggregation panel on the right is the right affordance.
      setEntityPopup(null);
    } else {
      setSelectedEntityIds(new Set([id]));
      setRightTab('properties');
      if (event) {
        setEntityPopup({ x: event.screenX, y: event.screenY });
      }
    }
  }, []);

  const handleEntityContextMenu = useCallback((event: EntityContextMenuEvent) => {
    // Right-click implicitly selects the target unless it is already part of
    // the current multi-selection.
    setSelectedEntityIds((prev) => {
      if (prev.has(event.entityId)) return prev;
      return new Set([event.entityId]);
    });
    setContextMenu({
      entityId: event.entityId,
      screenX: event.screenX,
      screenY: event.screenY,
    });
    setEntityPopup(null);
  }, []);

  const handleSelectDrawing = useCallback((id: string) => {
    setSelectedDrawingId(id);
    setVisibleLayers(new Set());
    setVisibleNames(new Set());
    setAllLayers([]);
    seededLayersForDrawingRef.current = null;
    setLayersSeededFor(null);
    setSelectedEntityIds(new Set());
    setHiddenEntityIds(new Set());
    setSelectedAnnotationId(null);
    setPickedLayout(null);
    setEntityPopup(null);
    setContextMenu(null);
    // Drop in-progress draw / calibration so a half-started measurement on
    // the previous drawing doesn't bleed into the new one.
    setActiveTool('select');
    setCalibStep(0);
    setCalibPointA(null);
    setCalibPointB(null);
    setIsCalibrating(false);
    setCalibrationPixels(null);
  }, []);

  /* Layout switch on the same drawing also has to reset in-progress
   * calibration - the picked points are world-space coords from the
   * previous viewport and would yield a nonsense scale. */
  useEffect(() => {
    setCalibStep(0);
    setCalibPointA(null);
    setCalibPointB(null);
  }, [selectedLayout]);

  /** First entity in the selection set - drives single-entity UI affordances. */
  const primarySelectedEntityId = useMemo(
    () => (selectedEntityIds.size > 0 ? selectedEntityIds.values().next().value ?? null : null),
    [selectedEntityIds],
  );

  // Selected entity details (primary = first in the set)
  const selectedEntity = useMemo(
    () => entities.find((e) => e.id === primarySelectedEntityId) ?? null,
    [entities, primarySelectedEntityId],
  );

  /** Entities in the current multi-selection (used by the group aggregation panel). */
  const selectedEntities = useMemo(
    () => entities.filter((e) => selectedEntityIds.has(e.id)),
    [entities, selectedEntityIds],
  );

  /** Σ area / Σ perimeter / Σ length for the current selection. */
  const selectionAggregate = useMemo(
    () => aggregateEntities(selectedEntities, effectiveScale),
    [selectedEntities, effectiveScale],
  );

  /**
   * Drawing-wide aggregate for the Summary tab (R3 #12). Uses the same
   * helper as the selection panel so totals are consistent - if a polygon
   * contributes 12 m² to the selection aggregate, it contributes the same
   * 12 m² to the drawing totals.
   */
  const summaryAggregate = useMemo(
    () => aggregateEntities(quantifiedEntities, effectiveScale),
    [quantifiedEntities, effectiveScale],
  );

  /** Breakdown by DXF entity type, already computed by ``aggregateEntities``. */
  const summaryByType = useMemo(() => {
    const rows = Object.entries(summaryAggregate.byType)
      .map(([type, count]) => ({ type, count }))
      .sort((a, b) => b.count - a.count);
    return rows;
  }, [summaryAggregate]);

  /** Running total of manual count markers (annotations of type 'count'). */
  const countTotal = useMemo(
    () => annotations.filter((a) => a.type === 'count').length,
    [annotations],
  );

  /**
   * Count-by-block rollup: group INSERT entities by ``block_name`` and tally
   * how many of each block appear in the drawing (e.g. DOOR x12, WINDOW x8).
   * Blocks with no name fall back to a generic label. Sorted by count desc.
   */
  const summaryByBlock = useMemo(() => {
    const buckets = new Map<string, number>();
    for (const e of filteredEntities) {
      if (e.type !== 'INSERT') continue;
      const name = e.block_name && e.block_name.trim() ? e.block_name : 'Block';
      buckets.set(name, (buckets.get(name) ?? 0) + 1);
    }
    return Array.from(buckets.entries())
      .map(([name, count]) => ({ name, count }))
      .sort((a, b) => b.count - a.count);
  }, [filteredEntities]);

  /**
   * Auto-quantify by layer: roll the exact vector geometry of every visible
   * layer up into area / length / count and pick a headline measure per
   * layer. This is DWG's signature edge over PDF takeoff - real quantities
   * with zero manual tracing - so it leads the Summary tab.
   */
  const layerQuantities = useMemo(
    () => quantifyByLayer(quantifiedEntities, effectiveScale),
    [quantifiedEntities, effectiveScale],
  );

  /** Drawing totals: the sum of the per-layer rows, printed identically by
   *  the Summary tab, the CSV, the PDF and the XLSX. */
  const summaryTotals = useMemo(() => quantifyTotals(layerQuantities), [layerQuantities]);

  /** Calibration in the shape the shared value helpers take. */
  const calibrationScale = useMemo(
    () => (calibration ? { unitsPerPixel: calibration.unitsPerPixel, unit: calibration.unit } : null),
    [calibration],
  );

  /** Manual Distance / Area / Count annotations in real-world units. */
  const manualTotals = useMemo(
    () => annotationTotals(annotations, effectiveScale, calibrationScale),
    [annotations, effectiveScale, calibrationScale],
  );

  /** Manual measurement rows for the exports, real-world values. */
  const manualRows = useMemo(
    () =>
      annotations
        .map((a) => ({
          type: a.type,
          text: a.text ?? '',
          value: annotationRealValue(a, effectiveScale, calibrationScale),
          unit: a.type === 'count' ? 'nr' : exportUnitLabel(a.measurement_unit),
        }))
        .filter((r): r is { type: DwgAnnotation['type']; text: string; value: number; unit: string } => r.value != null),
    [annotations, effectiveScale, calibrationScale],
  );

  /** CSV export of the summary (entity-type breakdown + totals).
   *  Human-facing download (not re-imported): the totals, the per-layer
   *  area/length values and the unit-bearing column headers are restated in
   *  the user's measurement system so the sheet is internally consistent.
   *  Storage stays metric-canonical. */
  const handleExportSummaryCsv = useCallback(() => {
    const areaUnit = q.unitFor('m²');
    const lengthUnit = q.unitFor('m');
    const lines: string[] = [
      '# DWG Summary Measurements',
      `# Entities: ${filteredEntities.length}`,
      `# Total area (${areaUnit}): ${q.convert(summaryTotals.area, 'm²').value.toFixed(3)}`,
      `# Total perimeter (${lengthUnit}): ${q.convert(summaryTotals.perimeter, 'm').value.toFixed(3)}`,
      `# Total length (${lengthUnit}): ${q.convert(summaryTotals.length, 'm').value.toFixed(3)}`,
      `# Manual area (${areaUnit}): ${q.convert(manualTotals.area, 'm²').value.toFixed(3)}`,
      `# Manual length (${lengthUnit}): ${q.convert(manualTotals.length, 'm').value.toFixed(3)}`,
      `# Manual count (nr): ${manualTotals.count}`,
      '',
      `scope,key,count,area_${areaUnit},length_${lengthUnit}`,
    ];
    for (const row of layerQuantities) {
      lines.push([
        'layer',
        JSON.stringify(row.layer),
        row.count,
        q.convert(row.area, 'm²').value.toFixed(3),
        q.convert(row.length, 'm').value.toFixed(3),
      ].join(','));
    }
    for (const row of summaryByType) {
      lines.push([
        'type',
        JSON.stringify(row.type),
        row.count,
        '',
        '',
      ].join(','));
    }
    for (const row of manualRows) {
      const area = row.type !== 'count' && row.unit.includes('²');
      const value = row.type === 'count' ? row.value : q.convert(row.value, area ? 'm²' : 'm').value;
      lines.push([
        `manual_${row.type}`,
        JSON.stringify(row.text),
        row.type === 'count' ? value : '',
        area ? value.toFixed(3) : '',
        row.type !== 'count' && !area ? value.toFixed(3) : '',
      ].join(','));
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `dwg-summary-${selectedDrawingId?.slice(0, 8) ?? 'drawing'}.csv`;
    link.click();
    URL.revokeObjectURL(url);
    addToast({
      type: 'success',
      title: t('dwg_takeoff.csv_exported', { defaultValue: 'Measurements exported' }),
    });
  }, [
    filteredEntities.length,
    summaryTotals,
    manualTotals,
    manualRows,
    layerQuantities,
    summaryByType,
    selectedDrawingId,
    q,
    addToast,
    t,
  ]);

  /** PDF export of the summary: totals + per-layer + per-type table.
   *  Lean first pass - text-only tabular report, no viewport canvas.
   *  Viewport rasterisation is tracked as a v2 polish item. */
  const handleExportSummaryPdf = useCallback(async () => {
    const { jsPDF } = await import('jspdf');
    const doc = new jsPDF({ unit: 'mm', format: 'a4' });
    const drawingName =
      drawings.find((d) => d.id === selectedDrawingId)?.name || 'Drawing';
    const margin = 15;
    let y = margin;

    doc.setFontSize(16);
    doc.setFont('helvetica', 'bold');
    doc.text('DWG Summary Measurements', margin, y);
    y += 8;

    doc.setFontSize(10);
    doc.setFont('helvetica', 'normal');
    doc.text(`Drawing: ${drawingName}`, margin, y);
    y += 5;
    doc.text(`Entities: ${filteredEntities.length}`, margin, y);
    y += 5;
    // Totals restated in the user's measurement system (storage stays metric).
    const sumArea = q.convert(summaryTotals.area, 'm²');
    const sumPerimeter = q.convert(summaryTotals.perimeter, 'm');
    const sumLength = q.convert(summaryTotals.length, 'm');
    doc.text(`Σ area: ${fmtFixed(sumArea.value, 2)} ${sumArea.unit}`, margin, y);
    y += 5;
    doc.text(`Σ perimeter: ${fmtFixed(sumPerimeter.value, 2)} ${sumPerimeter.unit}`, margin, y);
    y += 5;
    doc.text(`Σ length: ${fmtFixed(sumLength.value, 2)} ${sumLength.unit}`, margin, y);
    y += 8;

    doc.setFont('helvetica', 'bold');
    doc.text('By layer', margin, y);
    y += 5;
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(9);
    for (const row of layerQuantities.slice(0, 40)) {
      if (y > 270) {
        doc.addPage();
        y = margin;
      }
      const rowArea = q.convert(row.area, 'm²');
      const rowLength = q.convert(row.length, 'm');
      doc.text(
        `${row.layer.slice(0, 40).padEnd(42)} × ${String(row.count).padStart(4)}  ` +
          `area ${fmtFixed(rowArea.value, 2)} ${rowArea.unit}  length ${fmtFixed(rowLength.value, 2)} ${rowLength.unit}`,
        margin,
        y,
      );
      y += 4;
    }

    y += 4;
    doc.setFontSize(10);
    doc.setFont('helvetica', 'bold');
    doc.text('By type', margin, y);
    y += 5;
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(9);
    for (const row of summaryByType.slice(0, 40)) {
      if (y > 270) {
        doc.addPage();
        y = margin;
      }
      doc.text(`${row.type.padEnd(22)} × ${row.count}`, margin, y);
      y += 4;
    }

    if (manualRows.length > 0) {
      y += 4;
      doc.setFontSize(10);
      doc.setFont('helvetica', 'bold');
      doc.text('Manual measurements', margin, y);
      y += 5;
      doc.setFont('helvetica', 'normal');
      doc.setFontSize(9);
      for (const row of manualRows.slice(0, 80)) {
        if (y > 270) {
          doc.addPage();
          y = margin;
        }
        const shown =
          row.type === 'count'
            ? { value: row.value, unit: 'nr' }
            : q.convert(row.value, row.unit.includes('²') ? 'm²' : 'm');
        doc.text(
          `${row.type.padEnd(10)} ${row.text.slice(0, 40).padEnd(42)} ${fmtFixed(shown.value, 2)} ${shown.unit}`,
          margin,
          y,
        );
        y += 4;
      }
    }

    const file = `dwg-summary-${selectedDrawingId?.slice(0, 8) ?? 'drawing'}.pdf`;
    doc.save(file);
    addToast({
      type: 'success',
      title: t('dwg_takeoff.pdf_exported', { defaultValue: 'PDF exported' }),
    });
  }, [
    filteredEntities.length,
    summaryTotals,
    layerQuantities,
    manualRows,
    summaryByType,
    drawings,
    selectedDrawingId,
    q,
    addToast,
    t,
  ]);

  /**
   * Export the auto-quantify table (+ count-by-block + manual count) to a
   * multi-sheet .xlsx workbook. exceljs is lazy-loaded inside the helper so
   * it never weighs down the initial bundle.
   */
  const handleExportSummaryExcel = useCallback(async () => {
    const drawingName = drawings.find((d) => d.id === selectedDrawingId)?.name || 'Drawing';
    try {
      await exportQuantifyToExcel({
        drawingName,
        layerQuantities,
        totals: summaryTotals,
        manualRows,
        byBlock: summaryByBlock,
        countTotal,
        measurementSystem,
      });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.excel_exported', { defaultValue: 'Excel exported' }),
      });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.excel_failed', { defaultValue: 'Excel export failed' }),
        message: err instanceof Error ? err.message : String(err),
      });
    }
  }, [drawings, selectedDrawingId, layerQuantities, summaryTotals, manualRows, summaryByBlock, countTotal, measurementSystem, addToast, t]);

  /**
   * Download the current viewport as a single-page A4-landscape PDF.
   * Snapshots the live canvas (so annotations + grid + selection halos
   * are all captured) and delegates layout to ``exportCanvasToPdf`` in
   * ``lib/pdf-export.ts``. Grabs the canvas from the DOM via its
   * parent container - the DxfViewer does not expose an imperative
   * handle and we'd rather not restructure it just for this button.
   */
  const handleDownloadCanvasPdf = useCallback(() => {
    const drawing = drawings.find((d) => d.id === selectedDrawingId);
    if (!drawing) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.pdf_no_drawing', { defaultValue: 'No drawing selected' }),
      });
      return;
    }
    // DxfViewer renders exactly one <canvas> inside its own container;
    // on this page the canvas is the only <canvas> in the viewer region,
    // so `document.querySelector` is a safe way to reach it without
    // adding an imperative ref to the viewer component.
    const canvas = document.querySelector<HTMLCanvasElement>(
      '[data-dwg-viewer-root] canvas, .relative.h-full.w-full.overflow-hidden canvas',
    );
    if (!canvas) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.pdf_no_canvas', { defaultValue: 'Canvas not ready yet' }),
      });
      return;
    }
    try {
      exportCanvasToPdf({
        canvas,
        filename: drawing.filename || drawing.name,
        scale: drawingScale,
      });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.pdf_downloaded', { defaultValue: 'PDF downloaded' }),
      });
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.pdf_failed', { defaultValue: 'PDF export failed' }),
        message: err instanceof Error ? err.message : String(err),
      });
    }
  }, [drawings, selectedDrawingId, drawingScale, addToast, t]);

  const closeUploadModal = useCallback(() => {
    setShowUpload(false);
    setUploadFile(null);
    setUploadName('');
    setUploadDiscipline('architectural');
  }, []);

  /** Adopt a drawing already stored in the project's Files area. The bytes
   *  are downloaded and handed to the SAME `uploadFile` state a local pick
   *  fills, so conversion, naming and the converter auto-install all behave
   *  identically whichever way the file arrived. */
  const handlePickProjectFile = useCallback(
    async (file: PickedProjectFile) => {
      // A drawing this module already holds is opened, not imported again.
      // That is the whole reason its store is in the dialog: the row the user
      // recognised IS the drawing, and running it through the upload path
      // would hand the project a second copy of a file it already has, with a
      // second conversion to pay for.
      if (file.kind === 'dwg_drawing') {
        setShowProjectFilePicker(false);
        // The list this page renders is fetched once per project; a drawing
        // filed from elsewhere since then would not be in it, and selecting an
        // id the list does not carry leaves the viewer with nothing to show.
        void queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
        setSelectedDrawingId(file.id);
        return;
      }
      setPickingFileId(file.id);
      try {
        const picked = await pickedProjectFileToFile(file);
        setUploadFile(picked);
        setUploadName((prev) => prev || file.name.replace(/\.[^.]+$/, ''));
        setShowProjectFilePicker(false);
      } catch (err) {
        addToast({
          type: 'error',
          title: t('project_files.pick_failed_title', {
            defaultValue: 'Could not open that file',
          }),
          message:
            err instanceof Error
              ? err.message
              : t('project_files.pick_failed_msg', {
                  defaultValue: 'The file could not be read from the project. Try again.',
                }),
        });
      } finally {
        setPickingFileId(null);
      }
    },
    [addToast, projectId, queryClient, t],
  );

  /* ── BOQ-link picker handlers ──────────────────────────────────────
   * Mirror the PDF-takeoff pattern: self-contained picker loads projects,
   * BOQs, and positions on demand.  "Pick existing" pushes quantity onto
   * the chosen position.  "Create new" numbers it like the BOQ editor. */

  /** Canonical unit normalization - maps display glyph → canonical backend unit. */
  const normalizeUnit = useCallback((unit: string) => {
    const map: Record<string, string> = { m: 'm', 'm\u00B2': 'm2', 'm\u00B3': 'm3', pcs: 'pcs' };
    return map[unit] ?? unit;
  }, []);

  const loadPickerBoqs = useCallback(async (pid: string) => {
    if (!pid) { setLinkPickerBoqs([]); return; }
    setLinkBoqsLoading(true);
    try {
      const boqs = await apiGet<{ id: string; name: string }[]>(`/v1/boq/boqs/?project_id=${pid}`);
      setLinkPickerBoqs(boqs);
    } catch {
      setLinkPickerBoqs([]);
    } finally {
      setLinkBoqsLoading(false);
    }
  }, []);

  const loadPickerPositions = useCallback(async (boqId: string) => {
    if (!boqId) { setLinkBoqPositions([]); return; }
    setLinkPositionsLoading(true);
    try {
      const boqData = await boqApi.get(boqId);
      const positions = normalizePositions(boqData.positions || []);
      setLinkBoqPositions(positions);
      setLinkPickerSectionId(rememberedSection(boqId, positions));
    } catch {
      setLinkBoqPositions([]);
      setLinkPickerSectionId('');
    } finally {
      setLinkPositionsLoading(false);
    }
  }, []);

  const activeBoqIdFromStore = useProjectContextStore((s) => s.activeBOQId);

  /** An entity's quantity as the link dialog shows it and the BOQ stores it. */
  const linkMeasurementFor = useCallback((entity: DxfEntity) => {
    const m = extractEntityMeasurement(entity, effectiveScale);
    return m ? linkQuantity(m.value, m.unit, m.kind, linkSystem) : null;
  }, [effectiveScale, linkSystem]);

  /** Open the picker for the currently-selected DWG entity. */
  const handleOpenLinkToBoq = useCallback(async (entityId: string) => {
    setLinkingEntityId(entityId);
    setLinkPickerSearch('');
    setLinkPickerMode('pick');

    const seedProject = projectId || '';
    const seedBoq = activeBoqIdFromStore ?? '';
    setLinkPickerProjectId(seedProject);
    setLinkPickerBoqId(seedBoq);

    try {
      const projects = await projectsApi.list();
      setLinkPickerProjects(projects.map((p) => ({ id: p.id, name: p.name })));
    } catch {
      setLinkPickerProjects([]);
    }

    if (seedProject) {
      await loadPickerBoqs(seedProject);
    } else {
      setLinkPickerBoqs([]);
    }
    if (seedBoq) {
      await loadPickerPositions(seedBoq);
    } else {
      setLinkBoqPositions([]);
    }
  }, [projectId, activeBoqIdFromStore, loadPickerBoqs, loadPickerPositions]);

  const handlePickerProjectChange = useCallback(async (pid: string) => {
    setLinkPickerProjectId(pid);
    setLinkPickerBoqId('');
    setLinkPickerSectionId('');
    setLinkBoqPositions([]);
    await loadPickerBoqs(pid);
  }, [loadPickerBoqs]);

  const handlePickerBoqChange = useCallback(async (bid: string) => {
    setLinkPickerBoqId(bid);
    await loadPickerPositions(bid);
  }, [loadPickerPositions]);

  /**
   * Ensure we have a `text_pin` annotation backing the link, creating one
   * at the entity centroid if none exists yet.  Returns the annotation id
   * (server-assigned), or null if creation fails.
   */
  const ensureAnnotationForEntity = useCallback(async (
    entity: DxfEntity,
    measurement: { value: number; unit: string } | null,
  ): Promise<string | null> => {
    if (!selectedDrawingId) return null;
    const drawing = drawings.find((d) => d.id === selectedDrawingId);
    const effectiveProjectId = drawing?.project_id || projectId;
    if (!effectiveProjectId) return null;

    // Reuse an existing text_pin annotation anchored to this entity, if any.
    const existing = pinOfEntity(annotations, entity.id);
    if (existing) {
      // The server sums the stored value, so it must be the one shown now (a new scale, say).
      if (measurement) {
        await updateAnnotation(existing.id, { measurement_value: measurement.value, measurement_unit: measurement.unit });
      }
      return existing.id;
    }

    const centroid = computeEntityCentroid(entity);
    try {
      const created = await createAnnotation({
        project_id: effectiveProjectId,
        drawing_id: selectedDrawingId,
        annotation_type: 'text_pin',
        geometry: { points: [centroid] },
        text: entity.layer,
        color: activeColor,
        measurement_value: measurement?.value,
        measurement_unit: measurement?.unit,
        metadata: { dwg_entity_id: entity.id, dwg_entity_type: entity.type },
      });
      queryClient.invalidateQueries({ queryKey: ['dwg-annotations', selectedDrawingId] });
      return created.id;
    } catch {
      return null;
    }
  }, [selectedDrawingId, projectId, drawings, annotations, activeColor, queryClient]);

  const handleLinkToPosition = useCallback(async (entityId: string, position: Position) => {
    const entity = entities.find((e) => e.id === entityId);
    if (!entity || !selectedDrawingId) return;
    setLinkingInProgress(true);
    try {
      const measurement = linkMeasurementFor(entity);
      const others = measurement ? await linkedElsewhere(position, pinOfEntity(annotations, entity.id)?.id) : null;
      if (others && !others.ok) {
        throw new Error(takeoffUpdateToast(t, { outcome: others.outcome, unit: position.unit ?? '' }).title);
      }
      const plan = measurement
        ? await planLink(
            position,
            { value: measurement.stored, unit: measurement.storedUnit },
            { shown: measurement, others: others?.quantity },
          )
        : null;
      if (plan?.status === 'create') setLinkPickerMode('create');
      if (plan && plan.status !== 'ok') return;
      const annotationId = await ensureAnnotationForEntity(
        entity,
        measurement ? { value: measurement.stored, unit: measurement.storedUnit } : null,
      );

      if (annotationId) {
        // The server applies the same unit rule; its refusal must reach the reader.
        await linkAnnotationToBoq(annotationId, position.id, { pushQuantity: !!plan });
      }

      const existingMeta = (position.metadata ?? {}) as Record<string, unknown>;
      const patch: Record<string, unknown> = {
        metadata: {
          ...existingMeta,
          dwg_drawing_id: selectedDrawingId,
          dwg_entity_id: entity.id,
          dwg_entity_type: entity.type,
          linked_annotation_id: annotationId ?? undefined,
          // Marks a measured (net) quantity, so a line factor is applied to it.
          dwg_annotation_source: `DWG: ${entity.layer}`,
        },
      };

      // With a mark on the server the link above already wrote the sum.
      if (plan && !annotationId) {
        patch['quantity'] = plan.quantity;
        if (plan.adoptsUnit) patch['unit'] = plan.unit;
      }
      await boqApi.updatePosition(position.id, patch);

      queryClient.invalidateQueries({ queryKey: ['dwg-annotations', selectedDrawingId] });
      queryClient.invalidateQueries({ queryKey: ['boq', position.boq_id] });

      const own = plan ? { quantity: plan.quantity - (others?.quantity ?? 0), unit: plan.unit } : null;
      const conversion = measurement && own ? linkConversion(measurement, own) : null;
      addToast({
        type: 'success',
        title: t('dwg_takeoff.linked_to_boq', { defaultValue: 'Linked to BOQ' }),
        message: !measurement
          ? position.ordinal
          : conversion
            ? `${conversion.from} = ${conversion.to} \u2192 ${position.ordinal}`
            : `${formatLinkQuantity(measurement.value)} ${measurement.unit} \u2192 ${position.ordinal}`,
      });
      setLinkingEntityId(null);
      setEntityPopup(null);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.link_failed', { defaultValue: 'Link failed' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setLinkingInProgress(false);
    }
  }, [entities, annotations, selectedDrawingId, linkMeasurementFor, ensureAnnotationForEntity, queryClient, addToast, t, planLink]);

  const handleCreateAndLink = useCallback(async (entityId: string) => {
    const entity = entities.find((e) => e.id === entityId);
    if (!entity) return;
    if (!linkPickerBoqId) {
      addToast({
        type: 'warning',
        title: t('dwg_takeoff.link_need_boq', { defaultValue: 'Pick a BOQ first' }),
      });
      return;
    }
    setLinkingInProgress(true);
    try {
      const ordinal = nextPositionOrdinal(linkBoqPositions, linkPickerSectionId);

      const measurement = linkMeasurementFor(entity);
      const qty = measurement?.stored ?? 0;
      const unit = measurement?.storedUnit ?? 'pcs';
      const description = t('dwg_takeoff.position_default_desc', {
        defaultValue: 'From DWG: {{layer}}',
        layer: entity.layer,
      });

      const newPos = await boqApi.addPosition({
        boq_id: linkPickerBoqId,
        ordinal,
        description,
        unit,
        quantity: qty,
        unit_rate: 0,
        ...(linkPickerSectionId ? { parent_id: linkPickerSectionId } : {}),
      });
      rememberSection(linkPickerBoqId, linkPickerSectionId);

      const annotationId = await ensureAnnotationForEntity(
        entity,
        measurement ? { value: measurement.stored, unit: measurement.storedUnit } : null,
      );
      if (annotationId) {
        try { await linkAnnotationToBoq(annotationId, newPos.id); } catch { /* non-critical */ }
      }

      try {
        await boqApi.updatePosition(newPos.id, {
          metadata: {
            dwg_drawing_id: selectedDrawingId ?? undefined,
            dwg_entity_id: entity.id,
            dwg_entity_type: entity.type,
            linked_annotation_id: annotationId ?? undefined,
          },
        });
      } catch { /* metadata is non-critical */ }

      setLinkBoqPositions((prev) => [...prev, newPos]);
      queryClient.invalidateQueries({ queryKey: ['dwg-annotations', selectedDrawingId] });
      queryClient.invalidateQueries({ queryKey: ['boq', linkPickerBoqId] });

      addToast({
        type: 'success',
        title: t('dwg_takeoff.linked_created', { defaultValue: 'Position created & linked' }),
        message: measurement
          ? `${ordinal} \u2014 ${formatLinkQuantity(measurement.value)} ${measurement.unit}`
          : `${ordinal} \u2014 0 ${unit}`,
      });
      setLinkingEntityId(null);
      setEntityPopup(null);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.create_link_failed', { defaultValue: 'Create & link failed' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setLinkingInProgress(false);
    }
  }, [entities, linkPickerBoqId, linkPickerSectionId, linkBoqPositions, linkMeasurementFor, ensureAnnotationForEntity, selectedDrawingId, queryClient, addToast, t]);

  /**
   * One-click "group -> BOQ": roll the whole multi-entity selection up into a
   * single aggregate quantity (area > length > count) and book it as one new
   * BOQ position. Resolves the target BOQ automatically - the project's
   * active BOQ, else its first BOQ, else a freshly-created "DWG Takeoff" BOQ -
   * so the estimator never has to leave the drawing. The destination + ordinal
   * are surfaced in the toast (never a silent write), and the per-entity picker
   * stays available for precise single-element linking.
   */
  const handleCreateBoqFromGroup = useCallback(async (target?: { boqId: string; sectionId: string }) => {
    const ids = Array.from(selectedEntityIds);
    if (ids.length === 0) return;
    const sel = entities.filter((e) => ids.includes(e.id));
    const agg = aggregateEntities(sel, effectiveScale);
    const { quantity, unit } = groupBookingQuantity(agg, ids.length);

    const drawing = drawings.find((d) => d.id === selectedDrawingId);
    const effectiveProjectId = drawing?.project_id || projectId;
    if (!effectiveProjectId) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.annotation_failed', { defaultValue: 'Annotation could not be saved' }),
        message: t('dwg_takeoff.no_project_context', {
          defaultValue: 'No active project - open this drawing from its project first.',
        }),
      });
      return;
    }

    setLinkingInProgress(true);
    try {
      // Resolve a destination BOQ without forcing the user through a picker.
      let boqId = target?.boqId || activeBoqIdFromStore || '';
      if (!boqId) {
        const boqs = await apiGet<{ id: string; name: string }[]>(
          `/v1/boq/boqs/?project_id=${effectiveProjectId}`,
        );
        if (boqs.length > 0) {
          boqId = boqs[0]!.id;
        } else {
          const created = await boqApi.create({
            project_id: effectiveProjectId,
            name: t('dwg_takeoff.default_boq_name', { defaultValue: 'DWG Takeoff' }),
          });
          boqId = created.id;
        }
      }

      const boqData = await boqApi.get(boqId);
      const positions = boqData.positions || [];
      const sectionId = target?.sectionId ?? '';
      const ordinal = nextPositionOrdinal(positions, sectionId);
      const layersInSel = Array.from(new Set(sel.map((e) => e.layer)));
      const description =
        layersInSel.length === 1
          ? t('dwg_takeoff.position_group_desc_layer', {
              defaultValue: 'From DWG group: {{layer}} ({{count}} items)',
              layer: layersInSel[0],
              count: ids.length,
            })
          : t('dwg_takeoff.position_group_desc', {
              defaultValue: 'From DWG group ({{count}} items)',
              count: ids.length,
            });
      const roundedQty = Math.round(quantity * 1000) / 1000;

      const newPos = await boqApi.addPosition({
        boq_id: boqId,
        ordinal,
        description,
        unit,
        quantity: roundedQty,
        unit_rate: 0,
        ...(sectionId ? { parent_id: sectionId } : {}),
      });
      if (target) rememberSection(boqId, sectionId);
      try {
        await boqApi.updatePosition(newPos.id, {
          metadata: {
            dwg_drawing_id: selectedDrawingId ?? undefined,
            dwg_entity_ids: ids,
            dwg_source_layers: layersInSel,
          },
        });
      } catch {
        /* metadata is non-critical */
      }

      queryClient.invalidateQueries({ queryKey: ['boq', boqId] });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.group_boq_created', { defaultValue: 'BOQ position created' }),
        message: `${boqData.name || 'BOQ'} · ${ordinal} - ${roundedQty} ${unit}`,
      });
      setSelectedEntityIds(new Set());
      setEntityPopup(null);
      setLinkingEntityId(null);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.group_boq_failed', { defaultValue: 'Could not create BOQ position' }),
        message: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLinkingInProgress(false);
    }
  }, [
    selectedEntityIds,
    entities,
    effectiveScale,
    drawings,
    selectedDrawingId,
    projectId,
    activeBoqIdFromStore,
    queryClient,
    addToast,
    t,
  ]);

  /* ── RFC 11: per-entity hide / isolate / group handlers ───────────── */

  /** Hide the currently-selected entities (or a single right-clicked one). */
  const handleHideEntities = useCallback((ids: string[]) => {
    if (ids.length === 0) return;
    setHiddenEntityIds((prev) => {
      const next = new Set(prev);
      for (const id of ids) next.add(id);
      return next;
    });
    setSelectedEntityIds(new Set());
    setContextMenu(null);
    setEntityPopup(null);
  }, []);

  /** Isolate: hide everything EXCEPT the given ids. */
  const handleIsolateEntities = useCallback((ids: string[]) => {
    if (ids.length === 0) return;
    const keep = new Set(ids);
    const hide = new Set<string>();
    for (const e of entities) {
      if (!keep.has(e.id)) hide.add(e.id);
    }
    setHiddenEntityIds(hide);
    setContextMenu(null);
  }, [entities]);

  /** Unhide all hidden entities. */
  const handleShowAllEntities = useCallback(() => {
    setHiddenEntityIds(new Set());
  }, []);

  /**
   * Save the current selection as a named DwgEntityGroup on the backend.
   * Uses a simple prompt for the group name - good enough for v1.9.1;
   * a proper dialog can land in v1.9.2 if we need validation hints or
   * description fields.
   */
  const handleSaveSelectionAsGroup = useCallback(async () => {
    if (!selectedDrawingId || selectedEntityIds.size === 0) return;
    const defaultName = t('dwg_takeoff.group_default_name', {
      defaultValue: 'Group of {{count}}',
      count: selectedEntityIds.size,
    });
    // eslint-disable-next-line no-alert
    const name = window.prompt(
      t('dwg_takeoff.group_prompt', { defaultValue: 'Name this group:' }),
      defaultName,
    );
    if (!name || !name.trim()) return;
    try {
      await createEntityGroup({
        drawing_id: selectedDrawingId,
        entity_ids: Array.from(selectedEntityIds),
        name: name.trim(),
      });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.group_saved', { defaultValue: 'Group saved' }),
        message: `${name.trim()} (${selectedEntityIds.size})`,
      });
      setContextMenu(null);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.group_save_failed', { defaultValue: 'Could not save group' }),
        message: err instanceof Error ? err.message : '',
      });
    }
  }, [selectedDrawingId, selectedEntityIds, addToast, t]);

  /**
   * Link the current multi-selection to a BOQ position. Creates a persisted
   * DwgEntityGroup first (so the link survives reloads and has an audit
   * trail), then reuses the existing position-patch path used by single
   * entities - writes ``dwg_group_id`` into position metadata alongside
   * the existing ``dwg_entity_id`` field so consumers can find either shape.
   *
   * Auto-fills quantity from the aggregated Σ area or Σ length depending
   * on the first selected entity's shape (closed polys → area; otherwise
   * length).
   */
  const handleLinkGroupToPosition = useCallback(async (position: Position) => {
    if (!selectedDrawingId || selectedEntityIds.size === 0) return;
    setLinkingInProgress(true);
    try {
      const ids = Array.from(selectedEntityIds);
      const agg = aggregateEntities(selectedEntities, effectiveScale);
      const prefersArea = agg.area > 0 && agg.length === 0;
      const total = prefersArea ? agg.area : agg.length > 0 ? agg.length : agg.perimeter;
      const measured =
        total > 0 ? linkQuantity(total, prefersArea ? 'm2' : 'm', prefersArea ? 'area' : 'length', linkSystem) : null;
      const plan = measured
        ? await planLink(position, { value: measured.stored, unit: measured.storedUnit }, { shown: measured })
        : null;
      if (plan?.status === 'create') setLinkPickerMode('create');
      if (plan && plan.status !== 'ok') return;
      const groupName = t('dwg_takeoff.group_default_name', {
        defaultValue: 'Group of {{count}}',
        count: ids.length,
      });
      const group = await createEntityGroup({
        drawing_id: selectedDrawingId,
        entity_ids: ids,
        name: groupName,
      });

      if (measured) {
        await linkGroupToBoq(group.id, { positionId: position.id, quantity: measured.stored, unit: measured.storedUnit });
      }

      const existingMeta = (position.metadata ?? {}) as Record<string, unknown>;
      const patch: Record<string, unknown> = {
        metadata: {
          ...existingMeta,
          dwg_drawing_id: selectedDrawingId,
          dwg_group_id: group.id,
          dwg_entity_ids: ids,
          dwg_annotation_source: `DWG: ${groupName}`,
        },
      };
      if (plan) {
        patch['quantity'] = plan.quantity;
        if (plan.adoptsUnit) patch['unit'] = plan.unit;
      }
      await boqApi.updatePosition(position.id, patch);

      queryClient.invalidateQueries({ queryKey: ['boq', position.boq_id] });
      addToast({
        type: 'success',
        title: t('dwg_takeoff.linked_to_boq', { defaultValue: 'Linked to BOQ' }),
        message: `${ids.length} \u2192 ${position.ordinal}`,
      });
      setLinkingEntityId(null);
    } catch (err) {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.link_failed', { defaultValue: 'Link failed' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setLinkingInProgress(false);
    }
  }, [
    selectedDrawingId,
    selectedEntityIds,
    selectedEntities,
    effectiveScale,
    linkSystem,
    queryClient,
    addToast,
    t,
    planLink,
  ]);

  // Global keyboard shortcuts for the page (Q1 UX #1 + #2).
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      // Find-on-drawing: Ctrl/Cmd+F opens the find bar and selects its text,
      // from anywhere in the viewer (handled before the input guard so it works
      // even while another field is focused).
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setFindOpen(true);
        window.setTimeout(() => {
          findInputRef.current?.focus();
          findInputRef.current?.select();
        }, 0);
        return;
      }
      // Ignore shortcuts when typing in inputs
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      // Skip if a modifier other than Shift / Ctrl is active - we only
      // own single-key tools and Ctrl+{Z,Y}/Ctrl+Shift+Z.
      if (e.altKey || e.metaKey) return;

      // Undo / redo first - these need to swallow the key even when
      // Ctrl is held, to avoid the browser shortcut kicking in.
      const key = e.key.toLowerCase();
      if (e.ctrlKey) {
        if (key === 'z' && !e.shiftKey) {
          e.preventDefault();
          handleUndo();
          return;
        }
        if (key === 'y' || (key === 'z' && e.shiftKey)) {
          e.preventDefault();
          handleRedo();
          return;
        }
        // Any other Ctrl+letter combo → bail (don't steal browser shortcuts).
        return;
      }

      const setTool = (tool: DwgTool) => {
        if (uploadReason && !DWG_NAVIGATE_TOOLS.includes(tool)) return;
        setActiveTool(tool);
      };
      switch (e.key) {
        case 'Escape':
          if (findOpenRef.current) {
            setFindOpen(false);
            setFindQuery('');
          } else if (contextMenu) {
            setContextMenu(null);
          } else if (selectedEntityIds.size > 0) {
            setSelectedEntityIds(new Set());
            setEntityPopup(null);
          } else if (selectedAnnotationId) {
            setSelectedAnnotationId(null);
          }
          break;
        case 'v': case 'V':
          setTool('select');
          break;
        case 'h': case 'H':
          setTool('pan');
          break;
        case 'd': case 'D':
          setTool('distance');
          break;
        case 'l': case 'L':
          setTool('line');
          break;
        case 'p': case 'P':
          setTool('polyline');
          break;
        case 'a': case 'A':
          setTool('area');
          break;
        case 'r': case 'R':
          setTool('rectangle');
          break;
        case 'c': case 'C':
          setTool('circle');
          break;
        case 'n': case 'N':
          setTool('count');
          break;
        case 't': case 'T':
          setTool('text_pin');
          break;
        case 'k': case 'K':
          setTool('calibrate');
          break;
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [selectedEntityIds, selectedAnnotationId, contextMenu, handleUndo, handleRedo, uploadReason]);

  /* ── Render ──────────────────────────────────────────────────────── */
  const isViewerReady =
    !!selectedDrawingId && !isNeedsConversion && !isConverting && !isErrorStatus && !isEmptyStatus && !loadingEntities;
  const activeSnapLabels = [
    snapModes.endpoint ? t('dwg_takeoff.snap_endpoint', { defaultValue: 'Endpoint snap' }) : null,
    snapModes.midpoint ? t('dwg_takeoff.snap_midpoint', { defaultValue: 'Midpoint snap' }) : null,
  ].filter(Boolean);

  return (
    <div
      ref={pageRootRef}
      className="flex flex-col -mx-4 sm:-mx-7 -mt-6 -mb-4 md:-mb-24 overflow-hidden animate-fade-in"
      style={{ height: pageHeight }}
    >
      {/* Header band: the shared PageHeader on a full-bleed viewer page. The
          workspace below takes every remaining pixel of the viewport. */}
      <div className="shrink-0 border-b border-border-light bg-surface-primary px-4 py-3 sm:px-7">
        <PageHeader
          srTitle={t('nav.dwg_takeoff', { defaultValue: 'DWG Takeoff' })}
          subtitle={t('dwg_takeoff.intro_title', { defaultValue: 'Measure straight off the 2D drawing' })}
          actions={
            <>
              <Button
                variant="primary"
                icon={<Upload size={16} />}
                onClick={() => setShowUpload(true)}
                disabledReason={uploadReason}
                data-testid="dwg-header-upload"
              >
                {t('dwg_takeoff.upload_drawing', { defaultValue: 'Upload drawing' })}
              </Button>
              <ModuleGuideButton content={dwgTakeoffGuide} />
            </>
          }
        />
      </div>
      <input
        ref={revisionInputRef}
        type="file"
        accept=".dwg,.dxf"
        className="hidden"
        data-testid="dwg-upload-revision-input"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file && selectedDrawingId) {
            revisionUploadMutation.mutate({ drawingId: selectedDrawingId, file });
          }
          e.target.value = '';
        }}
      />

      {/* Drawing toolbar: tools in labelled groups, then history, snap, text
          and find. Docked above canvas and inspector so it never covers the
          drawing. */}
      {isViewerReady && (
        <div
          role="toolbar"
          aria-label={t('dwg_takeoff.toolbar_label', { defaultValue: 'Drawing tools' })}
          className="flex h-12 shrink-0 items-center gap-1.5 overflow-x-auto border-b border-border-light bg-surface-primary px-2 sm:px-3"
          data-testid="dwg-toolbar"
        >
          <ToolPalette
            activeTool={activeTool}
            onToolChange={setActiveTool}
            readOnlyReason={uploadReason}
            activeColor={activeColor}
            onColorChange={setActiveColor}
          />
          <div className="min-w-2 flex-1" />
          <div className="flex shrink-0 items-center gap-0.5" data-testid="dwg-history-bar">
            <button
              type="button"
              onClick={handleUndo}
              disabled={!canUndoFn(undoState)}
              data-testid="dwg-undo"
              title={t('dwg_takeoff.undo', { defaultValue: 'Undo (Ctrl+Z)' })}
              aria-label={t('dwg_takeoff.undo_aria', { defaultValue: 'Undo' })}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:pointer-events-none disabled:opacity-40"
            >
              <Undo2 size={16} />
            </button>
            <button
              type="button"
              onClick={handleRedo}
              disabled={!canRedoFn(undoState)}
              data-testid="dwg-redo"
              title={t('dwg_takeoff.redo', {
                defaultValue: 'Redo (Ctrl+Y / Ctrl+Shift+Z)',
              })}
              aria-label={t('dwg_takeoff.redo_aria', { defaultValue: 'Redo' })}
              className="flex h-8 w-8 items-center justify-center rounded-lg text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:pointer-events-none disabled:opacity-40"
            >
              <Redo2 size={16} />
            </button>
          </div>
          <div className="mx-0.5 h-5 w-px shrink-0 bg-border-light" />
          <button
            type="button"
            ref={snapToggleRef}
            onClick={() => setSnapMenuOpen((o) => !o)}
            data-testid="dwg-snap-menu-toggle"
            title={t('dwg_takeoff.snap_menu', {
              defaultValue: 'Snap modes',
            })}
            aria-label={t('dwg_takeoff.snap_menu', {
              defaultValue: 'Snap modes',
            })}
            aria-haspopup="menu"
            aria-expanded={snapMenuOpen}
            className={clsx(
              'flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-medium transition-colors',
              snapModes.endpoint || snapModes.midpoint || snapModes.intersection
                ? 'text-oe-blue hover:bg-oe-blue/10'
                : 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
            )}
          >
            <Magnet size={16} aria-hidden />
            <span className="hidden xl:inline">{t('dwg_takeoff.snap_label', { defaultValue: 'Snap' })}</span>
            <ChevronDown size={14} className="text-content-tertiary" />
          </button>
          {/* Text display: reached mid-measurement with a tool still active, so
              it lives in the toolbar rather than in a side tab. */}
          <TextDisplayControl
            value={textDisplay}
            onChange={setTextDisplay}
            lineWeights={showLineWeights}
            onLineWeightsChange={setShowLineWeights}
          />
          <button
            type="button"
            onClick={() => setFindOpen((o) => !o)}
            aria-pressed={findOpen}
            className={clsx(
              'flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-medium transition-colors',
              findOpen
                ? 'bg-oe-blue/10 text-oe-blue'
                : 'text-content-secondary hover:bg-surface-secondary hover:text-content-primary',
            )}
            title={t('dwg_takeoff.find_text_title', {
              defaultValue: 'Find text on the drawing (Ctrl+F)',
            })}
            data-testid="dwg-find-toggle"
          >
            <Search size={16} />
            <span className="hidden 2xl:inline">{t('dwg_takeoff.find_text', { defaultValue: 'Find' })}</span>
          </button>
          <div className="mx-0.5 h-5 w-px shrink-0 bg-border-light" />
          <button
            type="button"
            onClick={() => setShowCompare(true)}
            title={t('dwg_compare.compare_revisions', {
              defaultValue: 'Compare revisions with cost delta',
            })}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:pointer-events-none disabled:opacity-40"
            data-testid="dwg-compare-button"
          >
            <GitCompare size={16} />
            <span className="hidden 2xl:inline">{t('dwg_compare.compare_short', { defaultValue: 'Compare' })}</span>
          </button>
          <button
            type="button"
            onClick={() => revisionInputRef.current?.click()}
            disabled={revisionUploadMutation.isPending || !!uploadReason}
            title={uploadReason ?? t('dwg_takeoff.upload_revision_title', {
              defaultValue: 'Upload a new revision of this drawing (adds a version)',
            })}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:pointer-events-none disabled:opacity-40"
            data-testid="dwg-upload-revision"
          >
            {revisionUploadMutation.isPending ? <Loader2 size={16} className="animate-spin" /> : <FileStack size={16} />}
            <span className="hidden 2xl:inline">{t('dwg_takeoff.upload_revision_short', { defaultValue: 'New revision' })}</span>
          </button>
          <button
            type="button"
            onClick={handleDownloadCanvasPdf}
            title={t('dwg_takeoff.download_pdf', {
              defaultValue: 'Download current viewport as PDF',
            })}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-content-secondary transition-colors hover:bg-surface-secondary hover:text-content-primary disabled:pointer-events-none disabled:opacity-40"
            data-testid="dwg-download-pdf"
          >
            <FileDown size={16} />
            <span className="hidden 2xl:inline">{t('dwg_takeoff.download_pdf_short', { defaultValue: 'PDF' })}</span>
          </button>
          {selectedDrawingId && (
            <button
              type="button"
              onClick={() => setShowChat((v) => !v)}
              aria-pressed={showChat}
              aria-keyshortcuts="Alt+A"
              title={`${t('takeoff_viewer.toggle_chat', { defaultValue: 'Chat with this drawing' })} (Alt+A)`}
              aria-label={t('takeoff_viewer.toggle_chat', { defaultValue: 'Chat with this drawing' })}
              data-testid="dwg-chat-toggle"
              className={clsx(
                'ms-auto inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md bg-gradient-to-r from-violet-600 to-fuchsia-500 px-2.5 text-xs font-semibold text-white shadow-sm transition hover:brightness-110',
                showChat && 'ring-2 ring-violet-300 ring-offset-1',
              )}
            >
              <BotMessageSquare size={14} aria-hidden />
              <span>{t('takeoff_viewer.chat_short_ai', { defaultValue: 'AI Chat' })}</span>
            </button>
          )}
        </div>
      )}
      {/* Snap menu: fixed to the toggle so the scrolling toolbar cannot clip it. */}
      {isViewerReady && snapMenuOpen && snapMenuPos && (
        <div
          data-testid="dwg-snap-menu"
          role="menu"
          className="fixed z-dropdown w-56 rounded-xl border border-border-light bg-surface-elevated p-1 shadow-md"
          style={{ top: snapMenuPos.top, left: snapMenuPos.left }}
          onMouseLeave={() => setSnapMenuOpen(false)}
        >
          <label className="flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2 text-sm text-content-primary hover:bg-surface-secondary">
            <input
              type="checkbox"
              data-testid="dwg-snap-endpoint"
              checked={!!snapModes.endpoint}
              onChange={(e) =>
                setSnapModes((m) => ({ ...m, endpoint: e.target.checked }))
              }
              className="accent-oe-blue"
            />
            {t('dwg_takeoff.snap_endpoint', {
              defaultValue: 'Endpoint snap',
            })}
          </label>
          <label className="flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2 text-sm text-content-primary hover:bg-surface-secondary">
            <input
              type="checkbox"
              data-testid="dwg-snap-midpoint"
              checked={!!snapModes.midpoint}
              onChange={(e) =>
                setSnapModes((m) => ({ ...m, midpoint: e.target.checked }))
              }
              className="accent-oe-blue"
            />
            {t('dwg_takeoff.snap_midpoint', {
              defaultValue: 'Midpoint snap',
            })}
          </label>
          <label
            className="flex h-8 cursor-not-allowed items-center gap-2 rounded-lg px-2 text-sm text-content-quaternary"
            title={t('dwg_takeoff.snap_intersection_soon', {
              defaultValue: 'Not available yet',
            })}
          >
            <input
              type="checkbox"
              data-testid="dwg-snap-intersection"
              checked={!!snapModes.intersection}
              disabled
            />
            {t('dwg_takeoff.snap_intersection', {
              defaultValue: 'Intersection snap (soon)',
            })}
          </label>
        </div>
      )}

      <div ref={measureWorkspace} className="flex min-h-0 flex-1 overflow-hidden" data-testid="dwg-workspace">
        {/* ── Center: DXF Viewer ──────────────────────────────────── */}
        <div className="flex flex-1 flex-col min-h-0 min-w-0">
          {importingDocId && !selectedDrawingId ? (
            // On-demand import from a Documents / File Manager deep-link is
            // running. Show an honest progress card instead of the upload
            // hero so the page is never blank while the drawing is created
            // server-side (the BIM page's graceful-open analogue).
            <div className="flex flex-1 items-center justify-center overflow-y-auto bg-surface-secondary p-4 sm:p-6">
              <div
                className="flex w-full max-w-md items-start gap-3 rounded-xl border border-border-light bg-surface-primary p-5"
                role="status"
                aria-live="polite"
              >
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue">
                  <Loader2 size={18} className="animate-spin" />
                </span>
                <div className="min-w-0">
                  <p className="text-base font-semibold text-content-primary">
                    {t('dwg_takeoff.opening_document', { defaultValue: 'Opening document…' })}
                  </p>
                  <p className="mt-1 text-sm text-content-secondary">
                    {t('dwg_takeoff.opening_document_hint', {
                      defaultValue: 'Preparing this drawing for takeoff. This can take a few minutes for large DWG files.',
                    })}
                  </p>
                  {deepLinkDocName && (
                    <p className="mt-2 truncate font-mono text-xs text-content-tertiary">
                      {decodeURIComponent(deepLinkDocName)}
                    </p>
                  )}
                </div>
              </div>
            </div>
          ) : !selectedDrawingId ? (
            <div className="flex-1 overflow-y-auto bg-surface-secondary">
              <div className="space-y-4 px-4 py-5 sm:px-7">
                <DismissibleInfo
                  storageKey="dwg-takeoff"
                  title={t('dwg_takeoff.intro_title', { defaultValue: 'Measure straight off the 2D drawing' })}
                  links={[
                    { label: t('dwg_takeoff.intro_link_boq', { defaultValue: 'Open BOQ' }), onClick: () => navigate('/boq') },
                    { label: t('dwg_takeoff.intro_link_bim', { defaultValue: 'BIM viewer' }), onClick: () => navigate('/bim') },
                  ]}
                >
                  {t('dwg_takeoff.intro_body', {
                    defaultValue:
                      'Upload DWG or DXF drawings to view their entities, toggle layers, and measure areas, lengths and counts directly on the plan. Link measurements to BOQ positions so the quantities flow into your cost estimate alongside BIM and the canonical model.',
                  })}
                </DismissibleInfo>
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
                  {/* Drop zone: the one obvious first step. */}
                  <button
                    type="button"
                    aria-label={t('dwg_takeoff.upload_aria', { defaultValue: 'Upload DWG or DXF file' })}
                    data-testid="dwg-hero-drop-zone"
                    onDrop={(e) => {
                      e.preventDefault();
                      setIsDragActive(false);
                      const f = e.dataTransfer.files?.[0];
                      if (f) { setUploadFile(f); setUploadName(f.name.replace(/\.[^.]+$/, '')); setShowUpload(true); }
                    }}
                    onDragOver={(e) => { e.preventDefault(); setIsDragActive(true); }}
                    onDragEnter={(e) => { e.preventDefault(); setIsDragActive(true); }}
                    onDragLeave={() => setIsDragActive(false)}
                    className={clsx(
                      'group/drop flex min-h-[200px] flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed p-6 text-center transition-colors lg:min-h-[260px] lg:p-8',
                      isDragActive
                        ? 'border-oe-blue bg-oe-blue/10'
                        : 'border-border bg-surface-primary hover:border-oe-blue hover:bg-oe-blue/5',
                    )}
                    onClick={() => setShowUpload(true)}
                  >
                    <span className="flex h-12 w-12 items-center justify-center rounded-xl bg-oe-blue/10 text-oe-blue transition-transform group-hover/drop:scale-105">
                      <Upload size={22} />
                    </span>
                    <span className="text-base font-semibold text-content-primary">
                      {t('dwg_takeoff.drop_here', { defaultValue: 'Drop your drawing here' })}
                    </span>
                    <span className="-mt-2 text-sm text-content-tertiary">
                      {t('dwg_takeoff.drop_hint', { defaultValue: 'or click to browse files' })}
                    </span>
                    <span className="mt-1 flex items-center gap-1.5">
                      <span className="rounded-full bg-surface-secondary px-2.5 py-0.5 font-mono text-2xs font-medium text-content-secondary">.dwg</span>
                      <span className="rounded-full bg-surface-secondary px-2.5 py-0.5 font-mono text-2xs font-medium text-content-secondary">.dxf</span>
                    </span>
                    {dwgRange && (
                      <span className="max-w-sm text-2xs leading-relaxed text-content-tertiary">
                        {dwgRange}
                      </span>
                    )}
                  </button>

                  {/* What the module does, the second way in, and where files go. */}
                  <div className="flex flex-col justify-center gap-4 rounded-xl border border-border-light bg-surface-primary p-5">
                    <p className="text-sm leading-relaxed text-content-secondary">
                      {t('dwg_takeoff.hero_subtitle', { defaultValue: 'Open DWG/DXF drawings, measure areas and lengths, annotate directly on the drawing, and link measurements to your BOQ positions.' })}
                    </p>
                    <ul className="space-y-3">
                      {[
                        { icon: Layers, title: t('dwg_takeoff.feat_layers', { defaultValue: 'Layer Control' }), desc: t('dwg_takeoff.feat_layers_desc', { defaultValue: 'Toggle layers on/off, filter by entity type' }) },
                        { icon: Ruler, title: t('dwg_takeoff.feat_measure', { defaultValue: 'Measurements' }), desc: t('dwg_takeoff.feat_measure_desc', { defaultValue: 'Area, length, perimeter · link to BOQ' }) },
                      ].map((f, i) => (
                        <li key={i} className="flex items-start gap-3">
                          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-oe-blue/10 text-oe-blue">
                            <f.icon size={16} />
                          </span>
                          <span className="min-w-0">
                            <span className="block text-sm font-medium text-content-primary">{f.title}</span>
                            <span className="block text-xs text-content-tertiary">{f.desc}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        variant="secondary"
                        icon={<FolderOpen size={16} />}
                        onClick={() => { setShowUpload(true); setShowProjectFilePicker(true); }}
                        disabled={!projectId}
                        data-testid="dwg-hero-open-from-project-files"
                      >
                        {t('project_files.open_from_project', { defaultValue: 'Open from project files' })}
                      </Button>
                      <OfflineReadyBadge
                        readiness={offlineReadiness}
                        isLoading={loadingOfflineReadiness}
                        data-testid="dwg-offline-badge"
                      />
                    </div>
                    {/* The strong "files never leave your computer" claim is shown
                        ONLY when the backend reports local_only; on a hosted
                        server the copy says processed on your own server. */}
                    <div className="space-y-1 border-t border-border-light pt-3">
                      <p className="flex items-start gap-1.5 text-xs text-content-tertiary">
                        <ShieldCheck size={14} className="mt-px shrink-0 text-semantic-success" />
                        <span>
                          {offlineReadiness?.local_only
                            ? t('common.local_processing', { defaultValue: '100% Local Processing · Your files never leave your computer' })
                            : t('dwg_takeoff.processed_on_your_server', { defaultValue: 'Processed on your OpenConstructionERP server · never sent to third parties' })}
                        </span>
                      </p>
                      <a
                        href="https://github.com/datadrivenconstruction/cad2data-Revit-IFC-DWG-DGN-pipeline-with-conversion-validation-qto"
                        target="_blank"
                        rel="noopener noreferrer"
                        className="ms-5 inline-block text-2xs text-content-quaternary hover:text-content-secondary hover:underline"
                      >
                        {t('common.powered_by_cad2data', { defaultValue: 'Powered by DDC Converters 2.0' })}
                      </a>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          ) : isNeedsConversion ? (
            <NeedsConversionCard
              drawingName={selectedDrawingFromList?.name || selectedDrawingFromList?.filename || ''}
              filename={selectedDrawingFromList?.filename || ''}
              converterAvailable={!!offlineReadiness?.converter_available}
              onConverted={() => {
                // The converter just installed. The backend has no in-place
                // reconvert endpoint, so the user re-picks the file. The old
                // row is kept: deleting it would also delete every earlier
                // version of the drawing, which only the confirmed Delete may do.
                setShowUpload(true);
              }}
              onUploadAnother={uploadReason ? undefined : () => setShowUpload(true)}
              onDelete={canDelete ? () => setConfirmDeleteId(selectedDrawingId) : undefined}
            />
          ) : isConverting ? (
            <ConversionProgressCard
              drawingName={selectedDrawingFromList?.name || selectedDrawingFromList?.filename || ''}
              filename={selectedDrawingFromList?.filename || ''}
              status={drawingStatus}
              startedAt={dwgConversionStartedAt}
              stageId={stageFromServer((liveDrawing?.metadata ?? selectedDrawingFromList?.metadata)?.conversion_stage as string | undefined)}
              limitS={(selectedDrawingFromList?.metadata?.conversion_timeout_s as number | undefined) ?? null}
              drawingId={selectedDrawingId}
              sizeBytes={selectedDrawingFromList?.size_bytes ?? liveDrawing?.size_bytes ?? null}
              onCancel={() => setConfirmDeleteId(selectedDrawingId)}
            />
          ) : isErrorStatus ? (
            <ConversionErrorCard
              drawingName={selectedDrawingFromList?.name || selectedDrawingFromList?.filename || ''}
              message={drawingErrorMessage}
              errorCode={drawingErrorCode}
              converterError={drawingConverterError}
              onRetry={() => {
                // Re-runs the conversion from the stored file. When the server
                // cannot (file gone, row no longer failed) the upload modal
                // opens instead. The failed row is kept: deleting it would also
                // delete every earlier version of the drawing without asking.
                const id = selectedDrawingId!;
                retryDrawingConversion(id)
                  .then(() => {
                    queryClient.invalidateQueries({ queryKey: ['dwg-drawing', id] });
                    queryClient.invalidateQueries({ queryKey: ['dwg-drawings', projectId] });
                  })
                  .catch(() => setShowUpload(true));
              }}
              onDelete={canDelete ? () => setConfirmDeleteId(selectedDrawingId) : undefined}
            />
          ) : isEmptyStatus ? (
            <ConversionEmptyCard
              drawingName={selectedDrawingFromList?.name || selectedDrawingFromList?.filename || ''}
              message={drawingErrorMessage}
              onDelete={canDelete ? () => setConfirmDeleteId(selectedDrawingId) : undefined}
              onUploadAnother={uploadReason ? undefined : () => setShowUpload(true)}
            />
          ) : loadingEntities ? (
            <div className="flex flex-1 items-center justify-center bg-surface-secondary" role="status" aria-live="polite">
              <div className="flex flex-col items-center gap-3 max-w-sm w-full px-6">
                <Loader2 size={24} className="animate-spin text-oe-blue" />
                <p className="text-sm text-content-secondary">
                  {t('dwg_takeoff.loading_drawing', { defaultValue: 'Loading drawing…' })}
                </p>
                <ViewerLoadProgress progress={entityLoad} />
                <UploadProgressInline />
              </div>
            </div>
          ) : (
            <>
            <div className="relative flex-1 min-h-0" data-dwg-viewer-root>
              {unresolvedXrefs.length > 0 && (
                <div
                  className="absolute inset-x-3 top-3 z-20 rounded-md border border-semantic-warning/40 bg-semantic-warning-bg px-3 py-2 text-2xs text-semantic-warning shadow"
                  role="status"
                  data-testid="dwg-xref-notice"
                >
                  <div className="font-semibold">
                    {t('dwg_takeoff.xref_notice_title', {
                      defaultValue: 'This drawing references external files',
                    })}
                  </div>
                  <div className="mt-0.5 leading-snug">
                    {t('dwg_takeoff.xref_notice_body', {
                      defaultValue:
                        'Not loaded: {{names}}. Their content is missing from the canvas and from the quantities. Bind the references in your CAD application (XREF, Bind) and upload the drawing again, or upload the referenced drawings separately.',
                      names: fmtList(
                        unresolvedXrefs
                          .slice(0, 8)
                          .map((x) => (x.path ? `${x.name} (${x.path.split(/[\\/]/).pop()})` : x.name)),
                      ),
                    })}
                  </div>
                </div>
              )}
              <DxfViewer
                key={`${selectedDrawingId}:${selectedLayout ?? 'default'}`}
                entities={viewerEntities}
                blockDefs={blockDefs}
                annotations={visibleAnnotations}
                visibleLayers={canvasVisibleLayers}
                activeTool={activeTool}
                activeColor={activeColor}
                selectedEntityIds={selectedEntityIds}
                hiddenEntityIds={hiddenEntityIds}
                selectedAnnotationId={selectedAnnotationId}
                drawingScale={effectiveScale}
                snapModes={snapModes}
                onSelectEntity={handleSelectEntity}
                onSelectAnnotation={setSelectedAnnotationId}
                onEntityContextMenu={handleEntityContextMenu}
                onAnnotationCreated={handleAnnotationCreated}
                onCalibrationPoint={handleCalibrationPoint}
                calibration={
                  calibration
                    ? { unitsPerPixel: calibration.unitsPerPixel, unit: calibration.unit }
                    : null
                }
                calibrationOverlay={{
                  pointA:
                    calibStep === 2 || calibStep === 3
                      ? calibPointA
                      : calibStep === 0 && calibration?.pointA
                        ? { x: calibration.pointA[0], y: calibration.pointA[1] }
                        : null,
                  pointB:
                    calibStep === 3
                      ? calibPointB
                      : calibStep === 0 && calibration?.pointB
                        ? { x: calibration.pointB[0], y: calibration.pointB[1] }
                        : null,
                }}
                searchBoxes={searchBoxes}
                activeSearchBox={activeMatch ? activeMatch.box : null}
                focusTarget={findFocusTarget}
                regionMode={chatRegionArmed}
                onRegionSelected={finishChatRegion}
                onRegionCancel={cancelChatRegion}
                regionOutline={chatRegionOutline}
                textDisplay={textDisplay}
                showLineWeights={showLineWeights}
                ghostShapes={chatGhosts}
                focusedGhostKey={focusedGhost}
                onGhostClick={(g) => useDocumentChatStore.getState().focusPreview(ghostKey(g))}
                highlightEntityIds={chatHighlightIds}
              />

              {/* Onion-skin overlay (Item 17) - a dim wash over the current
                  revision while the compare drawer's overlay toggle is on,
                  so the user gets a visual "what changed" hint without us
                  reaching into the canvas render loop. Pointer-events none so
                  it never steals clicks from the viewer. */}
              {compareOverlay.enabled && (
                <div
                  aria-hidden="true"
                  data-testid="dwg-onion-skin"
                  className="pointer-events-none absolute inset-0 z-[5] bg-oe-blue/20 mix-blend-multiply transition-opacity"
                  style={{ opacity: compareOverlay.opacity }}
                />
              )}

              {/* Two-click calibration dialog. Step 0 = hidden. Steps 1/2
                  render a non-blocking banner; step 3 is a centered modal. */}
              <CalibrationDialog
                step={calibStep}
                pointA={calibPointA ? [calibPointA.x, calibPointA.y] : null}
                pointB={calibPointB ? [calibPointB.x, calibPointB.y] : null}
                onConfirm={handleCalibrationConfirm}
                onCancel={handleCalibrationCancel}
              />

              {/* Find-text bar - top-center overlay, parity with the PDF
                  takeoff "find on sheet". Highlights every TEXT/MTEXT hit and
                  zooms to the active one; the result list jumps on click. */}
              {findOpen && (
                <div
                  className="absolute top-3 left-1/2 z-20 flex -translate-x-1/2 flex-col items-stretch gap-1"
                  data-testid="dwg-find-bar"
                >
                  <div className="flex h-9 items-center gap-1 rounded-xl border border-border-light bg-surface-elevated pe-1 ps-2.5 shadow-md">
                    <Search size={14} className="shrink-0 text-content-tertiary" />
                    <input
                      ref={findInputRef}
                      value={findQuery}
                      onChange={(e) => setFindQuery(e.target.value)}
                      onKeyDown={handleFindKeyDown}
                      placeholder={t('dwg_takeoff.find_placeholder', { defaultValue: 'Find text…' })}
                      className="h-7 w-44 bg-transparent px-1 text-sm text-content-primary outline-none placeholder:text-content-quaternary"
                      data-testid="dwg-find-input"
                      spellCheck={false}
                      autoComplete="off"
                    />
                    <span
                      className="min-w-[52px] text-center text-xs tabular-nums text-content-tertiary"
                      data-testid="dwg-find-count"
                    >
                      {textMatches.length > 0
                        ? `${safeMatchIdx + 1} / ${textMatches.length}`
                        : findQuery.trim()
                          ? t('dwg_takeoff.find_none', { defaultValue: 'No results' })
                          : ''}
                    </span>
                    <button
                      type="button"
                      onClick={prevMatch}
                      disabled={textMatches.length === 0}
                      className="flex h-7 w-7 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
                      title={t('dwg_takeoff.find_prev', { defaultValue: 'Previous (Shift+Enter)' })}
                      aria-label={t('dwg_takeoff.find_prev', { defaultValue: 'Previous (Shift+Enter)' })}
                      data-testid="dwg-find-prev"
                    >
                      <ChevronUp size={14} />
                    </button>
                    <button
                      type="button"
                      onClick={nextMatch}
                      disabled={textMatches.length === 0}
                      className="flex h-7 w-7 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
                      title={t('dwg_takeoff.find_next', { defaultValue: 'Next (Enter)' })}
                      aria-label={t('dwg_takeoff.find_next', { defaultValue: 'Next (Enter)' })}
                      data-testid="dwg-find-next"
                    >
                      <ChevronDown size={14} />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setFindOpen(false);
                        setFindQuery('');
                      }}
                      className="flex h-7 w-7 items-center justify-center rounded-lg text-content-secondary hover:bg-surface-secondary"
                      title={t('common.close', { defaultValue: 'Close' })}
                      aria-label={t('common.close', { defaultValue: 'Close' })}
                      data-testid="dwg-find-close"
                    >
                      <X size={14} />
                    </button>
                  </div>
                  {textMatches.length > 0 && (
                    <div
                      className="max-h-44 w-full overflow-y-auto rounded-xl border border-border-light bg-surface-elevated p-1 shadow-md"
                      data-testid="dwg-find-results"
                    >
                      {textMatches.map((m, i) => (
                        <button
                          key={m.entityId}
                          type="button"
                          onClick={() => gotoMatch(i)}
                          className={clsx(
                            'block w-full truncate rounded-lg px-2 py-1 text-left text-xs',
                            i === safeMatchIdx
                              ? 'bg-oe-blue/10 font-medium text-oe-blue'
                              : 'text-content-secondary hover:bg-surface-secondary',
                          )}
                          data-testid="dwg-find-result-row"
                        >
                          {m.snippet}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {/* Floating entity info popup (shared ElementInfoPopover) -
                  only shown for a single-entity click, hidden during
                  multi-select to keep the screen readable. */}
              {selectedEntity && entityPopup && activeTool === 'select'
                && selectedEntityIds.size === 1 && (
                <ElementInfoPopover
                  element={toDWGElementPayload(selectedEntity, effectiveScale, {
                    calculatePerimeter,
                    calculateArea,
                    calculateDistance,
                  })}
                  style={{
                    position: 'absolute',
                    left: Math.min(entityPopup.x + 16, (document.documentElement.clientWidth || 800) - 360),
                    top: Math.min(entityPopup.y + 16, (document.documentElement.clientHeight || 600) - 320),
                  }}
                  onClose={() => setEntityPopup(null)}
                  onLinkToBOQ={(elementId) => {
                    setEntityPopup(null);
                    handleOpenLinkToBoq(elementId);
                  }}
                />
              )}

              {/* Right-click context menu (RFC 11 §4.4) */}
              {contextMenu && (
                <DwgContextMenu
                  screenX={contextMenu.screenX}
                  screenY={contextMenu.screenY}
                  selectionSize={selectedEntityIds.size}
                  onHide={() => handleHideEntities(Array.from(selectedEntityIds))}
                  onIsolate={() => handleIsolateEntities(Array.from(selectedEntityIds))}
                  onLink={() => {
                    setContextMenu(null);
                    handleOpenLinkToBoq(contextMenu.entityId);
                  }}
                  onSaveAsGroup={handleSaveSelectionAsGroup}
                  onCreateTask={() => {
                    setContextMenu(null);
                    if (!selectedDrawingId) return;
                    const ids = selectedEntityIds.size > 0
                      ? Array.from(selectedEntityIds)
                      : [contextMenu.entityId];
                    const primary = entities.find((e) => e.id === ids[0]);
                    setCreateTaskFor({
                      entityIds: ids,
                      drawingId: selectedDrawingId,
                      entityLabel: primary
                        ? `${primary.type} · ${primary.layer}`
                        : undefined,
                    });
                  }}
                  onLinkSchedule={() => {
                    setContextMenu(null);
                    if (!selectedDrawingId) return;
                    const ids = selectedEntityIds.size > 0
                      ? Array.from(selectedEntityIds)
                      : [contextMenu.entityId];
                    const primary = entities.find((e) => e.id === ids[0]);
                    setLinkActivityFor({
                      entityIds: ids,
                      drawingId: selectedDrawingId,
                      entityLabel: primary
                        ? `${primary.type} · ${primary.layer}`
                        : undefined,
                    });
                  }}
                  onLinkDocument={() => {
                    setContextMenu(null);
                    if (!selectedDrawingId) return;
                    const ids = selectedEntityIds.size > 0
                      ? Array.from(selectedEntityIds)
                      : [contextMenu.entityId];
                    const primary = entities.find((e) => e.id === ids[0]);
                    setLinkDocumentFor({
                      entityIds: ids,
                      drawingId: selectedDrawingId,
                      entityLabel: primary
                        ? `${primary.type} · ${primary.layer}`
                        : undefined,
                    });
                  }}
                  onLinkRequirement={() => {
                    setContextMenu(null);
                    if (!selectedDrawingId) return;
                    const ids = selectedEntityIds.size > 0
                      ? Array.from(selectedEntityIds)
                      : [contextMenu.entityId];
                    const primary = entities.find((e) => e.id === ids[0]);
                    setLinkRequirementFor({
                      entityIds: ids,
                      drawingId: selectedDrawingId,
                      entityLabel: primary
                        ? `${primary.type} · ${primary.layer}`
                        : undefined,
                    });
                  }}
                  onClose={() => setContextMenu(null)}
                />
              )}

              {/* Right-docked BOQ-link picker panel - mirrors the PDF takeoff
                  picker pattern but slides in from the right edge of the
                  canvas. */}
              {linkingEntityId && selectedEntity && (() => {
                const measurement = linkMeasurementFor(selectedEntity);
                const groupBooking =
                  selectedEntityIds.size > 1
                    ? groupBookingQuantity(aggregateEntities(selectedEntities, effectiveScale), selectedEntityIds.size)
                    : null;
                const alreadyLinked = annotations.find(
                  (a) => a.type === 'text_pin'
                    && (a.metadata as Record<string, unknown> | undefined)?.['dwg_entity_id']
                      === selectedEntity.id
                    && a.linked_boq_position_id,
                );
                return (
                  <div className="absolute top-3 right-3 z-20 flex flex-col w-80 max-h-[calc(100%-1.5rem)] rounded-xl border border-border-light bg-surface-elevated text-content-secondary shadow-md">
                    {/* Header */}
                    <div className="flex items-center justify-between px-3 py-2 border-b border-border-light">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-content-secondary">
                        <Link2 size={14} className="text-oe-blue" />
                        {alreadyLinked
                          ? t('dwg_takeoff.relink_title', { defaultValue: 'Linked - pick new' })
                          : t('dwg_takeoff.link_to_boq_title', { defaultValue: 'Link to BOQ position' })}
                      </div>
                      <button
                        onClick={() => setLinkingEntityId(null)}
                        aria-label={t('common.close', { defaultValue: 'Close' })}
                        title={t('common.close', { defaultValue: 'Close' })}
                        className="text-content-secondary hover:text-content-primary transition-colors"
                      >
                        <X size={14} />
                      </button>
                    </div>

                    <div className="flex-1 overflow-y-auto p-3 space-y-2">
                      {/* Already-linked badge */}
                      {alreadyLinked && (
                        <div className="flex items-center gap-1.5 rounded-sm bg-semantic-success/40 border border-semantic-success/40 px-2 py-1 text-2xs">
                          <Link2 size={12} className="text-semantic-success shrink-0" />
                          <span className="text-semantic-success truncate">
                            {t('dwg_takeoff.already_linked', { defaultValue: 'Already linked to a BOQ position' })}
                          </span>
                        </div>
                      )}

                      {/* Entity summary */}
                      <div className="rounded-sm bg-surface-secondary border border-border-light p-2 text-2xs space-y-0.5">
                        <div className="flex justify-between">
                          <span className="text-content-secondary">{t('dwg_takeoff.prop_type', 'Type')}</span>
                          <span className="font-mono text-content-secondary">{selectedEntity.type}</span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-content-secondary">{t('dwg_takeoff.prop_layer', 'Layer')}</span>
                          <span className="font-mono text-content-secondary truncate ml-2">{selectedEntity.layer}</span>
                        </div>
                        {measurement && (
                          <div className="flex justify-between">
                            <span className="text-content-secondary">
                              {measurement.kind === 'area'
                                ? t('dwg_takeoff.area', 'Area')
                                : measurement.kind === 'radius'
                                  ? t('dwg_takeoff.prop_radius', 'Radius')
                                  : t('dwg_takeoff.length', { defaultValue: 'Length' })}
                            </span>
                            <span className="font-mono font-semibold text-oe-blue">
                              {formatLinkQuantity(measurement.value)} {measurement.unit}
                            </span>
                          </div>
                        )}
                      </div>

                      {/* Project + BOQ dropdowns */}
                      <div className="grid grid-cols-2 gap-1.5">
                        <select
                          value={linkPickerProjectId}
                          onChange={(e) => handlePickerProjectChange(e.target.value)}
                          className="oe-select-sm"
                        >
                          <option value="">
                            {t('dwg_takeoff.pick_project', { defaultValue: '- project -' })}
                          </option>
                          {linkPickerProjects.map((p) => (
                            <option key={p.id} value={p.id}>{p.name}</option>
                          ))}
                        </select>
                        <select
                          value={linkPickerBoqId}
                          onChange={(e) => handlePickerBoqChange(e.target.value)}
                          disabled={!linkPickerProjectId || linkBoqsLoading}
                          className="oe-select-sm"
                        >
                          <option value="">
                            {linkBoqsLoading
                              ? t('common.loading', 'Loading...')
                              : t('dwg_takeoff.pick_boq', { defaultValue: '- BOQ -' })}
                          </option>
                          {linkPickerBoqs.map((b) => (
                            <option key={b.id} value={b.id}>{b.name}</option>
                          ))}
                        </select>
                      </div>

                      {/* Mode switch */}
                      <div className="flex gap-1 text-2xs">
                        <button
                          type="button"
                          onClick={() => setLinkPickerMode('pick')}
                          className={clsx(
                            'flex-1 px-2 py-1 rounded-sm font-medium transition-colors',
                            linkPickerMode === 'pick'
                              ? 'bg-oe-blue text-white'
                              : 'bg-surface-tertiary text-content-secondary hover:bg-surface-secondary',
                          )}
                        >
                          {t('dwg_takeoff.mode_pick', { defaultValue: 'Pick existing' })}
                        </button>
                        <button
                          type="button"
                          onClick={() => setLinkPickerMode('create')}
                          disabled={!linkPickerBoqId}
                          className={clsx(
                            'flex-1 px-2 py-1 rounded-sm font-medium transition-colors disabled:opacity-50',
                            linkPickerMode === 'create'
                              ? 'bg-oe-blue text-white'
                              : 'bg-surface-tertiary text-content-secondary hover:bg-surface-secondary',
                          )}
                        >
                          {t('dwg_takeoff.mode_create', { defaultValue: '+ Create new' })}
                        </button>
                      </div>

                      {linkPickerMode === 'pick' ? (
                        !linkPickerBoqId ? (
                          <p className="text-2xs text-content-secondary py-2 text-center">
                            {t('dwg_takeoff.link_need_project_boq', {
                              defaultValue: 'Pick a project and BOQ above.',
                            })}
                          </p>
                        ) : linkPositionsLoading ? (
                          <div className="flex items-center justify-center gap-1.5 py-3">
                            <Loader2 size={12} className="animate-spin text-oe-blue" />
                            <span className="text-2xs text-content-secondary">
                              {t('common.loading', 'Loading...')}
                            </span>
                          </div>
                        ) : linkBoqPositions.every(isSectionHeader) ? (
                          <p className="text-2xs text-content-secondary py-2 text-center">
                            {t('dwg_takeoff.link_boq_empty', {
                              defaultValue: 'BOQ is empty - switch to "Create new".',
                            })}
                          </p>
                        ) : (
                          <>
                            <input
                              type="text"
                              value={linkPickerSearch}
                              onChange={(e) => setLinkPickerSearch(e.target.value)}
                              placeholder={t('dwg_takeoff.link_search_placeholder', {
                                defaultValue: 'Search ordinal or description...',
                              })}
                              className="oe-input-sm w-full"
                            />
                            <div className="max-h-56 overflow-y-auto space-y-0.5">
                              {linkBoqPositions
                                .filter((p) => !isSectionHeader(p))
                                .filter((p) => {
                                  if (!linkPickerSearch) return true;
                                  const q = linkPickerSearch.toLowerCase();
                                  return (
                                    (p.ordinal || '').toLowerCase().includes(q) ||
                                    (p.description || '').toLowerCase().includes(q)
                                  );
                                })
                                .slice(0, 100)
                                .map((pos) => (
                                  <button
                                    key={pos.id}
                                    type="button"
                                    onClick={() => {
                                      if (selectedEntityIds.size > 1) {
                                        handleLinkGroupToPosition(pos);
                                      } else {
                                        handleLinkToPosition(selectedEntity.id, pos);
                                      }
                                    }}
                                    disabled={linkingInProgress}
                                    className="w-full text-left px-2 py-1 rounded-sm text-2xs hover:bg-oe-blue/10 transition-colors flex items-center gap-1.5 disabled:opacity-50"
                                  >
                                    <span className="font-mono text-oe-blue shrink-0">
                                      {pos.ordinal}
                                    </span>
                                    <span className="text-content-secondary truncate flex-1">
                                      {pos.description}
                                    </span>
                                    <span className="text-content-secondary shrink-0 text-2xs">
                                      {pos.unit}
                                    </span>
                                  </button>
                                ))}
                            </div>
                          </>
                        )
                      ) : (
                        /* Create new position */
                        <div className="rounded-sm bg-surface-secondary border border-border-light p-2 space-y-1.5">
                          <div className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-2xs">
                            <span className="text-content-secondary">
                              {t('dwg_takeoff.description', { defaultValue: 'Description' })}:
                            </span>
                            <span className="text-content-secondary truncate">
                              {t('dwg_takeoff.position_default_desc', {
                                defaultValue: 'From DWG: {{layer}}',
                                layer: selectedEntity.layer,
                              })}
                            </span>
                            <span className="text-content-secondary">
                              {t('dwg_takeoff.quantity', { defaultValue: 'Quantity' })}:
                            </span>
                            <span className="text-content-secondary font-mono">
                              {groupBooking
                                ? `${formatLinkQuantity(groupBooking.quantity)} ${groupBooking.unit}`
                                : measurement
                                ? `${formatLinkQuantity(measurement.value)} ${measurement.unit}`
                                : `0 ${normalizeUnit('pcs')}`}
                            </span>
                          </div>
                          <div className="text-2xs">
                            <span className="text-content-secondary">
                              {t('boq.section', { defaultValue: 'Section' })}:
                            </span>
                            <BillRowPicker
                              options={sectionOptions(linkBoqPositions)}
                              value={linkPickerSectionId}
                              onChange={setLinkPickerSectionId}
                              noneLabel={t('boq.no_section', { defaultValue: 'No section (top level)' })}
                              ariaLabel={t('boq.section', { defaultValue: 'Section' })}
                              testId="dwg-link-section"
                              inlineList
                              className="mt-0.5"
                            />
                          </div>
                          <button
                            type="button"
                            onClick={() =>
                              selectedEntityIds.size > 1
                                ? handleCreateBoqFromGroup({ boqId: linkPickerBoqId, sectionId: linkPickerSectionId })
                                : handleCreateAndLink(selectedEntity.id)
                            }
                            disabled={linkingInProgress || !linkPickerBoqId}
                            className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-sm text-2xs font-semibold bg-oe-blue text-white hover:bg-oe-blue-hover disabled:opacity-50 transition-colors"
                          >
                            {linkingInProgress && <Loader2 size={12} className="animate-spin" />}
                            {t('dwg_takeoff.create_and_link', {
                              defaultValue: 'Create position & link',
                            })}
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })()}
            </div>
            {/* ── Sheet thumbnail strip (Goal 2) ──────────────────────
                 Bottom of the viewer, above the drawings filmstrip.
                 Hidden automatically when the DWG has only one layout.
                 Clicking a thumbnail switches the layout without losing
                 the current tool; calibration is keyed by layout so the
                 scale swaps in/out with the sheet. */}
            <SheetStrip
              layouts={layouts}
              entities={entities}
              activeLayout={selectedLayout}
              onLayoutChange={setPickedLayout}
              entityCountByLayout={entityCountByLayout}
            />
            </>
          )}
        </div>

        {/* ── Right Panel: Layers / Annotations / Properties ───── */}
        {selectedDrawingId && !mobilePanelOpen && (
          <button
            type="button"
            onClick={() => setMobilePanelOpen(true)}
            className="md:hidden fixed bottom-24 right-3 z-dropdown flex items-center gap-1.5 rounded-full border border-border-light bg-surface-elevated px-3 py-2 text-xs font-medium text-content-primary shadow-lg"
            aria-label={t('dwg_takeoff.open_side_panel', { defaultValue: 'Layers and details' })}
          >
            <PanelRightOpen size={14} />
            {t('dwg_takeoff.open_side_panel', { defaultValue: 'Layers and details' })}
          </button>
        )}
        {selectedDrawingId && (
          <div
            className={clsx(
              'w-72 lg:w-80 flex-shrink-0 flex-col border-l border-border-light bg-surface-primary text-content-primary',
              mobilePanelOpen
                ? 'flex fixed inset-y-0 right-0 z-drawer w-[85vw] max-w-xs md:static md:z-auto md:w-72'
                : chatDock.showLedger ? 'hidden md:flex' : 'hidden',
            )}
          >
            {mobilePanelOpen && (
              <button
                type="button"
                onClick={() => setMobilePanelOpen(false)}
                className="md:hidden flex items-center justify-end gap-1.5 border-b border-border-light px-3 py-2 text-xs font-medium text-content-secondary"
                aria-label={t('dwg_takeoff.close_side_panel', { defaultValue: 'Back to the drawing' })}
              >
                <PanelRightClose size={14} />
                {t('dwg_takeoff.close_side_panel', { defaultValue: 'Back to the drawing' })}
              </button>
            )}
            {/* Group aggregation panel (RFC 11 §4.5) - visible when 2+ entities selected */}
            {selectedEntityIds.size > 1 && (
              <div
                className="border-b border-border-light px-3 py-2.5 bg-semantic-warning/20"
                data-testid="dwg-group-panel"
              >
                <div className="flex items-center justify-between mb-1.5">
                  <div className="flex items-center gap-1.5">
                    <Sigma size={14} className="text-semantic-warning" />
                    <span className="text-2xs font-semibold text-content-primary">
                      {t('dwg_takeoff.group_selection', { defaultValue: 'Group selection' })}
                    </span>
                    <span className="text-2xs text-content-tertiary tabular-nums">
                      ({selectedEntityIds.size})
                    </span>
                  </div>
                  <button
                    onClick={() => { setSelectedEntityIds(new Set()); setEntityPopup(null); }}
                    className="text-content-tertiary hover:text-content-primary"
                    title={t('dwg_takeoff.clear_selection', { defaultValue: 'Clear selection' })}
                    aria-label={t('dwg_takeoff.clear_selection', { defaultValue: 'Clear selection' })}
                  >
                    <X size={12} />
                  </button>
                </div>
                <div
                  className="grid grid-cols-3 gap-1.5 text-2xs"
                  data-testid="dwg-group-aggregate"
                >
                  <div>
                    <div
                      className="font-semibold text-content-primary tabular-nums"
                      data-testid="dwg-group-area"
                    >
                      {selectionAggregate.area > 0
                        ? fmtFixed(q.convert(selectionAggregate.area, 'm²').value, 2) : '—'}
                    </div>
                    <div className="text-content-tertiary text-2xs uppercase">
                      {t('dwg_takeoff.area', 'Area')} {q.unitFor('m²')}
                    </div>
                  </div>
                  <div>
                    <div
                      className="font-semibold text-content-primary tabular-nums"
                      data-testid="dwg-group-perimeter"
                    >
                      {selectionAggregate.perimeter > 0
                        ? fmtFixed(q.convert(selectionAggregate.perimeter, 'm').value, 2) : '—'}
                    </div>
                    <div className="text-content-tertiary text-2xs uppercase">
                      {t('dwg_takeoff.perimeter', 'Perimeter')} {q.unitFor('m')}
                    </div>
                  </div>
                  <div>
                    <div
                      className="font-semibold text-content-primary tabular-nums"
                      data-testid="dwg-group-length"
                    >
                      {selectionAggregate.length > 0
                        ? fmtFixed(q.convert(selectionAggregate.length, 'm').value, 2) : '—'}
                    </div>
                    <div className="text-content-tertiary text-2xs uppercase">
                      {t('dwg_takeoff.length', 'Length')} {q.unitFor('m')}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1.5 mt-2">
                  <button
                    onClick={() => handleCreateBoqFromGroup()}
                    disabled={linkingInProgress}
                    className="flex-1 flex items-center justify-center gap-1 rounded-md bg-oe-blue text-white text-2xs font-semibold px-2 py-1 hover:bg-oe-blue-dark transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                    data-testid="dwg-group-create-boq"
                    title={t('dwg_takeoff.group_to_boq_title', {
                      defaultValue: 'Book the group total as one BOQ position',
                    })}
                  >
                    <ListPlus size={12} aria-hidden />
                    {t('dwg_takeoff.add_n_to_boq', {
                      defaultValue: 'Add {{count}} to BOQ',
                      count: selectedEntityIds.size,
                    })}
                  </button>
                  <button
                    onClick={handleSaveSelectionAsGroup}
                    className="flex items-center justify-center rounded-md border border-border-medium bg-surface-secondary text-content-primary text-2xs px-2 py-1 hover:bg-surface-tertiary transition-colors"
                    title={t('dwg_takeoff.save_as_group', { defaultValue: 'Save as group' })}
                    aria-label={t('dwg_takeoff.save_as_group', { defaultValue: 'Save as group' })}
                    data-testid="dwg-group-save"
                  >
                    <FolderPlus size={12} />
                  </button>
                </div>
              </div>
            )}

            {/* Hidden-entities toolbar */}
            {hiddenEntityIds.size > 0 && (
              <div className="flex items-center justify-between border-b border-border-light bg-surface-secondary/60 px-3 py-1.5">
                <span className="text-2xs text-content-tertiary flex items-center gap-1">
                  <EyeOff size={12} />
                  {t('dwg_takeoff.hidden_count', {
                    defaultValue: '{{count}} hidden',
                    count: hiddenEntityIds.size,
                  })}
                </span>
                <button
                  onClick={handleShowAllEntities}
                  className="text-2xs font-medium text-oe-blue hover:text-oe-blue/80 flex items-center gap-0.5"
                >
                  <Eye size={12} />
                  {t('dwg_takeoff.show_all', { defaultValue: 'Show all' })}
                </button>
              </div>
            )}

            {/* Summary bar - totals across current drawing */}
            {(entities.length > 0 || annotations.length > 0) && (() => {
              // Same real-world values the canvas labels show (takeoff-totals).
              const areaSum = manualTotals.area;
              const distSum = manualTotals.length;
              const handleExportCsv = () => {
                const rows = [
                  ['type', 'text', 'value', 'unit', 'linked_boq_position_id'].join(','),
                  ...annotations.map((a) => {
                    // Real-world values, the same the canvas and list show.
                    const real = annotationRealValue(a, effectiveScale, calibrationScale);
                    const scaled = real == null ? '' : real.toFixed(3);
                    return [
                      a.type,
                      JSON.stringify(a.text ?? ''),
                      scaled,
                      exportUnitLabel(a.measurement_unit),
                      a.linked_boq_position_id ?? '',
                    ].join(',');
                  }),
                ];
                const blob = new Blob([rows.join('\n')], { type: 'text/csv;charset=utf-8' });
                const url = URL.createObjectURL(blob);
                const link = document.createElement('a');
                link.href = url;
                link.download = `annotations-${selectedDrawingId?.slice(0, 8) ?? 'dwg'}.csv`;
                link.click();
                URL.revokeObjectURL(url);
                addToast({ type: 'success', title: t('dwg_takeoff.csv_exported', 'Measurements exported') });
              };
              return (
                <div className="border-b border-border-light px-3 py-2 bg-surface-secondary/40">
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="oe-overline">
                      {t('dwg_takeoff.summary', 'Summary')}
                    </span>
                    <button
                      onClick={handleExportCsv}
                      disabled={annotations.length === 0}
                      className="text-2xs font-medium text-oe-blue hover:text-oe-blue/80 disabled:text-content-quaternary disabled:cursor-not-allowed"
                      title={t('dwg_takeoff.export_csv', 'Export measurements as CSV')}
                    >
                      {t('dwg_takeoff.export_csv_short', 'Export CSV')}
                    </button>
                  </div>
                  <div className="grid grid-cols-3 gap-1.5 text-2xs">
                    <div>
                      <div className="font-semibold text-content-primary tabular-nums">{entities.length}</div>
                      <div className="text-content-tertiary text-2xs uppercase">{t('dwg_takeoff.entities', 'Entities')}</div>
                    </div>
                    <div>
                      <div className="font-semibold text-content-primary tabular-nums">{areaSum > 0 ? fmtFixed(q.convert(areaSum, 'm²').value, 1) : '—'}</div>
                      <div className="text-content-tertiary text-2xs uppercase">{q.unitFor('m²')}</div>
                    </div>
                    <div>
                      <div className="font-semibold text-content-primary tabular-nums">{distSum > 0 ? fmtFixed(q.convert(distSum, 'm').value, 1) : '—'}</div>
                      <div className="text-content-tertiary text-2xs uppercase">{q.unitFor('m')}</div>
                    </div>
                  </div>
                </div>
              );
            })()}

            {/* Tab bar - stacked icon + label so five tabs fit cleanly in
                a narrow side panel without the text overlapping the icon.
                Short labels + tooltips keep it readable at ~320-360 px. */}
            <div className="flex border-b border-border-light px-1" role="tablist" aria-label={t('dwg_takeoff.inspector', { defaultValue: 'Inspector' })}>
              {(
                [
                  { id: 'layers' as const, icon: Layers, labelKey: 'dwg_takeoff.tab_layers_short', fallback: 'Layers', titleKey: 'dwg_takeoff.layers', titleFallback: 'Layers', count: visibleLayers.size > 0 ? visibleLayers.size : layers.length },
                  { id: 'annotations' as const, icon: MessageSquare, labelKey: 'dwg_takeoff.tab_annotations_short', fallback: 'Notes', titleKey: 'dwg_takeoff.annotations', titleFallback: 'Annotations', count: annotations.length },
                  { id: 'properties' as const, icon: Info, labelKey: 'dwg_takeoff.tab_properties_short', fallback: 'Props', titleKey: 'dwg_takeoff.properties', titleFallback: 'Properties', count: 0 },
                  { id: 'scale' as const, icon: Ruler, labelKey: 'dwg_takeoff.tab_scale_short', fallback: 'Scale', titleKey: 'dwg_takeoff.tab_scale', titleFallback: 'Drawing scale', count: 0 },
                  { id: 'summary' as const, icon: BarChart3, labelKey: 'dwg_takeoff.tab_summary_short', fallback: 'Sum', titleKey: 'dwg_takeoff.summary', titleFallback: 'Summary', count: 0 },
                ]
              ).map(({ id, icon: Icon, labelKey, fallback, titleKey, titleFallback, count }) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={rightTab === id}
                  onClick={() => setRightTab(id)}
                  title={t(titleKey, titleFallback)}
                  className={clsx(
                    'relative flex flex-1 min-w-0 flex-col items-center justify-center gap-1 py-2 px-1 text-2xs font-medium leading-none transition-colors',
                    "after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:rounded-full after:content-['']",
                    rightTab === id
                      ? 'text-oe-blue after:bg-oe-blue'
                      : 'text-content-tertiary hover:text-content-primary',
                  )}
                  data-testid={`dwg-right-tab-${id}`}
                >
                  <Icon size={14} />
                  <span className="flex items-center gap-0.5 truncate">
                    <span className="truncate">{t(labelKey, fallback)}</span>
                    {count > 0 && (
                      <span className="text-2xs tabular-nums opacity-60">
                        ({count})
                      </span>
                    )}
                  </span>
                </button>
              ))}
            </div>

            <div className="flex-1 overflow-y-auto p-3">
              {rightTab === 'layers' && (
                <>
                  <LayerPanel
                    layers={layers}
                    visibleLayers={visibleLayers}
                    onToggleLayer={handleToggleLayer}
                    onShowAll={handleShowAllLayers}
                    onHideAll={handleHideAllLayers}
                  />
                  <EntityNameFilter
                    entities={filteredEntities}
                    visibleNames={visibleNames}
                    onToggleName={handleToggleName}
                    onShowAllNames={handleShowAllNames}
                    onHideAllNames={handleHideAllNames}
                  />
                </>
              )}

              {rightTab === 'annotations' && (
                <div className="flex flex-col gap-2">
                  <h3 className="oe-card-title text-foreground">
                    {t('dwg_takeoff.annotations', 'Annotations')}
                    {annotations.length > 0 && (
                      <Badge variant="neutral" className="ml-2">
                        {annotations.length}
                      </Badge>
                    )}
                  </h3>
                  {annotations.length === 0 ? (
                    <p className="text-xs text-content-tertiary py-4 text-center">
                      {t('dwg_takeoff.no_annotations', 'No annotations yet. Use the toolbar to add measurements.')}
                    </p>
                  ) : (
                    annotations.map((ann) => (
                      <div
                        key={ann.id}
                        role="button"
                        tabIndex={0}
                        onClick={() => setSelectedAnnotationId(ann.id)}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setSelectedAnnotationId(ann.id);
                          }
                        }}
                        className={clsx(
                          'flex items-center gap-2 rounded px-2 py-1.5 text-xs text-left transition-colors cursor-pointer',
                          selectedAnnotationId === ann.id
                            ? 'bg-oe-blue/10 text-oe-blue'
                            : 'text-foreground hover:bg-surface-secondary',
                        )}
                      >
                        {(() => {
                          const AnnIcon = MEASURE_ICON[ann.type];
                          return AnnIcon ? (
                            <AnnIcon size={12} className="shrink-0" style={{ color: ann.color }} aria-hidden />
                          ) : (
                            <span
                              className="h-2.5 w-2.5 rounded-full flex-shrink-0"
                              style={{ backgroundColor: ann.color }}
                            />
                          );
                        })()}
                        <div className="flex-1 truncate">
                          <span className="font-medium">{dwgToolLabel(t, ann.type as DwgTool)}</span>
                          {ann.text && <span className="ml-1 text-content-tertiary">- {ann.text}</span>}
                          {ann.measurement_value != null && (() => {
                            // The real-world value the canvas label shows,
                            // restated in the user's measurement system.
                            const real = annotationRealValue(ann, effectiveScale, calibrationScale);
                            if (real == null) return null;
                            const dq = q.convert(real, ann.measurement_unit ?? 'm');
                            return (
                              <span className="ml-1 text-content-tertiary">
                                ({fmtFixed(dq.value, 2)} {dq.unit})
                              </span>
                            );
                          })()}
                        </div>
                        <AnnotationLinkedBadge linkedBoqPositionId={ann.linked_boq_position_id} />
                        <button
                          onClick={async (e) => {
                            e.stopPropagation();
                            const ok = await confirmAnnotDelete({
                              title: t('dwg_takeoff.confirm_delete_annotation', 'Delete annotation?'),
                              message: t('dwg_takeoff.confirm_delete_annotation_desc', 'This annotation will be permanently removed.'),
                              confirmLabel: t('common.delete', 'Delete'),
                              variant: 'danger',
                            });
                            if (ok) {
                              deleteAnnotationMutation.mutate({
                                id: ann.id,
                                snapshotForUndo: snapshotFrom(ann),
                              });
                            }
                          }}
                          aria-label={t('dwg_takeoff.delete_annotation', { defaultValue: 'Delete annotation' })}
                          title={t('dwg_takeoff.delete_annotation', { defaultValue: 'Delete annotation' })}
                          className="text-content-tertiary hover:text-semantic-error"
                        >
                          <Trash2 size={12} />
                        </button>
                      </div>
                    ))
                  )}
                </div>
              )}

              {rightTab === 'properties' && (
                <div className="flex flex-col gap-2">
                  <h3 className="oe-card-title text-foreground">
                    {t('dwg_takeoff.properties', 'Properties')}
                  </h3>
                  {selectedEntity ? (
                    <div className="space-y-2 text-xs">
                      <PropertyRow label={t('dwg_takeoff.prop_type', 'Type')} value={selectedEntity.type} />
                      <PropertyRow label={t('dwg_takeoff.prop_layer', 'Layer')} value={selectedEntity.layer} />
                      <PropertyRow label={t('dwg_takeoff.prop_color', 'Color')} value={String(selectedEntity.color)} />
                      <PropertyRow label={t('dwg_takeoff.prop_id', 'ID')} value={selectedEntity.id} />
                      {selectedEntity.start && (
                        <PropertyRow
                          label={t('dwg_takeoff.prop_position', 'Position')}
                          value={`(${fmtFixed(selectedEntity.start.x, 2)}, ${fmtFixed(selectedEntity.start.y, 2)})`}
                        />
                      )}
                      {selectedEntity.radius != null && (
                        <PropertyRow label={t('dwg_takeoff.prop_radius', 'Radius')} value={fmtFixed(selectedEntity.radius, 3)} />
                      )}
                      {selectedEntity.text && (
                        <PropertyRow label={t('dwg_takeoff.prop_text', 'Text')} value={selectedEntity.text} />
                      )}
                      {selectedEntity.block_name && (
                        <PropertyRow label={t('dwg_takeoff.prop_block', 'Block')} value={selectedEntity.block_name} />
                      )}

                      {/* ── Attach-to: cross-module link actions ────
                       *  Matches the BIM page's "+ New task / + Link
                       *  document / ..." affordances.  Lives above the
                       *  polyline measurements block so the actions are
                       *  discoverable before the user scrolls through
                       *  per-segment lengths. */}
                      {selectedDrawingId && (
                        <div className="mt-3 space-y-1.5">
                          <div className="font-semibold text-xs text-foreground border-b border-border pb-1">
                            {t('dwg_takeoff.attach_to', { defaultValue: 'Attach to' })}
                          </div>
                          <button
                            type="button"
                            onClick={() => handleOpenLinkToBoq(selectedEntity.id)}
                            className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-secondary px-2 py-1.5 text-left text-2xs text-content-primary hover:bg-surface-tertiary transition-colors"
                            data-testid="dwg-attach-boq"
                          >
                            <Link2 size={12} className="text-oe-blue shrink-0" />
                            <span className="flex-1">
                              {t('dwg_takeoff.attach_boq', { defaultValue: 'Link to BOQ' })}
                            </span>
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setCreateTaskFor({
                                entityIds: [selectedEntity.id],
                                drawingId: selectedDrawingId,
                                entityLabel: `${selectedEntity.type} · ${selectedEntity.layer}`,
                              })
                            }
                            className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-secondary px-2 py-1.5 text-left text-2xs text-content-primary hover:bg-surface-tertiary transition-colors"
                            data-testid="dwg-attach-task"
                          >
                            <ListChecks size={12} className="text-semantic-warning shrink-0" />
                            <span className="flex-1">
                              {t('dwg_takeoff.attach_task', { defaultValue: '+ New task' })}
                            </span>
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setLinkDocumentFor({
                                entityIds: [selectedEntity.id],
                                drawingId: selectedDrawingId,
                                entityLabel: `${selectedEntity.type} · ${selectedEntity.layer}`,
                              })
                            }
                            className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-secondary px-2 py-1.5 text-left text-2xs text-content-primary hover:bg-surface-tertiary transition-colors"
                            data-testid="dwg-attach-document"
                          >
                            <FileText size={12} className="text-violet-500 shrink-0" />
                            <span className="flex-1">
                              {t('dwg_takeoff.attach_document', { defaultValue: '+ Link document' })}
                            </span>
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setLinkActivityFor({
                                entityIds: [selectedEntity.id],
                                drawingId: selectedDrawingId,
                                entityLabel: `${selectedEntity.type} · ${selectedEntity.layer}`,
                              })
                            }
                            className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-secondary px-2 py-1.5 text-left text-2xs text-content-primary hover:bg-surface-tertiary transition-colors"
                            data-testid="dwg-attach-activity"
                          >
                            <CalendarDays size={12} className="text-semantic-success shrink-0" />
                            <span className="flex-1">
                              {t('dwg_takeoff.attach_activity', { defaultValue: '+ Link activity' })}
                            </span>
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setLinkRequirementFor({
                                entityIds: [selectedEntity.id],
                                drawingId: selectedDrawingId,
                                entityLabel: `${selectedEntity.type} · ${selectedEntity.layer}`,
                              })
                            }
                            className="w-full flex items-center gap-2 rounded-md border border-border bg-surface-secondary px-2 py-1.5 text-left text-2xs text-content-primary hover:bg-surface-tertiary transition-colors"
                            data-testid="dwg-attach-requirement"
                          >
                            <ClipboardCheck size={12} className="text-violet-500 shrink-0" />
                            <span className="flex-1">
                              {t('dwg_takeoff.attach_requirement', { defaultValue: '+ Link requirement' })}
                            </span>
                          </button>
                        </div>
                      )}

                      {/* Match to a cost position - search every loaded cost catalogue by this
                          entity's layer/type/size and apply a priced BOQ position, linked to the
                          entity via a text_pin annotation. */}
                      {projectId && (() => {
                        const matchPayload = toDWGElementPayload(selectedEntity, effectiveScale, {
                          calculatePerimeter,
                          calculateArea,
                          calculateDistance,
                        });
                        const matchMeasurement = extractEntityMeasurement(selectedEntity, effectiveScale);
                        const matchQuantities: Record<string, number> = {};
                        if (matchMeasurement && Number.isFinite(matchMeasurement.value)) {
                          const isArea = matchMeasurement.kind === 'area'; // m2 -> area
                          matchQuantities[isArea ? 'area_m2' : 'length_m'] = matchMeasurement.value;
                        }
                        return (
                          <div className="mt-2 pt-2 border-t border-border-light">
                            <p className="oe-overline text-oe-blue mb-1.5">
                              {t('match.apply_section_title', { defaultValue: 'Find a cost position' })}
                            </p>
                            <div className="h-96 rounded-lg border border-border-light overflow-hidden bg-surface-primary">
                              <ElementCostMatchPanel
                                key={selectedEntity.id}
                                source="dwg"
                                projectId={projectId}
                                elementKey={selectedEntity.id}
                                compact
                                rawElementData={matchPayload as unknown as Record<string, unknown>}
                                envelope={{
                                  category: selectedEntity.type,
                                  description: `${selectedEntity.type} · ${selectedEntity.layer}`,
                                  properties: matchPayload.properties,
                                  quantities: matchQuantities,
                                  unitHint: matchMeasurement?.unit ?? null,
                                }}
                                quantityOverride={matchMeasurement ? matchMeasurement.value : null}
                                onApplied={async (result) => {
                                  // Native back-link: ensure a text_pin annotation for this entity
                                  // and link it to the freshly created BOQ position, so the entity
                                  // shows as linked on the canvas.
                                  const annotationId = await ensureAnnotationForEntity(
                                    selectedEntity,
                                    matchMeasurement,
                                  );
                                  if (annotationId) {
                                    await linkAnnotationToBoq(annotationId, result.position_id);
                                  }
                                }}
                              />
                            </div>
                          </div>
                        );
                      })()}

                      {/* ── Polyline measurements ──────────────── */}
                      {selectedEntity.type === 'LWPOLYLINE' && selectedEntity.vertices && selectedEntity.vertices.length >= 2 && (() => {
                        const verts = selectedEntity.vertices!;
                        const closed = !!selectedEntity.closed;
                        const segLengths = getSegmentLengths(verts, closed);
                        // Apply current drawing scale on display so the right-panel
                        // numbers stay in sync with the canvas labels when the user
                        // picks a different ratio via the Scale tab.
                        const perimeter = calculatePerimeter(verts, closed) * effectiveScale;
                        // calculateAreaSafe flags a self-intersecting
                        // ("bowtie") trace whose shoelace area cancels to
                        // a wrong/zero figure, so the estimator can fix
                        // the polyline instead of booking it (D-TKC-015).
                        const areaResult: { area: number; degenerate: AreaDegeneracy } =
                          closed
                            ? calculateAreaSafe(verts)
                            : { area: 0, degenerate: null };
                        const area = areaResult.area * effectiveScale * effectiveScale;
                        const areaDegenerate = areaResult.degenerate;
                        return (
                          <div className="mt-3 space-y-2">
                            <div className="font-semibold text-xs text-foreground border-b border-border pb-1">
                              {t('dwg_takeoff.measurements', 'Measurements')}
                            </div>
                            <div className="flex items-center justify-between rounded-md bg-semantic-success/30 px-2.5 py-1.5 border border-semantic-success/40">
                              <span className="text-semantic-success font-medium">
                                {t('dwg_takeoff.perimeter', 'Perimeter')}
                              </span>
                              <span className="font-mono font-semibold text-semantic-success">
                                {formatMeasurement(perimeter, 'm')}
                              </span>
                            </div>
                            {closed && area > 0 && !areaDegenerate && (
                              <div className="flex items-center justify-between rounded-lg bg-oe-blue/5 px-2.5 py-1.5 border border-oe-blue/20">
                                <span className="text-oe-blue font-medium">
                                  {t('dwg_takeoff.area', 'Area')}
                                </span>
                                <span className="font-mono font-semibold text-oe-blue">
                                  {formatMeasurement(area, 'm\u00B2')}
                                </span>
                              </div>
                            )}
                            {closed && areaDegenerate && (
                              <div className="rounded-md bg-semantic-warning/30 px-2.5 py-1.5 border border-semantic-warning/40 text-semantic-warning text-2xs">
                                {areaDegenerate === 'self_intersecting'
                                  ? t('dwg_takeoff.area_self_intersecting', {
                                      defaultValue:
                                        'This outline crosses itself \u2014 the area is unreliable. Re-trace it as a simple (non-crossing) polygon before using it as a quantity.',
                                    })
                                  : t('dwg_takeoff.area_degenerate', {
                                      defaultValue:
                                        'This outline encloses no measurable area. Check the vertices before using it as a quantity.',
                                    })}
                              </div>
                            )}
                            <PropertyRow
                              label={t('dwg_takeoff.vertices', 'Vertices')}
                              value={String(verts.length)}
                            />
                            <PropertyRow
                              label={t('dwg_takeoff.closed', 'Closed')}
                              value={closed
                                ? t('common.yes', 'Yes')
                                : t('common.no', 'No')}
                            />
                            <div className="mt-2">
                              <div className="oe-overline text-content-tertiary mb-1">
                                {t('dwg_takeoff.segments', 'Segments')} ({segLengths.length})
                              </div>
                              <div className="space-y-0.5 max-h-48 overflow-y-auto">
                                {segLengths.map((len, i) => (
                                  <div
                                    key={i}
                                    className="flex items-center justify-between rounded px-2 py-1 bg-surface-secondary hover:bg-surface-tertiary transition-colors"
                                  >
                                    <span className="text-content-tertiary font-mono text-2xs">
                                      #{i + 1}
                                    </span>
                                    <span className="font-mono font-medium text-2xs">
                                      {formatMeasurement(len * effectiveScale, 'm')}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>
                          </div>
                        );
                      })()}
                    </div>
                  ) : (
                    <p className="text-xs text-content-tertiary py-4 text-center">
                      {t('dwg_takeoff.select_entity', 'Click an entity in the viewer to see its properties.')}
                    </p>
                  )}
                </div>
              )}

              {rightTab === 'scale' && (
                <ScaleTab
                  drawingScale={drawingScale}
                  onDrawingScaleChange={setDrawingScale}
                  mode={scaleMode}
                  onModeChange={setScaleMode}
                  isCalibrating={isCalibrating}
                  calibrationPixels={calibrationPixels}
                  onStartCalibration={handleStartCalibration}
                  onCancelCalibration={handleCancelCalibration}
                  dxfUnits={knownUnits}
                  effectiveScale={effectiveScale}
                  spanMetres={drawingSpanMetres}
                />
              )}

              {rightTab === 'summary' && (
                <SummaryTab
                  entityCount={filteredEntities.length}
                  totals={summaryTotals}
                  manualTotals={manualTotals}
                  layerQuantities={layerQuantities}
                  byType={summaryByType}
                  byBlock={summaryByBlock}
                  countTotal={countTotal}
                  onExportCsv={handleExportSummaryCsv}
                  onExportExcel={handleExportSummaryExcel}
                  onExportPdf={handleExportSummaryPdf}
                />
              )}
            </div>
          </div>
        )}
        {selectedDrawingId && (
          <DocumentChatPanel
            document={{
              kind: 'dwg',
              id: selectedDrawingId,
              title: selectedDrawingFromList?.name || selectedDrawingFromList?.filename || undefined,
              selection: [...selectedEntityIds].slice(0, 50),
            }}
            open={showChat}
            onOpenChange={setShowChat}
            getState={() =>
              dwgChatState({
                units: knownUnits,
                metresPerUnit: effectiveScale,
                displayUnits: measurementSystem,
                layers: layers.map((l) => l.name),
                visibleLayers,
                selected: selectedEntities,
                annotations,
              })
            }
            regionHost={chatRegionHost}
          />
        )}
      </div>

      {/* Status bar: what is open and how it is being measured. */}
      {isViewerReady && (
        <div
          className="flex h-8 shrink-0 items-center gap-3 border-t border-border-light bg-surface-secondary ps-3 pe-14 text-2xs text-content-tertiary"
          aria-label={t('dwg_takeoff.status_bar', { defaultValue: 'Drawing status' })}
          data-testid="dwg-status-bar"
        >
          <div className="flex min-w-0 flex-1 items-center gap-4 overflow-x-auto whitespace-nowrap font-mono">
            <span className="max-w-[18rem] truncate text-content-secondary" title={selectedDrawingFromList?.name || selectedDrawingFromList?.filename}>
              {selectedDrawingFromList?.name || selectedDrawingFromList?.filename}
            </span>
            {liveDrawing?.latest_version?.version_number != null && (
              <span>
                {t('dwg_takeoff.status_version', {
                  defaultValue: 'v{{version}}',
                  version: liveDrawing.latest_version.version_number,
                })}
              </span>
            )}
            {selectedLayout && <span>{selectedLayout}</span>}
            <span>
              {t('dwg_takeoff.dxf_units', { defaultValue: 'DXF units' })}{' '}
              <span className="text-content-secondary">{knownUnits || '—'}</span>
            </span>
            <span>
              {t('dwg_takeoff.entities', { defaultValue: 'Entities' })}{' '}
              <span className="tabular-nums text-content-secondary">{entities.length}</span>
            </span>
            <span>
              {t('dwg_takeoff.layers', { defaultValue: 'Layers' })}{' '}
              <span className="tabular-nums text-content-secondary">{layers.length}</span>
            </span>
            <span className="ms-auto inline-flex items-center gap-1">
              <Magnet size={12} aria-hidden />
              {activeSnapLabels.length > 0 ? activeSnapLabels.join(' · ') : '—'}
            </span>
            <span>
              {t('dwg_takeoff.status_tool', {
                defaultValue: 'Tool: {{tool}}',
                tool: dwgToolLabel(t, activeTool),
              })}
            </span>
          </div>
          <OfflineReadyBadge
            readiness={offlineReadiness}
            isLoading={loadingOfflineReadiness}
            placement="up"
            data-testid="dwg-offline-badge"
          />
        </div>
      )}

      {/* ── Drawing list: every drawing in the project ──────────────── */}
      {(loadingDrawings || drawings.length > 0 || !!selectedDrawingId) && (
        <DrawingFilmstrip
          drawings={drawings}
          isLoading={loadingDrawings}
          activeDrawingId={selectedDrawingId}
          entities={entities}
          onSelectDrawing={handleSelectDrawing}
          onDeleteDrawing={canDelete ? (id) => setConfirmDeleteId(id) : undefined}
          onUpload={() => setShowUpload(true)}
          uploadDisabledReason={uploadReason}
        />
      )}

      {/* Upload form modal overlay */}
      {showUpload && (
        <div
          className="fixed inset-0 z-modal flex items-center justify-center bg-black/30 backdrop-blur-sm"
          onClick={closeUploadModal}
          onKeyDown={(e) => { if (e.key === 'Escape') closeUploadModal(); }}
          role="dialog"
          aria-modal="true"
          aria-label={t('dwg_takeoff.upload_drawing', 'Upload drawing')}
        >
          <div
            className="w-full max-w-md rounded-2xl border border-border-light bg-surface-primary shadow-xl p-6 space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-oe-blue/10 text-oe-blue flex items-center justify-center">
                  <FileUp size={20} className="text-oe-blue" />
                </div>
                <div>
                  <h3 className="oe-card-title">
                    {t('dwg_takeoff.upload_drawing', 'Upload drawing')}
                  </h3>
                  <p className="text-2xs text-content-tertiary">
                    {t('dwg_takeoff.upload_hint', 'DWG or DXF files')}
                  </p>
                </div>
              </div>
              <button
                onClick={closeUploadModal}
                aria-label={t('common.close', { defaultValue: 'Close' })}
                className="w-8 h-8 rounded-lg flex items-center justify-center hover:bg-surface-secondary transition-colors"
              >
                <X size={16} className="text-content-tertiary hover:text-content-primary transition-colors" />
              </button>
            </div>

            {/* Drop zone / file picker */}
            <input
              ref={fileInputRef}
              id="dwg-takeoff-file-input"
              type="file"
              accept=".dwg,.dxf"
              aria-label={t('dwg_takeoff.upload_aria', { defaultValue: 'Upload DWG or DXF file' })}
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) {
                  setUploadFile(f);
                  if (!uploadName) setUploadName(f.name.replace(/\.[^.]+$/, ''));
                }
              }}
            />
            <button
              type="button"
              aria-label={t('dwg_takeoff.upload_aria', { defaultValue: 'Upload DWG or DXF file' })}
              data-testid="dwg-modal-drop-zone"
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); setIsDragActive(true); }}
              onDragEnter={(e) => { e.preventDefault(); e.stopPropagation(); setIsDragActive(true); }}
              onDragLeave={() => setIsDragActive(false)}
              onDrop={(e) => {
                e.preventDefault();
                e.stopPropagation();
                setIsDragActive(false);
                const f = e.dataTransfer.files?.[0];
                if (f) {
                  const ext = f.name.split('.').pop()?.toLowerCase();
                  if (ext !== 'dwg' && ext !== 'dxf') {
                    addToast({
                      type: 'error',
                      title: t('dwg_takeoff.invalid_format', 'Invalid file format'),
                      message: t('dwg_takeoff.accepted_formats', 'Only .dwg and .dxf files are accepted'),
                    });
                    return;
                  }
                  setUploadFile(f);
                  if (!uploadName) setUploadName(f.name.replace(/\.[^.]+$/, ''));
                }
              }}
              className={clsx(
                'w-full min-w-0 flex flex-col items-center gap-2 border-2 border-dashed rounded-xl p-6 text-center cursor-pointer transition-all',
                isDragActive && !uploadFile && 'border-oe-blue bg-oe-blue/10 scale-[1.01] shadow-md',
                uploadFile && !isDragActive && 'border-oe-blue bg-oe-blue/5',
                !uploadFile && !isDragActive && 'border-border-medium hover:border-oe-blue hover:bg-oe-blue/5',
              )}
            >
              {uploadFile ? (
                <>
                  <div className="w-10 h-10 rounded-lg bg-oe-blue/10 flex items-center justify-center">
                    <FileText size={20} className="text-oe-blue" />
                  </div>
                  <p className="w-full max-w-full truncate text-sm font-semibold text-content-primary" title={uploadFile.name} data-testid="dwg-upload-filename">{uploadFile.name}</p>
                  <p className="text-2xs text-content-quaternary">
                    {formatFileSize(uploadFile.size)}
                  </p>
                </>
              ) : (
                <>
                  <div className="w-10 h-10 rounded-lg bg-surface-secondary flex items-center justify-center">
                    <Upload size={20} className="text-content-tertiary" />
                  </div>
                  <p className="text-sm font-medium text-content-primary">
                    {t('dwg_takeoff.click_or_drop', 'Click or drag a file here')}
                  </p>
                  <p className="text-2xs text-content-quaternary">.dwg, .dxf</p>
                </>
              )}
            </button>

            <ConverterReleaseNotice format="DWG" className="mt-3" />

            {/* Second way in: a drawing already filed in this project. The
                local upload above stays exactly as it was - this only saves
                the user from hunting down (and re-uploading) a file the
                project already holds. */}
            <button
              type="button"
              onClick={() => setShowProjectFilePicker(true)}
              disabled={!projectId}
              data-testid="dwg-open-from-project-files"
              className="mt-2 inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-border-medium bg-surface-primary px-3 py-2 text-xs font-semibold text-content-secondary transition-colors hover:border-oe-blue/40 hover:text-oe-blue disabled:cursor-not-allowed disabled:opacity-50"
            >
              <FolderOpen size={14} />
              {t('project_files.open_from_project', {
                defaultValue: 'Open from project files',
              })}
            </button>

            <DesignOffer variant="drawings" />

            {/* Auto-install of the local DWG converter (background, no click).
                Shown when the user picks a .dwg and the converter is missing;
                DXF uploads bypass it entirely. The notice renders only while
                installing or after a failed attempt - on success it clears and
                the upload proceeds. Manual install stays a fallback (the
                OfflineReadyBadge CTA + the error-state link in the notice). */}
            {uploadNeedsDwgConverter && (
              <div className="space-y-1.5" data-testid="dwg-upload-install-hint">
                <p className="flex items-start gap-1.5 text-2xs text-content-tertiary leading-relaxed">
                  <WifiOff size={12} className="shrink-0 mt-0.5" />
                  <span>
                    {t('dwg_takeoff.auto_install_dxf_note', {
                      defaultValue:
                        'DXF files already work without the converter - this only affects .dwg.',
                    })}
                  </span>
                </p>
                <AutoInstallConverterNotice state={dwgAutoInstall} variant="dark" />
              </div>
            )}

            {/* Project picker - fixes issue #110.
                On a fresh install with zero projects, the modal previously
                gated the submit button on a hidden `projectId` prerequisite
                with no UI surface, so the user saw a permanently disabled
                "Upload & Process" button and no explanation.

                When projects exist, this dropdown lets the user pick which
                one this drawing belongs to (defaults to the active or first
                project). When `projects.length === 0`, we render an explicit
                empty-state CTA that takes the user to /projects/new instead
                of leaving them stuck. */}
            <div className="space-y-1.5">
              <label className="oe-label">
                {t('dwg_takeoff.project_label', { defaultValue: 'Project' })}
              </label>
              {noProjects ? (
                <div className="flex items-start gap-2 rounded-xl border border-semantic-warning/30 bg-semantic-warning/10 px-3 py-2.5 text-xs text-semantic-warning">
                  <Info size={14} className="shrink-0 mt-0.5" />
                  <div className="flex-1 space-y-1.5">
                    <p className="font-semibold">
                      {t('dwg_takeoff.no_project_title', { defaultValue: 'Create a project first' })}
                    </p>
                    <p className="leading-relaxed text-semantic-warning">
                      {t('dwg_takeoff.no_project_body', {
                        defaultValue:
                          'Drawings have to live inside a project. Create one and you can come back to upload your DWG.',
                      })}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        closeUploadModal();
                        navigate('/projects/new');
                      }}
                      className="inline-flex items-center gap-1.5 rounded-md bg-semantic-warning/90 hover:bg-semantic-warning text-white px-2.5 py-1 text-2xs font-semibold transition-colors"
                    >
                      <Plus size={12} />
                      {t('dwg_takeoff.create_project_cta', { defaultValue: 'Create project' })}
                    </button>
                  </div>
                </div>
              ) : (
                <select
                  value={projectId}
                  onChange={(e) => {
                    const picked = projects.find((p) => p.id === e.target.value);
                    if (picked) setActiveProject(picked.id, picked.name);
                  }}
                  disabled={projectsLoading || projects.length === 0}
                  className="oe-select-lg w-full"
                >
                  {projectsLoading && (
                    <option value="">{t('common.loading', { defaultValue: 'Loading…' })}</option>
                  )}
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              )}
            </div>

            {/* Drawing name */}
            <div className="space-y-1.5">
              <label className="oe-label">
                {t('dwg_takeoff.drawing_name', 'Drawing name')}
              </label>
              <input
                type="text"
                value={uploadName}
                onChange={(e) => setUploadName(e.target.value)}
                placeholder={t('dwg_takeoff.drawing_name_placeholder', 'e.g. Floor Plan Level 1')}
                className="oe-input-lg w-full"
              />
            </div>

            {/* Discipline */}
            <div className="space-y-1.5">
              <label className="oe-label">
                {t('dwg_takeoff.discipline_label', 'Discipline')}
              </label>
              <select
                value={uploadDiscipline}
                onChange={(e) => setUploadDiscipline(e.target.value)}
                className="oe-select-lg w-full"
              >
                <option value="architectural">{t('dwg_takeoff.discipline_arch', 'Architectural')}</option>
                <option value="structural">{t('dwg_takeoff.discipline_struct', 'Structural')}</option>
                <option value="mep">{t('dwg_takeoff.discipline_mep', 'MEP')}</option>
                <option value="civil">{t('dwg_takeoff.discipline_civil', 'Civil')}</option>
                <option value="other">{t('dwg_takeoff.discipline_other', 'Other')}</option>
              </select>
            </div>

            {/* Upload button - routes through the global DWG upload store so
                the job survives navigation and progress is shown in the
                corner dock.

                The disabled gate has three independent prerequisites
                (file, project, project list loaded). We surface the
                blocker explicitly so the user can act on it instead of
                staring at a perma-disabled button (issue #110). */}
            {(() => {
              const blocker = !uploadFile
                ? t('dwg_takeoff.blocker_file', { defaultValue: 'Choose a .dwg or .dxf file to enable upload.' })
                : noProjects
                  ? t('dwg_takeoff.blocker_no_project', { defaultValue: 'Create a project before uploading drawings.' })
                  : !projectId
                    ? t('dwg_takeoff.blocker_pick_project', { defaultValue: 'Pick a project from the list above.' })
                    : '';
              const isDisabled = !uploadFile || !projectId || projectsLoading;
              return (
                <div className="space-y-1.5">
                  <button
                    data-testid="dwg-upload-submit"
                    disabled={isDisabled}
                    title={blocker || undefined}
                    onClick={() => {
                      if (!uploadFile || !projectId) return;
                      useDwgUploadStore.getState().startUpload({
                        file: uploadFile,
                        projectId,
                        modelName: uploadName || uploadFile.name,
                        discipline: uploadDiscipline,
                      });
                      addToast({
                        type: 'info',
                        title: t('dwg_takeoff.upload_started', {
                          defaultValue: 'Upload started',
                        }),
                        message: t('dwg_takeoff.upload_started_hint', {
                          defaultValue:
                            'Progress continues in the dock - you can navigate away.',
                        }),
                      });
                      closeUploadModal();
                    }}
                    className="w-full flex items-center justify-center gap-2 py-3 rounded-xl text-sm font-semibold transition-all disabled:opacity-50 disabled:cursor-not-allowed bg-oe-blue text-white hover:bg-oe-blue-dark active:scale-[0.98] shadow-md hover:shadow-lg"
                  >
                    <Upload size={16} />
                    {t('dwg_takeoff.upload_and_process', 'Upload & Process')}
                  </button>
                  {blocker && (
                    <p className="text-2xs text-content-tertiary text-center">
                      {blocker}
                    </p>
                  )}
                </div>
              );
            })()}
          </div>
        </div>
      )}

      {/* "Open from project files" - lists the DWG/DXF already stored in
          this project so a filed drawing does not have to be re-uploaded. */}
      <ProjectFilePicker
        open={showProjectFilePicker}
        onClose={() => setShowProjectFilePicker(false)}
        projectId={projectId}
        accepted={DWG_TAKEOFF_FORMATS}
        // This module keeps its drawings in a store of its own, so "project
        // files" has to mean both stores here or the dialog cannot find a
        // drawing this very module is holding.
        moduleKinds={DWG_PICKER_KINDS}
        onPick={handlePickProjectFile}
        busyId={pickingFileId}
      />

      {/* Delete drawing confirmation */}
      {confirmDeleteId && (
        <ConfirmDialog
          open
          title={t('dwg_takeoff.confirm_delete', 'Delete drawing?')}
          message={t(
            'dwg_takeoff.confirm_delete_desc',
            'This will permanently delete the drawing and all its annotations.',
          )}
          confirmLabel={t('common.delete', 'Delete')}
          variant="danger"
          loading={deleteMutation.isPending}
          onConfirm={() => deleteMutation.mutate(confirmDeleteId)}
          onCancel={() => setConfirmDeleteId(null)}
        />
      )}

      {/* Delete annotation confirmation */}
      <ConfirmDialog {...annotDeleteConfirmProps} />
      {linkDialogs}

      {/* Revision compare with cost delta (Item 17) */}
      {selectedDrawingId && (
        <DwgDrawingCompareDrawer
          open={showCompare}
          onClose={() => setShowCompare(false)}
          drawingId={selectedDrawingId}
          drawingName={
            selectedDrawingFromList?.name || selectedDrawingFromList?.filename || ''
          }
          projectId={selectedDrawingFromList?.project_id || projectId}
          onOverlayChange={setCompareOverlay}
        />
      )}

      {/* Inline cross-module link modals - mirror the BIM page pattern.
          Each one POSTs/PATCHes the relevant module and invalidates
          downstream queries so new badges appear instantly. */}
      {createTaskFor && projectId && (
        <CreateTaskFromDwgModal
          projectId={projectId}
          entityIds={createTaskFor.entityIds}
          drawingId={createTaskFor.drawingId}
          entityLabel={createTaskFor.entityLabel}
          onClose={() => setCreateTaskFor(null)}
        />
      )}
      {linkDocumentFor && projectId && (
        <LinkDocumentToDwgModal
          projectId={projectId}
          entityIds={linkDocumentFor.entityIds}
          drawingId={linkDocumentFor.drawingId}
          entityLabel={linkDocumentFor.entityLabel}
          onClose={() => setLinkDocumentFor(null)}
        />
      )}
      {linkActivityFor && projectId && (
        <LinkActivityToDwgModal
          projectId={projectId}
          entityIds={linkActivityFor.entityIds}
          drawingId={linkActivityFor.drawingId}
          entityLabel={linkActivityFor.entityLabel}
          onClose={() => setLinkActivityFor(null)}
        />
      )}
      {linkRequirementFor && projectId && (
        <LinkRequirementToDwgModal
          projectId={projectId}
          entityIds={linkRequirementFor.entityIds}
          drawingId={linkRequirementFor.drawingId}
          entityLabel={linkRequirementFor.entityLabel}
          onClose={() => setLinkRequirementFor(null)}
        />
      )}
    </div>
  );
}

/* ── EntityInfoPopup + BOQPositionPicker removed ─────────────────────── */
/* Replaced by shared <ElementInfoPopover> from @/shared/ui             */

/* ── Bottom Drawing Filmstrip ────────────────────────────────────────── */


/* ── Tiny sub-components ─────────────────────────────────────────────── */

function PropertyRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between">
      <span className="text-content-tertiary">{label}</span>
      <span className="font-mono text-foreground">{value}</span>
    </div>
  );
}

/* ── Summary tab (R3 #12) ─────────────────────────────────────────────── */

interface SummaryKpiCardProps {
  label: string;
  value: string;
  unit?: string;
  accent: 'blue' | 'emerald' | 'amber' | 'violet';
}

/** One KPI tile in the Summary tab - count, area, perimeter, length. */
function SummaryKpiCard({ label, value, unit, accent }: SummaryKpiCardProps) {
  const accentMap: Record<SummaryKpiCardProps['accent'], string> = {
    blue: 'text-oe-blue bg-oe-blue/10 border-oe-blue/20',
    emerald: 'text-semantic-success bg-semantic-success/10 border-semantic-success/20',
    amber: 'text-semantic-warning bg-semantic-warning/10 border-semantic-warning/20',
    violet: 'text-violet-400 bg-violet-500/10 border-violet-500/20',
  };
  return (
    <div
      className={clsx(
        'rounded-lg border px-2.5 py-2 flex flex-col gap-0.5 min-w-0',
        accentMap[accent],
      )}
      data-testid="dwg-summary-kpi"
    >
      <div className="text-2xs uppercase tracking-wider opacity-80 truncate">
        {label}
      </div>
      <div className="text-lg font-semibold tabular-nums leading-tight truncate">
        {value}
        {unit && (
          <span className="text-2xs font-medium ml-1 opacity-70">{unit}</span>
        )}
      </div>
    </div>
  );
}

/* ── Scale tab ─────────────────────────────────────────────────────────
 * Drawing scale selector lives here (moved out of a floating canvas
 * overlay).  Raw DXF units are converted to metres from the header's
 * $INSUNITS; picking "1:50" then multiplies every length by 50 (a drawing
 * made at paper size).  Presets
 * cover the common architectural ratios; a "Custom" slot lets the user
 * type any positive integer. */
const SCALE_PRESETS: { value: number; label: string }[] = [
  { value: 1, label: '1:1' },
  { value: 50, label: '1:50' },
  { value: 100, label: '1:100' },
  { value: 200, label: '1:200' },
  { value: 500, label: '1:500' },
];

interface ScaleTabProps {
  drawingScale: number;
  onDrawingScaleChange: (n: number) => void;
  mode: DwgScaleMode;
  onModeChange: (mode: DwgScaleMode) => void;
  /** Called when the user starts or cancels the two-point calibration pick.
   *  While the parent's "calibration arm" flag is set, the canvas captures
   *  the next two clicks and reports them back via `onCalibrationPicked`. */
  isCalibrating: boolean;
  calibrationPixels: number | null;
  onStartCalibration: () => void;
  onCancelCalibration: () => void;
  /** DXF $INSUNITS label ("mm", "cm", "m", ...) read from the drawing. */
  dxfUnits?: string | null;
  /** drawingScale × unit-factor - the multiplier actually applied to raw
   *  DXF coordinates before they become display metres. */
  effectiveScale: number;
  /** Size of the placed geometry in metres at the current scale. */
  spanMetres?: { w: number; h: number } | null;
}

function ScaleTab({
  drawingScale,
  onDrawingScaleChange,
  mode,
  onModeChange,
  isCalibrating,
  calibrationPixels,
  onStartCalibration,
  onCancelCalibration,
  dxfUnits,
  effectiveScale,
  spanMetres,
}: ScaleTabProps) {
  const { t } = useTranslation();
  const isPreset = SCALE_PRESETS.some((p) => p.value === drawingScale);
  const [customMode, setCustomMode] = useState(!isPreset);
  const [customInput, setCustomInput] = useState<string>(
    isPreset ? '' : String(drawingScale),
  );
  // Real-world distance the user types in during two-point calibration.
  const [realDistance, setRealDistance] = useState<string>('');
  const [realUnit, setRealUnit] = useState<'m' | 'cm' | 'mm'>('m');

  useEffect(() => {
    if (SCALE_PRESETS.some((p) => p.value === drawingScale)) {
      setCustomMode(false);
      setCustomInput('');
    } else {
      setCustomMode(true);
      setCustomInput(String(drawingScale));
    }
  }, [drawingScale]);

  const handlePickPreset = (value: number) => {
    setCustomMode(false);
    onDrawingScaleChange(value);
  };

  const handlePickCustom = () => {
    setCustomMode(true);
    if (!customInput) setCustomInput(String(drawingScale));
  };

  const handleCustomChange = (raw: string) => {
    setCustomInput(raw);
    const n = Number(raw);
    if (Number.isFinite(n) && n > 0) onDrawingScaleChange(n);
  };

  const applyCalibration = () => {
    if (!calibrationPixels) return;
    const distRaw = Number(realDistance);
    if (!Number.isFinite(distRaw) || distRaw <= 0) return;
    const distInMetres =
      realUnit === 'mm' ? distRaw / 1000 : realUnit === 'cm' ? distRaw / 100 : distRaw;
    // `drawingScale` is the denominator - raw/real. Ignoring the click
    // order, two points in raw DXF units measure `calibrationPixels`; the
    // user says those correspond to `distInMetres` of real-world length.
    // Denominator = raw / real, so measured-on-screen divided by this
    // gives the true metric length.
    const denom = calibrationPixels / distInMetres;
    if (Number.isFinite(denom) && denom > 0) onDrawingScaleChange(denom);
  };

  const ModeButton = ({
    id,
    label,
    hint,
  }: {
    id: DwgScaleMode;
    label: string;
    hint: string;
  }) => {
    const active = mode === id;
    return (
      <button
        type="button"
        onClick={() => onModeChange(id)}
        className={clsx(
          'flex-1 flex flex-col items-start gap-0.5 rounded-md border px-2.5 py-1.5 text-left text-2xs transition-colors',
          active
            ? 'border-oe-blue bg-oe-blue/10 text-oe-blue'
            : 'border-border bg-surface-secondary text-content-primary hover:bg-surface-tertiary',
        )}
        data-testid={`dwg-scale-mode-${id}`}
        aria-pressed={active}
      >
        <span className="font-semibold">{label}</span>
        <span className={clsx('text-2xs leading-tight', active ? 'text-oe-blue/80' : 'text-content-tertiary')}>
          {hint}
        </span>
      </button>
    );
  };

  const unitLabel = (dxfUnits ?? '').toLowerCase();
  const unitKnown = ['mm', 'cm', 'm', 'km', 'inches', 'in', 'feet', 'ft'].includes(unitLabel);

  return (
    <div className="flex flex-col gap-4" data-testid="dwg-scale-tab">
      <div className="flex items-center gap-1.5">
        <Ruler size={14} className="text-oe-blue" />
        <h3 className="oe-card-title text-foreground">
          {t('dwg_takeoff.scale_title', { defaultValue: 'Drawing scale' })}
        </h3>
      </div>

      {/* DXF native unit + effective multiplier - lets the user see why
          measurements read the way they do. "unitless" DXFs are assumed
          to be in metres (historical default). */}
      <div
        className={clsx(
          'flex items-center justify-between rounded-md border px-2.5 py-1.5 text-2xs',
          unitKnown
            ? 'border-semantic-success/30 bg-semantic-success/5 text-semantic-success'
            : 'border-semantic-warning/30 bg-semantic-warning/5 text-semantic-warning',
        )}
        data-testid="dwg-scale-unit-info"
      >
        <span className="font-medium">
          {t('dwg_takeoff.dxf_units', { defaultValue: 'DXF units' })}:{' '}
          <span className="font-mono">{unitLabel || 'unitless'}</span>
        </span>
        <span className="font-mono">
          × {fmtPrecision(effectiveScale, 4)}
        </span>
      </div>

      {spanMetres && (
        <div className="flex flex-col gap-1 text-2xs" data-testid="dwg-scale-span">
          <span className="text-content-secondary">
            {t('dwg_takeoff.drawing_span', {
              defaultValue: 'Drawing size at this scale: {{w}} m x {{h}} m',
              w: fmtPrecision(spanMetres.w, 3),
              h: fmtPrecision(spanMetres.h, 3),
            })}
          </span>
          {isImplausibleSpan(spanMetres) && (
            <span
              className="rounded-md border border-semantic-warning/30 bg-semantic-warning/5 px-2.5 py-1.5 text-semantic-warning"
              data-testid="dwg-scale-span-warning"
            >
              {t('dwg_takeoff.drawing_span_implausible', {
                defaultValue:
                  'That is unusual for a construction drawing, so the unit stored in the file may be wrong. Check it with Calibrate: pick two points and type their real distance.',
              })}
            </span>
          )}
        </div>
      )}

      {/* Mode picker - 3 strategies */}
      <div className="flex flex-col gap-1.5">
        <span className="oe-overline">
          {t('dwg_takeoff.scale_mode_label', { defaultValue: 'Scale mode' })}
        </span>
        <div className="flex gap-1.5">
          <ModeButton
            id="preset"
            label={t('dwg_takeoff.scale_mode_preset', { defaultValue: 'Preset ratio' })}
            hint={t('dwg_takeoff.scale_mode_preset_hint', { defaultValue: '1:50, 1:100 or custom' })}
          />
          <ModeButton
            id="calibrated"
            label={t('dwg_takeoff.scale_mode_calibrated', { defaultValue: 'Calibrate' })}
            hint={t('dwg_takeoff.scale_mode_calibrated_hint', { defaultValue: 'Two points + known distance' })}
          />
          <ModeButton
            id="per_annotation"
            label={t('dwg_takeoff.scale_mode_per_annotation', { defaultValue: 'Per-annotation' })}
            hint={t('dwg_takeoff.scale_mode_per_annotation_hint', { defaultValue: 'Detail views on same sheet' })}
          />
        </div>
      </div>

      {/* ── Mode: Preset ──────────────────────────────────────────────── */}
      {mode === 'preset' && (
        <>
          <p className="text-2xs text-content-tertiary leading-relaxed">
            {t('dwg_takeoff.scale_explainer_units', {
              defaultValue:
                'Drawing units come from the file header ({{units}}) and every measurement is converted to metres. Keep 1:1 for a drawing made at full size. For a drawing made at paper size, pick its ratio: 1:50 multiplies every measurement by 50.',
              units: unitLabel || 'unitless',
            })}
          </p>

          <div className="flex flex-col gap-1.5">
            {SCALE_PRESETS.map((p) => {
              const checked = !customMode && drawingScale === p.value;
              return (
                <label
                  key={p.value}
                  className={clsx(
                    'flex items-center gap-2 rounded-md border px-2.5 py-1.5 cursor-pointer text-xs transition-colors',
                    checked
                      ? 'border-oe-blue bg-oe-blue/10 text-oe-blue'
                      : 'border-border bg-surface-secondary text-content-primary hover:bg-surface-tertiary',
                  )}
                >
                  <input
                    type="radio"
                    name="dwg-scale-preset"
                    value={p.value}
                    checked={checked}
                    onChange={() => handlePickPreset(p.value)}
                    className="accent-oe-blue"
                    data-testid={`dwg-scale-preset-${p.value}`}
                  />
                  <span className="font-mono font-semibold">{p.label}</span>
                </label>
              );
            })}

            <label
              className={clsx(
                'flex items-center gap-2 rounded-md border px-2.5 py-1.5 cursor-pointer text-xs transition-colors',
                customMode
                  ? 'border-oe-blue bg-oe-blue/10 text-oe-blue'
                  : 'border-border bg-surface-secondary text-content-primary hover:bg-surface-tertiary',
              )}
            >
              <input
                type="radio"
                name="dwg-scale-preset"
                checked={customMode}
                onChange={handlePickCustom}
                className="accent-oe-blue"
                data-testid="dwg-scale-preset-custom"
              />
              <span className="font-mono font-semibold shrink-0">
                {t('dwg_takeoff.scale_custom', { defaultValue: 'Custom 1:' })}
              </span>
              {customMode && (
                <input
                  type="number"
                  min={1}
                  step={1}
                  value={customInput}
                  onChange={(e) => handleCustomChange(e.target.value)}
                  className="oe-input-sm w-20 ml-auto font-mono text-foreground"
                  data-testid="dwg-scale-custom-input"
                  aria-label={t('dwg_takeoff.scale_input_aria', {
                    defaultValue: 'Drawing scale denominator',
                  })}
                />
              )}
            </label>
          </div>

          <div className="rounded-md border border-border bg-surface-secondary px-2.5 py-2 text-2xs text-content-tertiary leading-relaxed">
            {t('dwg_takeoff.scale_example', {
              defaultValue:
                'Example: if the drawing shows a 10 m wall at 1:100, set scale to 1:100 and the wall will report as 10 m on the canvas.',
            })}
          </div>
        </>
      )}

      {/* ── Mode: Calibrate ───────────────────────────────────────────── */}
      {mode === 'calibrated' && (
        <div className="flex flex-col gap-3">
          <p className="text-2xs text-content-tertiary leading-relaxed">
            {t('dwg_takeoff.scale_calibrate_explainer', {
              defaultValue:
                'Click a Distance measurement on the drawing between two points whose real length you know. Type the real length below, then press Apply - the scale is computed automatically.',
            })}
          </p>

          <div className="rounded-md border border-border bg-surface-secondary px-3 py-2.5 text-2xs flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
              <span className="oe-overline">
                {t('dwg_takeoff.scale_calibrate_measured', { defaultValue: 'Measured (raw)' })}
              </span>
              <span className="font-mono font-semibold text-content-primary tabular-nums">
                {calibrationPixels !== null
                  ? fmtFixed(calibrationPixels, 3)
                  : t('dwg_takeoff.scale_calibrate_none', { defaultValue: '—' })}
              </span>
            </div>
            {!isCalibrating ? (
              <button
                type="button"
                onClick={onStartCalibration}
                className="inline-flex items-center justify-center gap-1.5 h-7 rounded-md text-2xs font-semibold text-white bg-oe-blue hover:bg-oe-blue-dark transition-colors"
              >
                <Ruler size={12} />
                {calibrationPixels !== null
                  ? t('dwg_takeoff.scale_calibrate_repick', { defaultValue: 'Pick two points again' })
                  : t('dwg_takeoff.scale_calibrate_pick', { defaultValue: 'Pick two points on drawing' })}
              </button>
            ) : (
              <button
                type="button"
                onClick={onCancelCalibration}
                className="inline-flex items-center justify-center gap-1.5 h-7 rounded-md text-2xs font-semibold text-content-primary bg-surface-tertiary hover:bg-surface-primary transition-colors"
              >
                {t('dwg_takeoff.scale_calibrate_cancel', { defaultValue: 'Cancel - click two points on the drawing' })}
              </button>
            )}
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="oe-overline">
              {t('dwg_takeoff.scale_calibrate_real_label', { defaultValue: 'Real-world distance' })}
            </span>
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={0}
                step="any"
                value={realDistance}
                onChange={(e) => setRealDistance(e.target.value)}
                placeholder="5.00"
                className="oe-input-sm flex-1 font-mono text-foreground"
                data-testid="dwg-scale-calibrate-distance"
              />
              <select
                value={realUnit}
                onChange={(e) => setRealUnit(e.target.value as typeof realUnit)}
                className="oe-select-sm text-foreground"
                data-testid="dwg-scale-calibrate-unit"
              >
                <option value="m">m</option>
                <option value="cm">cm</option>
                <option value="mm">mm</option>
              </select>
            </div>
            <button
              type="button"
              onClick={applyCalibration}
              disabled={!calibrationPixels || !Number(realDistance)}
              className="mt-1 inline-flex items-center justify-center gap-1.5 h-8 rounded-md text-2xs font-semibold text-white bg-semantic-success hover:bg-semantic-success disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              data-testid="dwg-scale-calibrate-apply"
            >
              {t('dwg_takeoff.scale_calibrate_apply', { defaultValue: 'Apply calibration' })}
            </button>
          </div>
        </div>
      )}

      {/* ── Mode: Per-annotation ──────────────────────────────────────── */}
      {mode === 'per_annotation' && (
        <div className="flex flex-col gap-3">
          <p className="text-2xs text-content-tertiary leading-relaxed">
            {t('dwg_takeoff.scale_per_annotation_explainer', {
              defaultValue:
                'Use when one sheet mixes scales (e.g. a 1:100 plan with a 1:20 detail window). Every new annotation you draw carries the scale below until you change it - older annotations keep their own stored scale.',
            })}
          </p>

          <label className="flex items-center gap-2 rounded-md border border-oe-blue/40 bg-oe-blue/5 px-3 py-2 text-2xs">
            <span className="font-mono font-semibold shrink-0 text-oe-blue">
              {t('dwg_takeoff.scale_active_override', { defaultValue: 'New annotation scale 1:' })}
            </span>
            <input
              type="number"
              min={1}
              step={1}
              value={customInput || String(drawingScale)}
              onChange={(e) => handleCustomChange(e.target.value)}
              className="oe-input-sm w-24 ml-auto font-mono text-foreground"
              data-testid="dwg-scale-per-annotation-input"
            />
          </label>

          <div className="rounded-md border border-border bg-surface-secondary px-2.5 py-2 text-2xs text-content-tertiary leading-relaxed">
            {t('dwg_takeoff.scale_per_annotation_note', {
              defaultValue:
                'Tip: switch back to Preset mode once the detail takeoff is done so the default scale applies to the rest of the sheet again.',
            })}
          </div>
        </div>
      )}

      <div className="text-2xs text-content-tertiary tabular-nums">
        {t('dwg_takeoff.scale_current', {
          defaultValue: 'Current: 1:{{n}}',
          n: drawingScale,
        })}
      </div>
    </div>
  );
}

interface SummaryTabProps {
  entityCount: number;
  totals: { area: number; perimeter: number; length: number; count: number };
  manualTotals: { area: number; length: number; count: number };
  layerQuantities: LayerQuantity[];
  byType: { type: string; count: number }[];
  byBlock: { name: string; count: number }[];
  countTotal: number;
  onExportCsv: () => void;
  onExportExcel: () => void;
  onExportPdf: () => void;
}

/**
 * Summary tab (R3 #12) - KPI cards + per-layer breakdown + per-type breakdown.
 *
 * Data comes straight from ``aggregateEntities`` + the layer/type memos in
 * the parent. The per-layer "share" bar uses the maximum of area or
 * length across layers so both kinds of geometry render meaningfully
 * (an all-lines drawing still gets a bar, not a flatline).
 */
function SummaryTab({
  entityCount,
  totals,
  manualTotals,
  layerQuantities,
  byType,
  byBlock,
  countTotal,
  onExportCsv,
  onExportExcel,
  onExportPdf,
}: SummaryTabProps) {
  const { t } = useTranslation();
  // Measurement-system seam for the KPI cards + auto-quantify totals/rows.
  // Every value below is metric-canonical (m / m² / count); ``q`` relabels
  // and, for imperial, scales them at the display boundary.
  const q = useDisplayQuantity();

  // Per-layer override of the auto-selected headline measure. The user can,
  // e.g., switch a layer from "area" to "length" when they want the running
  // length of a slab edge instead of its face area.
  const [layerMeasure, setLayerMeasure] = useState<Record<string, QuantifyMeasure>>({});

  // Largest headline quantity per measure band, used to scale the share bars
  // so area layers compare against area layers and length against length
  // (mixing m² and m on one bar would be meaningless).
  const maxByMeasure = useMemo(() => {
    const m: Record<QuantifyMeasure, number> = { area: 0, length: 0, count: 0 };
    for (const row of layerQuantities) {
      const measure = layerMeasure[row.layer] ?? row.primary;
      const v = quantityFor(row, measure);
      if (v > m[measure]) m[measure] = v;
    }
    return m;
  }, [layerQuantities, layerMeasure]);

  // Grand totals: the same object the exports print.
  const quantifyTotals = totals;

  if (entityCount === 0) {
    return (
      <p className="text-xs text-content-tertiary py-4 text-center">
        {t('dwg_takeoff.summary_empty', {
          defaultValue: 'No entities to summarize. Upload a drawing to see totals.',
        })}
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-4" data-testid="dwg-summary-tab">
      {/* Header + export */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-1.5 pt-0.5">
          <BarChart3 size={14} className="text-oe-blue shrink-0" />
          <h3 className="oe-card-title text-foreground">
            {t('dwg_takeoff.summary_title', { defaultValue: 'Measurements Summary' })}
          </h3>
        </div>
        <div className="flex flex-wrap justify-end gap-1 shrink-0">
          {/* Excel leads - it is the natural home for the quantity takeoff. */}
          <button
            type="button"
            onClick={onExportExcel}
            className="inline-flex items-center gap-1 rounded-md border border-semantic-success/30 bg-semantic-success/10 px-2 py-1 text-2xs font-semibold text-semantic-success hover:bg-semantic-success/20 transition-colors"
            data-testid="dwg-summary-export-excel"
            title={t('dwg_takeoff.export_excel', {
              defaultValue: 'Export quantities as Excel (.xlsx)',
            })}
          >
            <FileSpreadsheet size={12} aria-hidden />
            {t('dwg_takeoff.export_excel_short', { defaultValue: 'Excel' })}
          </button>
          <button
            type="button"
            onClick={onExportCsv}
            className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-secondary px-2 py-1 text-2xs font-medium text-content-secondary hover:text-content-primary hover:bg-surface-tertiary transition-colors"
            data-testid="dwg-summary-export"
            title={t('dwg_takeoff.export_csv', {
              defaultValue: 'Export measurements as CSV',
            })}
          >
            <FileSpreadsheet size={12} aria-hidden />
            {t('dwg_takeoff.export_csv_short', { defaultValue: 'CSV' })}
          </button>
          <button
            type="button"
            onClick={onExportPdf}
            className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-secondary px-2 py-1 text-2xs font-medium text-content-secondary hover:text-content-primary hover:bg-surface-tertiary transition-colors"
            data-testid="dwg-summary-export-pdf"
            title={t('dwg_takeoff.export_pdf', {
              defaultValue: 'Export current viewport as PDF',
            })}
          >
            <FileText size={12} aria-hidden />
            {t('dwg_takeoff.export_pdf_short', { defaultValue: 'PDF' })}
          </button>
        </div>
      </div>

      {/* KPI cards */}
      <div
        className="grid grid-cols-2 gap-2"
        data-testid="dwg-summary-kpis"
      >
        <SummaryKpiCard
          label={t('dwg_takeoff.kpi_total_entities', { defaultValue: 'Total entities' })}
          value={entityCount.toLocaleString(getNumberLocale())}
          accent="blue"
        />
        <SummaryKpiCard
          label={t('dwg_takeoff.kpi_total_area', { defaultValue: 'Σ Area' })}
          value={totals.area > 0 ? fmtFixed(q.convert(totals.area, 'm²').value, 2) : '—'}
          unit={totals.area > 0 ? q.unitFor('m²') : undefined}
          accent="emerald"
        />
        <SummaryKpiCard
          label={t('dwg_takeoff.kpi_total_perimeter', { defaultValue: 'Σ Perimeter' })}
          value={totals.perimeter > 0 ? fmtFixed(q.convert(totals.perimeter, 'm').value, 2) : '—'}
          unit={totals.perimeter > 0 ? q.unitFor('m') : undefined}
          accent="amber"
        />
        <SummaryKpiCard
          label={t('dwg_takeoff.kpi_total_length', { defaultValue: 'Σ Length' })}
          value={totals.length > 0 ? fmtFixed(q.convert(totals.length, 'm').value, 2) : '—'}
          unit={totals.length > 0 ? q.unitFor('m') : undefined}
          accent="violet"
        />
      </div>

      {/* Manual count total (count tool markers) */}
      <div
        className="flex items-center justify-between rounded-lg border border-border-light bg-surface-secondary/50 px-2.5 py-2"
        data-testid="dwg-summary-count-total"
      >
        <div className="flex items-center gap-1.5">
          <span className="text-2xs font-medium text-content-secondary">
            {t('dwg_takeoff.summary_count_items', { defaultValue: 'Count items' })}
          </span>
        </div>
        <span className="text-sm font-semibold tabular-nums text-content-primary">
          {countTotal.toLocaleString(getNumberLocale())}
        </span>
      </div>

      {/* Manual Distance / Area totals, the values the canvas labels show */}
      {(manualTotals.area > 0 || manualTotals.length > 0) && (
        <div
          className="flex items-center justify-between gap-2 rounded-lg border border-border-light bg-surface-secondary/50 px-2.5 py-2 text-2xs"
          data-testid="dwg-summary-manual-totals"
        >
          <span className="font-medium text-content-secondary">
            {t('dwg_takeoff.summary_manual_measurements', { defaultValue: 'Manual measurements' })}
          </span>
          <span className="tabular-nums font-semibold text-content-primary">
            {manualTotals.area > 0 && (
              <span data-testid="dwg-summary-manual-area">
                {fmtFixed(q.convert(manualTotals.area, 'm²').value, 2)} {q.unitFor('m²')}
              </span>
            )}
            {manualTotals.area > 0 && manualTotals.length > 0 && ' · '}
            {manualTotals.length > 0 && (
              <span data-testid="dwg-summary-manual-length">
                {fmtFixed(q.convert(manualTotals.length, 'm').value, 2)} {q.unitFor('m')}
              </span>
            )}
          </span>
        </div>
      )}

      {/* Auto-quantify by layer - DWG's signature edge over PDF takeoff: real
          quantities measured straight from the vectors, no manual tracing.
          Each layer gets a headline measure (area > length > count) the user
          can override per layer. */}
      <div data-testid="dwg-summary-by-layer">
        <div className="flex items-center gap-1.5 mb-0.5">
          <Zap size={12} className="text-semantic-warning" />
          <h4 className="oe-overline">
            {t('dwg_takeoff.quantify_title', { defaultValue: 'Auto-quantify by layer' })}
          </h4>
          <span className="text-2xs text-content-quaternary tabular-nums">
            ({layerQuantities.length})
          </span>
        </div>
        <p className="text-2xs text-content-tertiary mb-1.5 leading-snug">
          {t('dwg_takeoff.quantify_subtitle', {
            defaultValue: 'Measured straight from the drawing vectors - no manual tracing.',
          })}
        </p>

        {/* Grand totals strip */}
        <div className="grid grid-cols-3 gap-1 mb-2" data-testid="dwg-quantify-totals">
          <div className="rounded-md bg-semantic-success/10 border border-semantic-success/20 px-2 py-1.5">
            <div className="text-2xs uppercase tracking-wide text-semantic-success">
              {t('dwg_takeoff.area', 'Area')}
            </div>
            <div className="text-2xs font-semibold tabular-nums text-semantic-success">
              {quantifyTotals.area > 0
                ? q.convert(quantifyTotals.area, 'm²').value.toLocaleString(getNumberLocale(), { maximumFractionDigits: 2 })
                : '-'}
              <span className="text-2xs font-medium opacity-70"> {q.unitFor('m²')}</span>
            </div>
          </div>
          <div className="rounded-md bg-violet-500/10 border border-violet-500/20 px-2 py-1.5">
            <div className="text-2xs uppercase tracking-wide text-violet-400/80">
              {t('dwg_takeoff.length', 'Length')}
            </div>
            <div className="text-2xs font-semibold tabular-nums text-violet-300">
              {quantifyTotals.length > 0
                ? q.convert(quantifyTotals.length, 'm').value.toLocaleString(getNumberLocale(), { maximumFractionDigits: 2 })
                : '-'}
              <span className="text-2xs font-medium opacity-70"> {q.unitFor('m')}</span>
            </div>
          </div>
          <div className="rounded-md bg-semantic-info/10 border border-semantic-info/20 px-2 py-1.5">
            <div className="text-2xs uppercase tracking-wide text-semantic-info">
              {t('dwg_takeoff.count', 'Count')}
            </div>
            <div className="text-2xs font-semibold tabular-nums text-semantic-info">
              {quantifyTotals.count.toLocaleString(getNumberLocale())}
              <span className="text-2xs font-medium opacity-70"> nr</span>
            </div>
          </div>
        </div>

        {/* Per-layer rows */}
        <div className="space-y-1 max-h-72 overflow-y-auto pr-1">
          {layerQuantities.slice(0, 30).map((row) => {
            const measure = layerMeasure[row.layer] ?? row.primary;
            const quantity = quantityFor(row, measure);
            const unit = unitForMeasure(measure);
            // Display pair in the user's measurement system. ``count``/``nr``
            // has no imperial mapping so it passes through. The share bar uses
            // the metric ``quantity`` (ratio is factor-invariant either way).
            const display = q.convert(quantity, unit);
            const max = maxByMeasure[measure] || 0;
            const share = max > 0 ? (quantity / max) * 100 : 0;
            const barColor =
              measure === 'area'
                ? 'from-emerald-500 to-emerald-400'
                : measure === 'length'
                  ? 'from-violet-500 to-violet-400'
                  : 'from-sky-500 to-sky-400';
            return (
              <div
                key={row.layer}
                className="rounded-md border border-border-light bg-surface-secondary/50 px-2 py-1.5 hover:bg-surface-secondary transition-colors"
                data-testid="dwg-quantify-row"
                data-layer={row.layer}
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span
                    className="font-mono text-2xs text-content-primary truncate"
                    title={row.layer}
                  >
                    {row.layer}
                  </span>
                  <span className="text-2xs tabular-nums text-content-tertiary shrink-0">
                    {row.count} {t('dwg_takeoff.quantify_entities_short', { defaultValue: 'ent.' })}
                  </span>
                </div>
                <div className="relative h-1 rounded-full bg-surface-tertiary overflow-hidden mb-1">
                  <div
                    className={clsx('absolute inset-y-0 left-0 bg-gradient-to-r', barColor)}
                    style={{ width: `${Math.max(share, 3)}%` }}
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span
                    className="text-sm font-semibold tabular-nums text-content-primary"
                    data-testid="dwg-quantify-value"
                  >
                    {display.value.toLocaleString(getNumberLocale(), {
                      maximumFractionDigits: measure === 'count' ? 0 : 2,
                    })}
                    <span className="text-2xs font-medium text-content-tertiary"> {display.unit}</span>
                  </span>
                  {/* Measure toggle - only the measures this layer actually has. */}
                  {row.available.length > 1 && (
                    <div className="inline-flex rounded-md bg-surface-tertiary p-0.5">
                      {row.available.map((m) => (
                        <button
                          key={m}
                          type="button"
                          onClick={() =>
                            setLayerMeasure((prev) => ({ ...prev, [row.layer]: m }))
                          }
                          className={clsx(
                            'px-1.5 py-0.5 rounded text-2xs font-semibold transition-colors',
                            measure === m
                              ? 'bg-surface-primary text-content-primary shadow-xs'
                              : 'text-content-tertiary hover:text-content-primary',
                          )}
                          title={t('dwg_takeoff.quantify_switch_measure', {
                            defaultValue: 'Show {{measure}}',
                            measure: m,
                          })}
                        >
                          {unitForMeasure(m)}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
          {layerQuantities.length > 30 && (
            <p className="text-2xs text-content-tertiary text-center py-1">
              {t('dwg_takeoff.summary_layers_more', {
                defaultValue: '+{{count}} more',
                count: layerQuantities.length - 30,
              })}
            </p>
          )}
        </div>
      </div>

      {/* By Type */}
      <div data-testid="dwg-summary-by-type">
        <div className="flex items-center gap-1.5 mb-1.5">
          <h4 className="oe-overline">
            {t('dwg_takeoff.summary_by_type', { defaultValue: 'By entity type' })}
          </h4>
          <span className="text-2xs text-content-quaternary tabular-nums">
            ({byType.length})
          </span>
        </div>
        <div className="grid grid-cols-2 gap-1">
          {byType.map((row) => (
            <div
              key={row.type}
              className="flex items-center justify-between rounded-md border border-border-light bg-surface-secondary/50 px-2 py-1 text-2xs"
            >
              <span className="font-mono text-content-primary truncate">
                {row.type}
              </span>
              <span className="tabular-nums font-semibold text-content-secondary">
                {row.count}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* By Block: INSERT entity rollup grouped by block name. Hidden when
          the drawing has no block references. */}
      {byBlock.length > 0 && (
        <div data-testid="dwg-summary-by-block">
          <div className="flex items-center gap-1.5 mb-1.5">
            <h4 className="oe-overline">
              {t('dwg_takeoff.summary_by_block', { defaultValue: 'Count by block' })}
            </h4>
            <span className="text-2xs text-content-quaternary tabular-nums">
              ({byBlock.length})
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1">
            {byBlock.map((row) => (
              <div
                key={row.name}
                className="flex items-center justify-between rounded-md border border-border-light bg-surface-secondary/50 px-2 py-1 text-2xs"
              >
                <span className="font-mono text-content-primary truncate">
                  {row.name}
                </span>
                <span className="tabular-nums font-semibold text-content-secondary">
                  {row.count}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** Right-click context menu for DWG entities (RFC 11 §4.4 + R4 #14 cross-module links). */
function DwgContextMenu({
  screenX,
  screenY,
  selectionSize,
  onHide,
  onIsolate,
  onLink,
  onSaveAsGroup,
  onCreateTask,
  onLinkSchedule,
  onLinkDocument,
  onLinkRequirement,
  onClose,
}: {
  screenX: number;
  screenY: number;
  selectionSize: number;
  onHide: () => void;
  onIsolate: () => void;
  onLink: () => void;
  onSaveAsGroup: () => void;
  onCreateTask: () => void;
  onLinkSchedule: () => void;
  onLinkDocument: () => void;
  onLinkRequirement: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      const menu = document.getElementById('dwg-context-menu');
      if (menu && !menu.contains(e.target as Node)) onClose();
    };
    window.addEventListener('mousedown', handler);
    return () => window.removeEventListener('mousedown', handler);
  }, [onClose]);

  return (
    <div
      id="dwg-context-menu"
      data-testid="dwg-context-menu"
      className="absolute z-dropdown min-w-[180px] rounded-xl border border-border-light bg-surface-elevated shadow-md p-1"
      style={{ left: screenX, top: screenY }}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <MenuItem onClick={onHide} icon={<EyeOff size={12} />} label={
        selectionSize > 1
          ? t('dwg_takeoff.hide_n', { defaultValue: 'Hide {{count}}', count: selectionSize })
          : t('dwg_takeoff.hide', { defaultValue: 'Hide' })
      } />
      <MenuItem onClick={onIsolate} icon={<Eye size={12} />} label={
        t('dwg_takeoff.isolate', { defaultValue: 'Isolate' })
      } />
      <div className="my-1 border-t border-white/10" />
      <MenuItem onClick={onLink} icon={<Link2 size={12} />} label={
        selectionSize > 1
          ? t('dwg_takeoff.link_n_to_boq', {
              defaultValue: 'Link {{count}} to BOQ',
              count: selectionSize,
            })
          : t('dwg_takeoff.link_to_boq', { defaultValue: 'Link to BOQ' })
      } />
      {selectionSize > 1 && (
        <MenuItem onClick={onSaveAsGroup} icon={<FolderPlus size={12} />} label={
          t('dwg_takeoff.save_as_group', { defaultValue: 'Save as group' })
        } />
      )}
      <div className="my-1 border-t border-white/10" />
      <MenuItem onClick={onCreateTask} icon={<CheckSquare size={12} />} label={
        t('dwg_takeoff.create_task', { defaultValue: 'Create task' })
      } />
      <MenuItem onClick={onLinkSchedule} icon={<CalendarDays size={12} />} label={
        t('dwg_takeoff.link_schedule', { defaultValue: 'Link to schedule' })
      } />
      <MenuItem onClick={onLinkDocument} icon={<FileText size={12} />} label={
        t('dwg_takeoff.link_document', { defaultValue: 'Link to document' })
      } />
      <MenuItem onClick={onLinkRequirement} icon={<ClipboardCheck size={12} />} label={
        t('dwg_takeoff.link_requirement', { defaultValue: 'Link to requirement' })
      } />
    </div>
  );
}

function MenuItem({
  onClick,
  icon,
  label,
}: {
  onClick: () => void;
  icon: ReactNode;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex items-center gap-2 w-full px-3 py-1.5 text-left text-2xs text-white/85 hover:bg-white/10 transition-colors"
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}

/**
 * Inline upload progress pill - surfaces the first active DWG upload from
 * the global store under the entities loader, so users get a parallel
 * signal that processing is running (not only the corner dock).
 */
function UploadProgressInline() {
  const { t } = useTranslation();
  const jobs = useDwgUploadStore((s) => s.jobs);
  const active = useMemo(() => {
    for (const job of jobs.values()) {
      if (job.status === 'uploading' || job.status === 'converting') return job;
    }
    return null;
  }, [jobs]);

  if (!active) return null;

  return (
    <div
      data-testid="dwg-loader-upload-progress"
      className="w-full rounded-xl border border-oe-blue/25 bg-oe-blue/5 px-4 py-3 space-y-2"
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0">
          <Upload size={12} className="text-oe-blue shrink-0" />
          <span className="text-2xs font-semibold text-content-primary truncate">
            {active.fileName}
          </span>
        </div>
        <span className="text-2xs font-semibold text-oe-blue tabular-nums shrink-0">
          {active.progress}%
        </span>
      </div>
      <div className="h-1.5 rounded-full bg-surface-tertiary overflow-hidden">
        <div
          className="h-full rounded-full bg-oe-blue transition-all duration-300"
          style={{ width: `${active.progress}%` }}
        />
      </div>
      <p className="text-2xs text-content-tertiary">
        {t(active.stage, { defaultValue: 'Processing upload…' })}
      </p>
    </div>
  );
}

/* ── Conversion progress / error / empty cards ──────────────────────────
 *
 * These render in place of the DxfViewer when the selected drawing has
 * not yet reached `status="ready"`. Before P1 the page silently rendered
 * an empty viewer for the entire 3-8 minute DDC conversion window, reported
 * as the project showing up as loaded while nothing is rendered, with the
 * actual load only arriving minutes later.
 *
 * ConversionProgressCard intentionally does NOT show a determinate
 * percentage. The DDC pipeline does not expose granular progress, and a
 * fake percentage that climbs to 95% and sits there for minutes is worse
 * than honest indeterminate motion + a step list + a live elapsed-time
 * counter.
 *
 * Cancel: the backend has no "abort conversion" endpoint (the asyncio
 * task runs the DWG converter to completion), so "Cancel" here actually means
 * "delete this drawing row" - the conversion continues server-side but
 * the user gets back to the upload flow immediately. This matches user
 * intent ("I changed my mind, get me out of here") without pretending
 * to kill a subprocess we don't control. */
function ConversionProgressCard({
  drawingName,
  filename,
  status,
  startedAt,
  stageId = 'convert',
  limitS = null,
  drawingId = null,
  sizeBytes = null,
  onCancel,
}: {
  drawingName: string;
  filename: string;
  status: string | null;
  startedAt: number;
  stageId?: ConversionStageId;
  limitS?: number | null;
  drawingId?: string | null;
  sizeBytes?: number | null;
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const [, force] = useState(0);

  // Refresh once a second so the elapsed-time pill stays honest.
  useEffect(() => {
    const iv = setInterval(() => force((n) => n + 1), 1000);
    return () => clearInterval(iv);
  }, []);

  const elapsedSec = Math.max(0, Math.round((Date.now() - startedAt) / 1000));
  // #174: this used to floor at minutes, so a conversion that ran for over an
  // hour reported "94m 12s". The shared formatter climbs to hours. Zero is
  // rendered as "0s" rather than blank so the pill has content from the first
  // tick - the counter refreshes every second and an empty pill for the first
  // second reads as a broken control.
  const elapsedLabel = formatDuration(t, elapsedSec, 's', { parts: 2, empty: '0s' });

  const currentStep = DWG_STAGES.indexOf(status === 'uploaded' ? 'upload' : stageId) + 1;

  // Live-region announcement: changes whenever the backend status flips
  // (uploaded → processing → ready/error). Screen readers hear "Converting
  // your drawing, step 2 of 3" instead of a silently rendered spinner. Kept
  // terse so it doesn't drone on. The total is spelled out in every locale
  // rather than interpolated, so it moves with the step list above.
  const liveAnnouncement = t('dwg_takeoff.conv_aria_live', {
    defaultValue: 'Converting {{name}}, step {{step}} of {{total}}, {{elapsed}} elapsed',
    name: drawingName || filename,
    step: currentStep,
    total: DWG_STAGES.length,
    elapsed: elapsedLabel,
  });

  return (
    <div className="flex flex-1 items-center justify-center overflow-y-auto bg-surface-secondary p-4 sm:p-6">
      <div
        data-testid="dwg-conversion-progress-card"
        className="w-full max-w-xl rounded-xl border border-border-light bg-surface-primary p-5"
        role="status"
        aria-live="polite"
      >
        <span className="sr-only">{liveAnnouncement}</span>
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-oe-blue/10 border border-oe-blue/20 flex items-center justify-center shrink-0">
            <Loader2 size={20} className="text-oe-blue animate-spin" />
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="oe-section-title">
              {t('dwg_takeoff.conv_title', { defaultValue: 'Converting your drawing…' })}
            </h2>
            <p className="text-xs text-content-tertiary mt-1 truncate" title={filename}>
              {drawingName || filename}
            </p>
          </div>
          <span
            className="text-2xs font-semibold tabular-nums text-content-secondary bg-surface-secondary px-2 py-1 rounded-md shrink-0"
            aria-label={t('dwg_takeoff.conv_elapsed', { defaultValue: 'Elapsed time' })}
          >
            {elapsedLabel}
          </span>
        </div>

        <div className="mt-5">
          <ConversionStages
            stages={DWG_STAGES}
            current={status === 'uploaded' ? 'upload' : stageId}
            format="DWG"
            startedAt={startedAt}
            limitS={limitS}
            uploadPercent={100}
            fileBytes={sizeBytes || (drawingId ? Array.from(useDwgUploadStore.getState().jobs.values()).find((j) => j.drawingId === drawingId)?.fileSize : null)}
          />
        </div>

        {/* Cancel - only when the parent wired a handler. Note that this
            removes the drawing row but does NOT abort the backend
            asyncio task (no API for that); the microcopy is explicit. */}
        {onCancel && (
          <div className="mt-4 flex items-center justify-end">
            <button
              type="button"
              onClick={onCancel}
              data-testid="dwg-conversion-cancel"
              className="text-2xs font-medium text-content-tertiary hover:text-semantic-error transition-colors underline-offset-2 hover:underline"
            >
              {t('dwg_takeoff.conv_cancel', {
                defaultValue: 'Cancel - remove this drawing',
              })}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

/** Sub-component: one-click DWG converter installer.
 *
 * Mounted by ConversionErrorCard when the backend signals "converter
 * missing" via the stable substring `DDC DWG converter`. Calls the same
 * `POST /v1/takeoff/converters/dwg/install/` that /settings → Converters
 * uses, with a live progress bar. Packages exist for Windows x64 and for
 * Linux and macOS on x64 / arm64; any other host gets the platform message.
 *
 * On successful install, the file the user already uploaded is
 * pre-processed via `onInstalled` (delete-and-reupload, matching the
 * existing Retry semantics - backend has no re-convert endpoint).
 */
function InstallDwgConverterCTA({
  onInstalled,
}: {
  onInstalled?: () => void;
}) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [unsupportedMessage, setUnsupportedMessage] = useState<string | null>(null);

  const installMutation = useMutation({
    mutationFn: () => installBIMConverter('dwg'),
    onSuccess: (result) => {
      if (result.installed) {
        addToast({
          type: 'success',
          title: t('dwg_takeoff.conv_install_ok_title', {
            defaultValue: 'DWG converter installed',
          }),
          message: t('dwg_takeoff.conv_install_ok_message', {
            defaultValue: 'Re-uploading your drawing now.',
          }),
        });
        onInstalled?.();
      } else if (result.platform_unsupported) {
        setUnsupportedMessage(converterPlatformMessage(t, 'dwg'));
      } else {
        addToast({
          type: 'error',
          title: t('dwg_takeoff.conv_install_failed', {
            defaultValue: 'Install failed',
          }),
          message: result.message,
        });
      }
    },
    onError: (err: unknown) => {
      addToast({
        type: 'error',
        title: t('dwg_takeoff.conv_install_failed', {
          defaultValue: 'Install failed',
        }),
        message: err instanceof Error ? err.message : String(err),
      });
    },
  });

  if (unsupportedMessage) {
    return (
      <div className="mt-4 rounded-md border border-semantic-warning/30 bg-semantic-warning/10 p-3 text-2xs text-semantic-warning">
        <p>{unsupportedMessage}</p>
        <a
          href="/settings?tab=converters"
          className="mt-2 inline-flex items-center gap-1 text-semantic-warning underline hover:no-underline"
        >
          {t('dwg_takeoff.conv_open_settings', {
            defaultValue: 'Open Converters settings →',
          })}
        </a>
      </div>
    );
  }

  if (installMutation.isPending) {
    return (
      <div className="mt-4">
        <ConverterInstallProgressBar
          converterId="dwg"
          installing={true}
          sizeMb={150}
        />
      </div>
    );
  }

  return (
    <div className="mt-4">
      <button
        type="button"
        onClick={() => installMutation.mutate()}
        data-testid="dwg-install-converter-cta"
        className="inline-flex items-center gap-1.5 rounded-md bg-semantic-success text-white text-2xs font-semibold px-3 py-1.5 hover:bg-semantic-success transition-colors"
      >
        <Download size={12} />
        {t('dwg_takeoff.conv_install_cta', {
          defaultValue: 'Install DWG converter (1 click)',
        })}
      </button>
      <p className="mt-1.5 text-2xs text-content-tertiary">
        {t('dwg_takeoff.conv_install_hint', {
          defaultValue:
            'Downloads 15-30 MB to ~/.openestimator/converters/ on Windows, Linux or macOS. Takes under a minute.',
        })}
      </p>
    </div>
  );
}

function ConversionErrorCard({
  drawingName,
  message,
  errorCode,
  converterError,
  onRetry,
  onDelete,
}: {
  drawingName: string;
  message: string | null;
  /** Stable failure code from ``metadata.error_code``. */
  errorCode?: string | null;
  /** What the converter itself said, shown under our next step. */
  converterError?: { code?: string; message_en?: string; message_ru?: string } | null;
  onRetry?: () => void;
  onDelete?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const converterSays =
    (i18n.language?.startsWith('ru') ? converterError?.message_ru : undefined) ?? converterError?.message_en;
  // Keeps the install CTA scoped - generic conversion failures (wrong
  // version, corrupt file) still show "Retry / Delete" without an Install
  // button that wouldn't help. Rows from before error codes match the text.
  const isMissingConverter =
    errorCode === 'converter_missing' || (!!message && message.includes('DDC DWG converter'));
  const shownMessage = conversionErrorText(errorCode, message, t);
  return (
    <div className="flex flex-1 items-center justify-center overflow-y-auto bg-surface-secondary p-4 sm:p-6">
      <div
        data-testid="dwg-conversion-error-card"
        className="w-full max-w-xl rounded-xl border border-semantic-error/30 bg-surface-primary p-5"
        role="alert"
        aria-live="assertive"
      >
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-semantic-error/15 border border-semantic-error/30 flex items-center justify-center shrink-0">
            <X size={20} className="text-semantic-error" />
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="oe-section-title">
              {isMissingConverter
                ? t('dwg_takeoff.conv_missing_title', {
                    defaultValue: 'DWG converter not installed',
                  })
                : t('dwg_takeoff.conv_error_title', { defaultValue: 'Conversion failed' })}
            </h2>
            <p className="text-xs text-content-tertiary mt-1 truncate" title={drawingName}>
              {drawingName}
            </p>
            <p className="text-xs text-content-secondary mt-3 leading-relaxed">
              {isMissingConverter
                ? t('dwg_takeoff.conv_missing_message', {
                    defaultValue:
                      'OpenConstructionERP needs the DDC DWG converter to read DWG files. Install it once - works for every DWG you upload after.',
                  })
                : shownMessage ||
                  t('dwg_takeoff.conv_error_default', {
                    defaultValue:
                      'The server could not parse this file. Try re-saving as a newer DWG/DXF version or upload a different file.',
                  })}
            </p>
            {!isMissingConverter && converterError?.code && (
              <p className="text-2xs text-content-tertiary mt-2 leading-relaxed" data-testid="dwg-converter-error">
                {t('dwg_takeoff.conv_converter_said', { defaultValue: 'Converter report' })}:{' '}
                <span className="font-mono">{converterError.code}</span>
                {converterSays ? ` - ${converterSays}` : ''}
              </p>
            )}
            {isMissingConverter && (
              <p className="text-2xs text-content-secondary mt-2 leading-relaxed" data-testid="dwg-dxf-alternative">
                {t('dwg_takeoff.conv_missing_dxf_hint', {
                  defaultValue:
                    'No time to install? Save the drawing as DXF in your CAD application and upload that instead. DXF opens without the converter.',
                })}
              </p>
            )}
            {isMissingConverter && <InstallDwgConverterCTA onInstalled={onRetry} />}
            {(onRetry || onDelete) && (
              <div className="mt-4 flex items-center gap-2">
                {onRetry && (
                  <button
                    type="button"
                    onClick={onRetry}
                    data-testid="dwg-conversion-retry"
                    className="inline-flex items-center gap-1.5 rounded-md bg-oe-blue text-white text-2xs font-semibold px-3 py-1.5 hover:bg-oe-blue-dark transition-colors"
                  >
                    <RotateCcw size={12} />
                    {isMissingConverter
                      ? t('dwg_takeoff.conv_retry_after_install', {
                          defaultValue: 'Re-upload after install',
                        })
                      : t('dwg_takeoff.conv_retry_convert', {
                          defaultValue: 'Retry conversion',
                        })}
                  </button>
                )}
                {onDelete && (
                  <button
                    type="button"
                    onClick={onDelete}
                    data-testid="dwg-conversion-error-delete"
                    className="inline-flex items-center gap-1.5 rounded-md border border-semantic-error/30 text-semantic-error text-2xs font-medium px-3 py-1.5 hover:bg-semantic-error/10 transition-colors"
                  >
                    <Trash2 size={12} />
                    {t('dwg_takeoff.conv_delete', {
                      defaultValue: 'Delete drawing',
                    })}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function ConversionEmptyCard({
  drawingName,
  message,
  onDelete,
  onUploadAnother,
}: {
  drawingName: string;
  message: string | null;
  onDelete?: () => void;
  onUploadAnother?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-1 items-center justify-center overflow-y-auto bg-surface-secondary p-4 sm:p-6">
      <div
        data-testid="dwg-conversion-empty-card"
        className="w-full max-w-xl rounded-xl border border-semantic-warning/30 bg-surface-primary p-5"
        role="status"
        aria-live="polite"
      >
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-semantic-warning/15 border border-semantic-warning/30 flex items-center justify-center shrink-0">
            <Info size={20} className="text-semantic-warning" />
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="oe-section-title">
              {t('dwg_takeoff.conv_empty_title', { defaultValue: 'No entities found' })}
            </h2>
            <p className="text-xs text-content-tertiary mt-1 truncate" title={drawingName}>
              {drawingName}
            </p>
            <p className="text-xs text-content-secondary mt-3 leading-relaxed">
              {message ||
                t('dwg_takeoff.conv_empty_default', {
                  defaultValue:
                    'This DWG/DXF parsed successfully but contains no drawable entities. The file may contain only metadata or be a template.',
                })}
            </p>
            {(onUploadAnother || onDelete) && (
              <div className="mt-4 flex items-center gap-2">
                {onUploadAnother && (
                  <button
                    type="button"
                    onClick={onUploadAnother}
                    data-testid="dwg-conversion-empty-upload"
                    className="inline-flex items-center gap-1.5 rounded-md bg-oe-blue text-white text-2xs font-semibold px-3 py-1.5 hover:bg-oe-blue-dark transition-colors"
                  >
                    <Upload size={12} />
                    {t('dwg_takeoff.conv_upload_another', {
                      defaultValue: 'Upload another drawing',
                    })}
                  </button>
                )}
                {onDelete && (
                  <button
                    type="button"
                    onClick={onDelete}
                    data-testid="dwg-conversion-empty-delete"
                    className="inline-flex items-center gap-1.5 rounded-md border border-semantic-warning/30 text-semantic-warning text-2xs font-medium px-3 py-1.5 hover:bg-semantic-warning/10 transition-colors"
                  >
                    <Trash2 size={12} />
                    {t('dwg_takeoff.conv_delete', {
                      defaultValue: 'Delete drawing',
                    })}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/* ── Needs-conversion card ──────────────────────────────────────────────
 *
 * Shown for a .dwg drawing that has no parsed entities and no DDC cad2data
 * converter on this server, so nothing will ever transition it on its own
 * (the fresh-install case: demo DWG rows seeded without a converter present).
 * This replaces the old behaviour where such a drawing span on the
 * "Converting your drawing…" spinner indefinitely.
 *
 * DWG is an open format we open directly once cad2data is present. The card
 * offers a one-click "Convert with cad2data" install (reusing the same
 * installer the error card and the offline-readiness pill use). If the
 * converter is somehow already present the file is simply mid-flight, so the
 * card nudges the user to re-upload to kick the conversion. Never a spinner. */
function NeedsConversionCard({
  drawingName,
  filename,
  converterAvailable,
  onConverted,
  onUploadAnother,
  onDelete,
}: {
  drawingName: string;
  filename: string;
  converterAvailable: boolean;
  onConverted?: () => void;
  onUploadAnother?: () => void;
  onDelete?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-1 items-center justify-center overflow-y-auto bg-surface-secondary p-4 sm:p-6">
      <div
        data-testid="dwg-needs-conversion-card"
        className="w-full max-w-xl rounded-xl border border-oe-blue/30 bg-surface-primary p-5"
        role="status"
        aria-live="polite"
      >
        <div className="flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-oe-blue/15 border border-oe-blue/30 flex items-center justify-center shrink-0">
            <FileUp size={20} className="text-oe-blue" />
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="oe-section-title">
              {t('dwg_takeoff.needs_conv_title', {
                defaultValue: 'This drawing needs conversion',
              })}
            </h2>
            <p className="text-xs text-content-tertiary mt-1 truncate" title={drawingName || filename}>
              {drawingName || filename}
            </p>
            <p className="text-xs text-content-secondary mt-3 leading-relaxed">
              {t('dwg_takeoff.needs_conv_message', {
                defaultValue:
                  'DWG is an open format and we open it directly once the DDC converter is set up. This drawing has not been converted yet, and the converter is not installed on this server. Install it once and every DWG you open after will render here automatically. DXF files render without any converter.',
              })}
            </p>

            {!converterAvailable && <InstallDwgConverterCTA onInstalled={onConverted} />}

            <div className="mt-4 flex flex-wrap items-center gap-2">
              {converterAvailable && onUploadAnother && (
                <button
                  type="button"
                  onClick={onUploadAnother}
                  data-testid="dwg-needs-conversion-upload"
                  className="inline-flex items-center gap-1.5 rounded-md bg-oe-blue text-white text-2xs font-semibold px-3 py-1.5 hover:bg-oe-blue-dark transition-colors"
                >
                  <Upload size={12} />
                  {t('dwg_takeoff.needs_conv_reupload', {
                    defaultValue: 'Re-upload to convert',
                  })}
                </button>
              )}
              {onUploadAnother && (
                <button
                  type="button"
                  onClick={onUploadAnother}
                  data-testid="dwg-needs-conversion-upload-dxf"
                  className="inline-flex items-center gap-1.5 rounded-md border border-oe-blue/30 text-oe-blue text-2xs font-medium px-3 py-1.5 hover:bg-oe-blue/10 transition-colors"
                >
                  <FileText size={12} />
                  {t('dwg_takeoff.needs_conv_upload_dxf', {
                    defaultValue: 'Upload a DXF instead',
                  })}
                </button>
              )}
              {onDelete && (
                <button
                  type="button"
                  onClick={onDelete}
                  data-testid="dwg-needs-conversion-delete"
                  className="inline-flex items-center gap-1.5 rounded-md border border-border-light text-content-tertiary text-2xs font-medium px-3 py-1.5 hover:bg-surface-secondary transition-colors"
                >
                  <Trash2 size={12} />
                  {t('dwg_takeoff.conv_delete', {
                    defaultValue: 'Delete drawing',
                  })}
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
