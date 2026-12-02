import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { MapPin } from 'lucide-react';
import Map, { Marker, NavigationControl } from 'react-map-gl/maplibre';
import type { MapRef } from 'react-map-gl/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';
import '@/shared/lib/mapLibre';
import { useStreetBasemapStyleUrl } from '@/shared/ui/ProjectMap/basemap';
import { useMapLibreLocale } from '@/shared/lib/mapLibreLocale';
import { nudgePin, normalizePin, pinView, type LatLng } from './siteLocation';

/** Thin map glue: all point maths lives in siteLocation.ts. */
export default function SitePinMap({ pin, onPin }: { pin: LatLng | null; onPin: (pt: LatLng) => void }) {
  const { t } = useTranslation();
  const mapRef = useRef<MapRef>(null);
  const style = useStreetBasemapStyleUrl();
  const locale = useMapLibreLocale();
  const place = (lat: number, lng: number) => {
    const pt = normalizePin(lat, lng);
    if (pt) onPin(pt);
  };

  function onKeyDown(e: React.KeyboardEvent) {
    const map = mapRef.current;
    if (!map) return;
    if (!pin) {
      if (e.key !== 'Enter') return;
      const c = map.getCenter();
      place(c.lat, c.lng);
    } else {
      const next = nudgePin(pin, e.key, map.getZoom(), e.shiftKey);
      if (!next) return;
      onPin(next);
    }
    e.preventDefault();
  }

  return (
    <div
      tabIndex={0}
      role="application"
      aria-label={t('projects.pin_map_label', { defaultValue: 'Map for placing the site pin' })}
      onKeyDown={onKeyDown}
      className="h-72 overflow-hidden rounded-xl border border-border-light focus:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
    >
      <Map
        ref={mapRef}
        locale={locale}
        initialViewState={pinView(pin)}
        mapStyle={style}
        style={{ width: '100%', height: '100%' }}
        dragRotate={false}
        cursor="crosshair"
        onClick={(e) => place(e.lngLat.lat, e.lngLat.lng)}
      >
        <NavigationControl position="top-right" showCompass={false} />
        {pin && (
          <Marker
            longitude={pin.lng}
            latitude={pin.lat}
            anchor="bottom"
            draggable
            onDragEnd={(e) => place(e.lngLat.lat, e.lngLat.lng)}
          >
            <span
              aria-label={t('projects.pin_marker_label', { defaultValue: 'Site pin, drag to move' })}
              className="flex h-7 w-7 items-center justify-center rounded-full bg-oe-blue text-white shadow-lg ring-2 ring-white"
            >
              <MapPin size={15} fill="currentColor" strokeWidth={0} />
            </span>
          </Marker>
        )}
      </Map>
    </div>
  );
}
