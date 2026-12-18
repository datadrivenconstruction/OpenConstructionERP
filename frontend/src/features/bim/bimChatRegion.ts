// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useCallback, useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import {
  bboxOf,
  storeRegionHost,
  useChatRegionStore,
  type Point2,
  type RegionMode,
} from '@/features/erp-chat/DocumentChat/useChatRegionStore';
import { useRegisterChatPageContext } from '@/features/erp-chat/chatPageContext';
import type { ChatRegion } from '@/features/erp-chat/DocumentChat/types';
import { formatQuantity } from '@/features/takeoff/lib/takeoff-display-units';
import type { BIMElementData } from '@/shared/ui/BIMViewer';
import { usePreferencesStore } from '@/stores/usePreferencesStore';
import { useToastStore } from '@/stores/useToastStore';
import { quantityOf } from './bimGrouping';

type MeasurementSystem = 'metric' | 'imperial';

/** Most elements a model region sends; the server keeps the same cap. */
export const MAX_REGION_ELEMENTS = 5000;

/** The picked elements as a chat region: the model, the drawn box and the element ids. */
export function bimChatRegion(modelId: string, ids: readonly string[], outline: Point2[]): ChatRegion {
  return {
    kind: 'bim',
    doc_id: modelId,
    space: 'css_px',
    bbox: bboxOf(outline).map((n) => Math.round(n)) as [number, number, number, number],
    element_ids: ids.slice(0, MAX_REGION_ELEMENTS),
  };
}

/**
 * Key quantities of the picked elements for the chip, volume first, at most two,
 * in the person's units. A quantity no element carries is left out, never shown as 0.
 */
export function bimRegionQuantities(
  elements: readonly BIMElementData[],
  ids: ReadonlySet<string>,
  system: MeasurementSystem,
): string[] {
  const sums = { volume: 0, area: 0, length: 0 };
  for (const el of elements) {
    if (!ids.has(el.id)) continue;
    sums.volume += Math.max(0, quantityOf(el, 'volume'));
    sums.area += Math.max(0, quantityOf(el, 'area'));
    sums.length += Math.max(0, quantityOf(el, 'length'));
  }
  const units = { volume: 'm3', area: 'm2', length: 'm' } as const;
  return (['volume', 'area', 'length'] as const)
    .filter((k) => sums[k] > 0)
    .slice(0, 2)
    .map((k) => formatQuantity(sums[k], units[k], system));
}

/** What the model viewer shows right now, for the global chat. */
export function bimChatState(opts: {
  elementsLoaded: number;
  selected: number;
  displayUnits: MeasurementSystem;
}): Record<string, unknown> {
  return { elements_loaded: opts.elementsLoaded, selected_count: opts.selected, display_units: opts.displayUnits };
}

/**
 * Area selection of a page that shows a `BIMViewer`: pass `regionSelect` to the
 * viewer, `storeRegionHost` to the chat panel and highlight `regionIds`. One
 * selection rule for every page with a model.
 */
export function useBimChatRegion(
  modelId: string | null | undefined,
  elements: readonly BIMElementData[],
): {
  regionSelect: { mode: RegionMode; onDone: (ids: string[], outline: Point2[]) => void; onCancel: () => void } | null;
  regionIds: string[] | null;
} {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const system = usePreferencesStore((s) => s.measurementSystem);
  const armed = useChatRegionStore((s) => s.armed);
  const region = useChatRegionStore((s) => s.region);

  const onDone = useCallback(
    (ids: string[], outline: Point2[]) => {
      if (!modelId) return;
      if (ids.length === 0) {
        useChatRegionStore.getState().cancel();
        addToast({ type: 'info', title: t('chat.region.bim_none', { defaultValue: 'No visible elements in that area' }) });
        return;
      }
      const chip = [
        t('chat.region.chip_elements', { defaultValue: 'Elements: {{count}}', count: ids.length }),
        ...bimRegionQuantities(elements, new Set(ids), system),
      ].join(' · ');
      useChatRegionStore.getState().setRegion(bimChatRegion(modelId, ids, outline), chip);
    },
    [modelId, elements, system, addToast, t],
  );

  // A region belongs to one model.
  useEffect(() => {
    const st = useChatRegionStore.getState();
    if (st.region?.kind === 'bim' || st.armed) st.clear();
  }, [modelId]);

  const regionSelect = useMemo(
    () => (armed && modelId ? { mode: armed, onDone, onCancel: storeRegionHost.cancel } : null),
    [armed, modelId, onDone],
  );
  const regionIds = region?.kind === 'bim' && region.doc_id === modelId ? region.element_ids ?? null : null;
  return { regionSelect, regionIds };
}

/**
 * Binds the global chat to the model a focused page shows (zones, design
 * revisions): asking about the model, selecting an area in it. Spread the
 * result on its `BIMViewer`. Without a model nothing is registered.
 */
export function useModelChat(
  modelId: string | null | undefined,
  title: string | undefined,
  elements: readonly BIMElementData[],
  selected = 0,
): Pick<ReturnType<typeof useBimChatRegion>, 'regionSelect'> & { highlightedIds: string[] | null } {
  const displayUnits = usePreferencesStore((s) => s.measurementSystem);
  const { regionSelect, regionIds } = useBimChatRegion(modelId, elements);
  useRegisterChatPageContext(
    modelId
      ? {
          module: 'bim',
          title,
          document: { kind: 'bim', id: modelId, title },
          getState: () => bimChatState({ elementsLoaded: elements.length, selected, displayUnits }),
          regionHost: storeRegionHost,
        }
      : null,
  );
  return { regionSelect, highlightedIds: regionIds };
}
