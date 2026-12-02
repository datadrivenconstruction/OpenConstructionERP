import { describe, expect, it } from 'vitest';
import { addressPatch, buildAddressPayload, formatCoordinates, formatPinText, isShortMapsLink, nudgePin, normalizePin, parseCoordinates, pinView, type SiteAddressFields } from './siteLocation';

const empty: SiteAddressFields = {
  search: '',
  street: '',
  city: '',
  country: '',
  postal: '',
  lat: null,
  lng: null,
  precision: null,
};

describe('buildAddressPayload', () => {
  it('keeps an address typed into the search box when no suggestion was picked', () => {
    const out = buildAddressPayload({ ...empty, search: '6545 W 400 N, Center Township, IN 46115' });
    expect(out?.street).toBe('6545 W 400 N, Center Township, IN 46115');
  });

  it('saves coordinates pasted into the search box as the site point', () => {
    const out = buildAddressPayload({ ...empty, search: '39.6213, -86.0577' });
    expect(out?.lat).toBeCloseTo(39.6213, 6);
    expect(out?.lng).toBeCloseTo(-86.0577, 6);
    expect(out?.coord_source).toBe('pin');
  });

  it('saves coordinates pasted into the street field', () => {
    const out = buildAddressPayload({ ...empty, street: '39°37\'16.7"N 86°03\'27.7"W' });
    expect(out?.lat).toBeCloseTo(39.62131, 4);
    expect(out?.lng).toBeCloseTo(-86.05769, 4);
  });

  it('keeps the structured parts and the picked suggestion point', () => {
    const out = buildAddressPayload({
      ...empty,
      search: '100 Main St, Springfield',
      street: '100 Main St',
      city: 'Springfield',
      country: 'United States',
      lat: 39.8,
      lng: -89.6,
    });
    expect(out).toMatchObject({ street: '100 Main St', city: 'Springfield', lat: 39.8, lng: -89.6, coord_source: 'suggestion' });
  });

  it('returns null when nothing was entered', () => {
    expect(buildAddressPayload(empty)).toBeNull();
  });
});

describe('parseCoordinates', () => {
  it.each([
    ['40.7128, -74.0060', 40.7128, -74.006],
    ['40.7128,-74.0060', 40.7128, -74.006],
    ['(40.7128 -74.0060)', 40.7128, -74.006],
    ['40°42\'46.1"N 74°00\'21.6"W',40.71281, -74.00600],
    ['40° 42′ 46.1″ N, 74° 0′ 21.6″ W', 40.71281, -74.00600],
    ['40.7128° N, 74.0060° W', 40.7128, -74.006],
    ['https://www.google.com/maps/place/X/@40.7128,-74.0060,17z/data=!3m1!4b1!4m6!3m5!1s0x0:0x0!8m2!3d40.7130!4d-74.0062', 40.713, -74.0062],
    ['https://www.google.com/maps/@39.6213,-86.0577,15z', 39.6213, -86.0577],
    ['https://maps.google.com/?q=39.6213,-86.0577', 39.6213, -86.0577],
    ['https://www.google.com/maps/search/?api=1&query=39.6213%2C-86.0577', 39.6213, -86.0577],
    ['https://www.openstreetmap.org/?mlat=39.6213&mlon=-86.0577#map=15/39.6/-86.0', 39.6213, -86.0577],
    ['geo:39.6213,-86.0577', 39.6213, -86.0577],
  ])('parses %s', (input, lat, lng) => {
    const p = parseCoordinates(input);
    expect(p?.lat).toBeCloseTo(lat, 4);
    expect(p?.lng).toBeCloseTo(lng, 4);
  });

  it.each(['1200 5th Ave, New York', '6545 W 400 N', '40 74', '95.1, 10.0', 'https://maps.app.goo.gl/abc123', ''])(
    'rejects %s',
    (input) => {
      expect(parseCoordinates(input)).toBeNull();
    },
  );

  it('flags short maps links it cannot read', () => {
    expect(isShortMapsLink('https://maps.app.goo.gl/abc123')).toBe(true);
    expect(isShortMapsLink('https://www.google.com/maps/@1,2,3z')).toBe(false);
  });
});

describe('addressPatch', () => {
  const stored = { street: '1 Old Rd', city: 'Indianapolis', country: 'United States', lat: 39.7, lng: -86.1, coord_source: 'geocoder', state: 'IN' };

  it('sends the address an edit entered for a project that had none', () => {
    const next = buildAddressPayload({ ...empty, search: '39.6213, -86.0577' });
    expect(addressPatch(null, next)).toMatchObject({ lat: 39.6213, lng: -86.0577, coord_source: 'pin' });
  });

  it('is undefined when nothing changed', () => {
    const next = buildAddressPayload({ ...empty, street: '1 Old Rd', city: 'Indianapolis', country: 'United States' });
    expect(addressPatch(stored, next)).toBeUndefined();
  });

  it('drops the stale point when the text changed without a new point, keeping other keys', () => {
    const next = buildAddressPayload({ ...empty, street: '6545 W 400 N', city: 'Franklin', country: 'United States' });
    expect(addressPatch(stored, next)).toMatchObject({ street: '6545 W 400 N', lat: null, lng: null, state: 'IN' });
  });
});

describe('map pin logic', () => {
  it('marks a dragged point as a manual pin with address precision', () => {
    const out = buildAddressPayload({ ...empty, lat: 1.5, lng: 2.5, pinned: true, precision: 'city' });
    expect(out).toMatchObject({ lat: 1.5, lng: 2.5, coord_source: 'pin', location_precision: 'address' });
  });

  it('keeps suggestion source and precision when not pinned', () => {
    const out = buildAddressPayload({ ...empty, lat: 1.5, lng: 2.5, precision: 'city' });
    expect(out).toMatchObject({ coord_source: 'suggestion', location_precision: 'city' });
  });

  it('wraps longitude, clamps latitude and rounds to 6 decimals', () => {
    expect(normalizePin(95, 190.1234567)).toEqual({ lat: 90, lng: -169.876543 });
    expect(normalizePin(10, -190)).toEqual({ lat: 10, lng: 170 });
    expect(normalizePin(NaN, 0)).toBeNull();
  });

  it('writes pin text that parses back to the same point', () => {
    const pt = { lat: -33.8688, lng: 151.2093 };
    expect(parseCoordinates(formatPinText(pt))).toEqual(pt);
  });

  it('shows hemispheres without any geocoder', () => {
    expect(formatCoordinates({ lat: 39.6213, lng: -86.0577 })).toBe('39.621300° N, 86.057700° W');
    expect(formatCoordinates({ lat: -1, lng: 2 })).toBe('1.000000° S, 2.000000° E');
  });

  it('opens on the pin or on the world', () => {
    expect(pinView({ lat: 1, lng: 2 })).toEqual({ latitude: 1, longitude: 2, zoom: 15 });
    expect(pinView(null).zoom).toBeLessThan(3);
  });

  it('nudges with arrow keys and ignores other keys', () => {
    const pt = { lat: 10, lng: 10 };
    const up = nudgePin(pt, 'ArrowUp', 15);
    expect(up!.lat).toBeGreaterThan(10);
    expect(up!.lng).toBe(10);
    expect(nudgePin(pt, 'ArrowRight', 15)!.lng).toBeGreaterThan(10);
    expect(nudgePin(pt, 'a', 15)).toBeNull();
    expect(nudgePin(pt, 'ArrowUp', 15, true)!.lat - 10).toBeGreaterThan(up!.lat - 10);
  });
});
