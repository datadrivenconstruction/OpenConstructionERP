import { fmtFixed } from '@/shared/lib/formatters';
import type { ProjectAddress } from './api';

export interface LatLng {
  lat: number;
  lng: number;
}

function inRange(lat: number, lng: number): boolean {
  return Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180;
}

function point(lat: number, lng: number): LatLng | null {
  return inRange(lat, lng) ? { lat, lng } : null;
}

const NUM = '[-+]?\\d+(?:[.,]\\d+)?';
// One DMS / decimal-degree component: optional hemisphere before or after,
// degrees with an optional sign, optional minutes and seconds.
const COMPONENT =
  '([NSEW])?\\s*([-+]?\\d+(?:\\.\\d+)?)\\s*(?:°|º|˚|deg)?\\s*' +
  "(?:(\\d+(?:\\.\\d+)?)\\s*(?:'|′|’|min)\\s*)?" +
  '(?:(\\d+(?:\\.\\d+)?)\\s*(?:"|″|”|\'\'|sec)\\s*)?([NSEW])?';
const DMS_RE = new RegExp(`^\\s*${COMPONENT}\\s*[,;/]?\\s*${COMPONENT}\\s*$`, 'i');
const DECIMAL_PAIR_RE = new RegExp(`^\\s*\\(?\\s*(${NUM.replace('[.,]', '\\.')})\\s*([,;]|\\s)\\s*(${NUM.replace('[.,]', '\\.')})\\s*\\)?\\s*$`);

function fromDms(m: RegExpMatchArray, offset: number): { value: number; hemi: string | null; marked: boolean } {
  const hemi = (m[offset] || m[offset + 4] || '').toUpperCase() || null;
  const deg = parseFloat(m[offset + 1] ?? '0');
  const min = m[offset + 2] ? parseFloat(m[offset + 2] ?? '0') : 0;
  const sec = m[offset + 3] ? parseFloat(m[offset + 3] ?? '0') : 0;
  let value = Math.abs(deg) + min / 60 + sec / 3600;
  if (deg < 0 || hemi === 'S' || hemi === 'W') value = -value;
  return { value, hemi, marked: hemi !== null || !!m[offset + 2] };
}

function parseFromUrl(text: string): LatLng | null {
  if (!/^(https?:\/\/|geo:)/i.test(text)) return null;
  let decoded = text;
  try {
    decoded = decodeURIComponent(text);
  } catch {
    // keep the raw text
  }
  const pair = `(${NUM.replace('[.,]', '\\.')}),\\s*(${NUM.replace('[.,]', '\\.')})`;
  // The place marker (!3d..!4d..) wins over the viewport centre (@lat,lng).
  const patterns = [
    /!3d([-+]?\d+(?:\.\d+)?)!4d([-+]?\d+(?:\.\d+)?)/,
    new RegExp(`^geo:${pair}`, 'i'),
    new RegExp(`[?&](?:q|query|ll|center|destination|daddr|sll|mlat)=(?:loc:)?${pair}`, 'i'),
    new RegExp(`@${pair}`),
  ];
  for (const re of patterns) {
    const m = decoded.match(re);
    if (m) return point(parseFloat(m[1] ?? ''), parseFloat(m[2] ?? ''));
  }
  const osm = decoded.match(/[?&]mlat=([-+]?\d+(?:\.\d+)?)&mlon=([-+]?\d+(?:\.\d+)?)/i) ?? decoded.match(/#map=\d+\/([-+]?\d+(?:\.\d+)?)\/([-+]?\d+(?:\.\d+)?)/);
  return osm ? point(parseFloat(osm[1] ?? ''), parseFloat(osm[2] ?? '')) : null;
}

/**
 * Read a site point from what people paste out of a maps app: a decimal pair
 * ("39.6213, -86.0577"), degrees-minutes-seconds with hemispheres, or a maps
 * link carrying the point (@lat,lng, !3d!4d, ?q=lat,lng, geo:). Street
 * addresses never parse: a bare pair must be the whole input.
 */
export function parseCoordinates(input: string | null | undefined): LatLng | null {
  const text = (input ?? '').trim();
  if (!text) return null;
  const fromUrl = parseFromUrl(text);
  if (fromUrl || /^(https?:|geo:)/i.test(text)) return fromUrl;
  const dec = text.match(DECIMAL_PAIR_RE);
  if (dec) {
    // Two bare integers separated by a space read like a house number; need a comma or a decimal.
    if ((dec[2] ?? '').trim() === '' && !(dec[1] ?? '').includes('.') && !(dec[3] ?? '').includes('.')) return null;
    return point(parseFloat(dec[1] ?? ''), parseFloat(dec[3] ?? ''));
  }
  const m = text.match(DMS_RE);
  if (!m) return null;
  const a = fromDms(m, 1);
  const b = fromDms(m, 6);
  if (!a.marked || !b.marked) return null;
  // "86°W 39°N" order: a component marked E/W is the longitude.
  if (a.hemi === 'E' || a.hemi === 'W' || b.hemi === 'N' || b.hemi === 'S') return point(b.value, a.value);
  return point(a.value, b.value);
}

/** A shortened maps link hides the point behind a redirect we do not follow. */
export function isShortMapsLink(input: string | null | undefined): boolean {
  return /^https?:\/\/(maps\.app\.goo\.gl|goo\.gl\/maps|g\.co\/kgs|maps\.apple\.com\/\?.*auid)/i.test((input ?? '').trim());
}

/** What the site-address step of the project wizard holds. */
export interface SiteAddressFields {
  search: string;
  street: string;
  city: string;
  country: string;
  postal: string;
  /** Point of a picked suggestion; null when none was picked. */
  lat: number | null;
  lng: number | null;
  precision: ProjectAddress['location_precision'] | null;
  /** True when lat/lng were set by clicking or dragging the pin, not by a suggestion. */
  pinned?: boolean;
}

/**
 * The ``address`` object the wizard sends, or null when nothing was entered.
 * Text typed into the search box without picking a suggestion is kept as the
 * street line, and pasted coordinates become the site point, so an address the
 * geocoder cannot find is still saved and shown.
 */
export function buildAddressPayload(f: SiteAddressFields): ProjectAddress | null {
  const search = f.search.trim();
  const streetText = f.street.trim();
  const searchPoint = parseCoordinates(search);
  const streetPoint = searchPoint ? null : parseCoordinates(streetText);
  const picked = f.lat != null && f.lng != null && inRange(f.lat, f.lng) ? { lat: f.lat, lng: f.lng } : null;
  const pasted = searchPoint ?? streetPoint;
  const pt = picked ?? pasted;

  let street = streetPoint ? '' : streetText;
  const city = f.city.trim();
  const country = f.country.trim();
  const postal = f.postal.trim();
  if (!street && !city && !country && !postal && search && !searchPoint && !isShortMapsLink(search)) {
    street = search;
  }
  if (!street && !city && !country && !postal && !pt) return null;
  return {
    street: street || null,
    city: city || null,
    country: country || null,
    postal_code: postal || null,
    lat: pt?.lat ?? null,
    lng: pt?.lng ?? null,
    coord_source: picked ? (f.pinned ? 'pin' : 'suggestion') : pasted ? 'pin' : null,
    location_precision: picked && !f.pinned ? (f.precision ?? null) : picked || pasted ? 'address' : (f.precision ?? null),
  };
}

const TEXT_KEYS = ['street', 'city', 'country', 'postal_code'] as const;

/**
 * The address a project edit should PATCH, or undefined when the site address
 * did not change. Merges onto the stored address so fields this form does not
 * show survive; a changed text with no new point drops the stale point so the
 * map geocodes the new address instead of pinning the old site.
 */
export function addressPatch(
  existing: ProjectAddress | null | undefined,
  next: ProjectAddress | null,
): ProjectAddress | null | undefined {
  const prev = existing ?? null;
  if (!next) {
    const hadSomething = !!prev && (TEXT_KEYS.some((k) => !!prev[k]) || prev.lat != null);
    return hadSomething ? null : undefined;
  }
  const textChanged = TEXT_KEYS.some((k) => (prev?.[k] ?? null) !== (next[k] ?? null));
  const pointChanged = next.lat != null && (next.lat !== prev?.lat || next.lng !== prev?.lng);
  if (!textChanged && !pointChanged) return undefined;
  const merged: ProjectAddress = { ...(prev ?? {}), ...next };
  if (next.lat == null) {
    if (textChanged) {
      merged.lat = null;
      merged.lng = null;
      merged.coord_source = null;
      merged.coord_conflict = null;
    } else {
      merged.lat = prev?.lat ?? null;
      merged.lng = prev?.lng ?? null;
      merged.coord_source = prev?.coord_source ?? null;
    }
  } else {
    merged.coord_at = new Date().toISOString();
    merged.coord_conflict = null;
  }
  return merged;
}

/** A point from the map (click, drag end or arrow nudge): longitude wrapped, latitude clamped, 6 decimals. */
export function normalizePin(lat: number, lng: number): LatLng | null {
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  const wrapped = ((((lng + 180) % 360) + 360) % 360) - 180;
  const r = (v: number) => Math.round(v * 1e6) / 1e6;
  return { lat: r(Math.max(-90, Math.min(90, lat))), lng: r(wrapped === -180 && lng > 0 ? 180 : wrapped) };
}

/** Text for the search box that parseCoordinates reads back: "39.621300, -86.057700". */
export function formatPinText(pt: LatLng): string {
  return `${pt.lat.toFixed(6)}, ${pt.lng.toFixed(6)}`;
}

/** Offline readout of a point with hemispheres: "39.621300° N, 86.057700° W". */
export function formatCoordinates(pt: LatLng): string {
  const part = (v: number, pos: string, neg: string) => `${fmtFixed(Math.abs(v), 6)}° ${v < 0 ? neg : pos}`;
  return `${part(pt.lat, 'N', 'S')}, ${part(pt.lng, 'E', 'W')}`;
}

/** Where the picker map opens: on the pin when there is one, else on the whole world. */
export function pinView(pt: LatLng | null): { latitude: number; longitude: number; zoom: number } {
  return pt ? { latitude: pt.lat, longitude: pt.lng, zoom: 15 } : { latitude: 20, longitude: 0, zoom: 1.5 };
}

const ARROWS: Record<string, [number, number]> = {
  ArrowUp: [1, 0],
  ArrowDown: [-1, 0],
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
};

/** Keyboard move of the pin by about a quarter of the visible span; null for other keys. */
export function nudgePin(pt: LatLng, key: string, zoom: number, big = false): LatLng | null {
  const dir = ARROWS[key];
  if (!dir) return null;
  const step = (180 / 2 ** zoom / 8) * (big ? 4 : 1);
  return normalizePin(pt.lat + dir[0] * step, pt.lng + dir[1] * step);
}
