// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** "Customize menu" button. It starts above the menu; a small arrow beside it
 *  moves it below the module list and back. The choice stays on this device. */
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDownToLine, ArrowUpToLine, SlidersHorizontal } from 'lucide-react';
import clsx from 'clsx';

export const MENU_CUSTOMIZE_PLACE_KEY = 'oe_menu_customize_place_v1';

export type MenuCustomizePlace = 'top' | 'bottom';

function readPlace(): MenuCustomizePlace {
  try {
    return localStorage.getItem(MENU_CUSTOMIZE_PLACE_KEY) === 'bottom' ? 'bottom' : 'top';
  } catch {
    return 'top';
  }
}

export function useMenuCustomizePlace(): [MenuCustomizePlace, (place: MenuCustomizePlace) => void] {
  const [place, setPlace] = useState<MenuCustomizePlace>(readPlace);
  const move = useCallback((next: MenuCustomizePlace) => {
    setPlace(next);
    try {
      localStorage.setItem(MENU_CUSTOMIZE_PLACE_KEY, next);
    } catch {
      /* storage unavailable: applies until reload */
    }
  }, []);
  return [place, move];
}

export function MenuCustomizeButton({
  place,
  iconified,
  onOpen,
  onMove,
}: {
  place: MenuCustomizePlace;
  iconified: boolean;
  onOpen: () => void;
  onMove: (place: MenuCustomizePlace) => void;
}) {
  const { t } = useTranslation();
  const label = t('menu_studio.customize', { defaultValue: 'Customize menu' });
  const atTop = place === 'top';
  const moveLabel = atTop
    ? t('menu_studio.move_to_bottom', { defaultValue: 'Move this button to the bottom of the menu' })
    : t('menu_studio.move_to_top', { defaultValue: 'Move this button to the top of the menu' });
  const MoveIcon = atTop ? ArrowDownToLine : ArrowUpToLine;
  const surface =
    'flex h-7 items-center justify-center rounded-lg border border-border-light bg-surface-secondary/30 transition-colors hover:border-content-tertiary hover:bg-surface-secondary hover:text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue/40';

  return (
    <div
      data-testid="sidebar-customize-row"
      data-place={place}
      className={clsx('flex items-center gap-1 pb-1 pt-1', iconified ? 'justify-center px-1' : 'px-3')}
    >
      <button
        type="button"
        onClick={onOpen}
        data-testid="sidebar-customize-menu"
        title={label}
        aria-label={iconified ? label : undefined}
        className={clsx(surface, 'text-content-secondary', iconified ? 'w-7' : 'min-w-0 flex-1 gap-1.5 px-2.5')}
      >
        <SlidersHorizontal size={12} strokeWidth={2} className="shrink-0" aria-hidden />
        {!iconified && <span className="truncate text-2xs font-medium">{label}</span>}
      </button>
      {!iconified && (
        <button
          type="button"
          onClick={() => onMove(atTop ? 'bottom' : 'top')}
          data-testid="sidebar-customize-move"
          title={moveLabel}
          aria-label={moveLabel}
          className={clsx(surface, 'w-7 shrink-0 text-content-tertiary')}
        >
          <MoveIcon size={12} strokeWidth={2} aria-hidden />
        </button>
      )}
    </div>
  );
}
