import { Suspense, lazy, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Map as MapIcon, X } from 'lucide-react';
import { formatCoordinates, type LatLng } from './siteLocation';

const SitePinMap = lazy(() => import('./SitePinMap'));

/**
 * Click or drag a pin to set the site point. Works without any geocoder; the
 * coordinate text box stays the keyboard fallback (the map also takes arrow keys).
 */
export function SitePinPicker({
  pin,
  onPin,
  onClear,
  defaultOpen = false,
}: {
  pin: LatLng | null;
  onPin: (pt: LatLng) => void;
  onClear: () => void;
  defaultOpen?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="inline-flex items-center gap-1.5 rounded-md border border-border-medium px-3 py-1.5 text-xs font-medium text-content-primary hover:bg-surface-secondary"
        >
          <MapIcon size={14} />
          {open
            ? t('projects.pin_hide_map', { defaultValue: 'Hide map' })
            : t('projects.pin_pick_on_map', { defaultValue: 'Pick on map' })}
        </button>
        {pin && (
          <>
            <span className="text-xs text-content-secondary" role="status">
              {t('projects.pin_set', { defaultValue: 'Site pin: {{coords}}', coords: formatCoordinates(pin) })}
            </span>
            <button
              type="button"
              onClick={onClear}
              aria-label={t('projects.pin_clear', { defaultValue: 'Remove pin' })}
              title={t('projects.pin_clear', { defaultValue: 'Remove pin' })}
              className="rounded p-1 text-content-tertiary hover:text-content-primary"
            >
              <X size={14} />
            </button>
          </>
        )}
      </div>
      {open && (
        <>
          <p className="text-2xs text-content-tertiary">
            {t('projects.pin_map_hint', {
              defaultValue:
                'Click the map to place the pin, drag it to adjust. You can also type coordinates in the search box.',
            })}
          </p>
          <Suspense fallback={<div className="h-72 animate-pulse rounded-xl bg-surface-secondary" />}>
            <SitePinMap pin={pin} onPin={onPin} />
          </Suspense>
        </>
      )}
    </div>
  );
}
