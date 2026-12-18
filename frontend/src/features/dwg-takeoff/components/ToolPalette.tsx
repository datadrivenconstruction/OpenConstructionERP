// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Horizontal toolbar for DWG takeoff annotation tools.
 *
 * Emits per-tool keyboard shortcuts in the button tooltip so users can
 * discover them without reading the docs (CAD tools have conditioned every
 * estimator to hover for this information).
 */

import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import clsx from 'clsx';
import {
  MousePointer2,
  Hand,
  Pentagon,
  Type,
  ArrowUpRight,
  RectangleHorizontal,
  Circle,
  Minus,
  DraftingCompass,
  Hash,
} from 'lucide-react';
import { LengthIcon, PolylineIcon } from '@/shared/ui/icons/constructionIcons';

export type DwgTool =
  | 'select'
  | 'pan'
  | 'distance'
  | 'area'
  | 'text_pin'
  | 'arrow'
  | 'rectangle'
  | 'circle'
  | 'polyline'
  | 'line'
  | 'count'
  | 'calibrate';

type ToolGroup = 'navigate' | 'measure' | 'markup' | 'scale';

interface ToolDef {
  id: DwgTool;
  icon: React.ElementType;
  labelKey: string;
  labelFallback: string;
  group: ToolGroup;
  shortcut?: string;
}

/** Pair each tool with a human-readable English fallback so the tooltip
 *  reads as "Distance (D)" even when the translation bundle is empty.
 *  All shortcuts are uppercase single-char keys; `Esc` cancels the draw
 *  (tracked globally, not shown per button). */
const TOOLS: ToolDef[] = [
  { id: 'select', icon: MousePointer2, labelKey: 'dwg_takeoff.tool_select', labelFallback: 'Select', group: 'navigate', shortcut: 'V' },
  { id: 'pan', icon: Hand, labelKey: 'dwg_takeoff.tool_pan', labelFallback: 'Pan', group: 'navigate', shortcut: 'H' },
  { id: 'distance', icon: LengthIcon, labelKey: 'dwg_takeoff.tool_distance', labelFallback: 'Distance', group: 'measure', shortcut: 'D' },
  { id: 'line', icon: Minus, labelKey: 'dwg_takeoff.tool_line', labelFallback: 'Line', group: 'measure', shortcut: 'L' },
  { id: 'polyline', icon: PolylineIcon, labelKey: 'dwg_takeoff.tool_polyline', labelFallback: 'Polyline', group: 'measure', shortcut: 'P' },
  { id: 'area', icon: Pentagon, labelKey: 'dwg_takeoff.tool_area', labelFallback: 'Area', group: 'measure', shortcut: 'A' },
  { id: 'rectangle', icon: RectangleHorizontal, labelKey: 'dwg_takeoff.tool_rectangle', labelFallback: 'Rectangle', group: 'measure', shortcut: 'R' },
  { id: 'circle', icon: Circle, labelKey: 'dwg_takeoff.tool_circle', labelFallback: 'Circle', group: 'measure', shortcut: 'C' },
  { id: 'count', icon: Hash, labelKey: 'dwg_takeoff.tool_count', labelFallback: 'Count', group: 'measure', shortcut: 'N' },
  { id: 'arrow', icon: ArrowUpRight, labelKey: 'dwg_takeoff.tool_arrow', labelFallback: 'Arrow', group: 'markup' },
  { id: 'text_pin', icon: Type, labelKey: 'dwg_takeoff.tool_text_pin', labelFallback: 'Text pin', group: 'markup', shortcut: 'T' },
  { id: 'calibrate', icon: DraftingCompass, labelKey: 'dwg_takeoff.tool_calibrate', labelFallback: 'Calibrate', group: 'scale', shortcut: 'K' },
];

const GROUPS: { id: ToolGroup; labelKey: string; labelFallback: string }[] = [
  { id: 'navigate', labelKey: 'dwg_takeoff.tool_group_navigate', labelFallback: 'Navigate' },
  { id: 'measure', labelKey: 'dwg_takeoff.tool_group_measure', labelFallback: 'Measure' },
  { id: 'markup', labelKey: 'dwg_takeoff.tool_group_markup', labelFallback: 'Mark up' },
  { id: 'scale', labelKey: 'dwg_takeoff.tool_group_scale', labelFallback: 'Scale' },
];

/** Tool labels for the status bar, keyed like the palette. */
export function dwgToolLabel(t: TFunction, tool: DwgTool): string {
  const def = TOOLS.find((d) => d.id === tool);
  return def ? String(t(def.labelKey, { defaultValue: def.labelFallback })) : tool;
}

const PRESET_COLORS = ['#ef4444', '#f59e0b', '#22c55e', '#3b82f6', '#8b5cf6', '#ec4899'];

interface Props {
  activeTool: DwgTool;
  onToolChange: (tool: DwgTool) => void;
  activeColor: string;
  onColorChange: (color: string) => void;
  /** Why drawing is unavailable (viewer role). Navigation tools stay live. */
  readOnlyReason?: string;
}

/** Tools that only navigate; every other tool creates annotations or scale. */
export const DWG_NAVIGATE_TOOLS: readonly DwgTool[] = ['select', 'pan'];

export function ToolPalette({ activeTool, onToolChange, activeColor, onColorChange, readOnlyReason }: Props) {
  const { t } = useTranslation();

  return (
    <div className="flex shrink-0 items-center gap-1.5" data-testid="dwg-tool-palette">
      {GROUPS.map((g) => (
        <div
          key={g.id}
          role="group"
          aria-label={t(g.labelKey, { defaultValue: g.labelFallback })}
          className="flex items-center gap-0.5 rounded-lg bg-surface-secondary p-0.5"
        >
          {TOOLS.filter((d) => d.group === g.id).map(({ id, icon: Icon, labelKey, labelFallback, shortcut }) => {
            const label = t(labelKey, { defaultValue: labelFallback }) as string;
            const title = shortcut ? `${label} (${shortcut})` : label;
            const locked = !!readOnlyReason && !DWG_NAVIGATE_TOOLS.includes(id);
            return (
              <button
                key={id}
                type="button"
                title={locked ? `${label}: ${readOnlyReason}` : title}
                aria-label={title}
                disabled={locked}
                aria-pressed={activeTool === id}
                data-oe-segment
                data-testid={`dwg-tool-${id}`}
                data-shortcut={shortcut ?? ''}
                onClick={() => onToolChange(id)}
                className={clsx(
                  'flex h-7 w-7 items-center justify-center rounded-sm transition-colors disabled:pointer-events-none disabled:opacity-40',
                  activeTool === id
                    ? 'bg-surface-primary text-oe-blue shadow-sm'
                    : 'text-content-secondary hover:text-content-primary',
                )}
              >
                <Icon size={16} />
              </button>
            );
          })}
        </div>
      ))}

      <div className="mx-1 h-5 w-px shrink-0 bg-border-light" />

      <div
        role="group"
        aria-label={t('dwg_takeoff.markup_colour', { defaultValue: 'Markup colour' })}
        className="flex items-center gap-1.5 px-0.5"
      >
        {PRESET_COLORS.map((color) => (
          <button
            key={color}
            type="button"
            title={color}
            aria-label={t('dwg_takeoff.markup_colour_option', { defaultValue: 'Colour {{color}}', color })}
            aria-pressed={activeColor === color}
            onClick={() => onColorChange(color)}
            className={clsx(
              'h-4 w-4 shrink-0 rounded-full transition-shadow',
              activeColor === color
                ? 'ring-2 ring-oe-blue/60 ring-offset-2 ring-offset-surface-primary'
                : 'hover:ring-2 hover:ring-border hover:ring-offset-1 hover:ring-offset-surface-primary',
            )}
            style={{ backgroundColor: color }}
          />
        ))}
      </div>
    </div>
  );
}
