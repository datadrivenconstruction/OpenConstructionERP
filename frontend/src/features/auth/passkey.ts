// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Browser side of the WebAuthn ceremonies: JSON options in, JSON credential out (base64url). */

type Json = Record<string, unknown>;

const fromB64 = (s: string): ArrayBuffer => {
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (s.length % 4)) % 4));
  const out = new Uint8Array(b.length);
  for (let i = 0; i < b.length; i += 1) out[i] = b.charCodeAt(i);
  return out.buffer;
};

const toB64 = (buf: ArrayBuffer | null): string | null => {
  if (!buf) return null;
  let s = '';
  new Uint8Array(buf).forEach((c) => {
    s += String.fromCharCode(c);
  });
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
};

/** A passkey is bound to a domain name; browsers refuse one on an IP address, which is where the desktop app runs. */
const onIpAddress = (host: string): boolean => /^\d+(\.\d+){3}$/.test(host) || host.includes(':');

export const passkeysSupported = (host: string = globalThis.location?.hostname ?? ''): boolean =>
  !onIpAddress(host) && typeof window !== 'undefined' && typeof window.PublicKeyCredential === 'function' && !!navigator.credentials;

const withIds = (list: unknown) =>
  Array.isArray(list) ? list.map((c: Json) => ({ ...c, id: fromB64(String(c.id)) })) : undefined;

export async function createPasskey(options: Json): Promise<Json> {
  const user = options.user as Json;
  const publicKey = {
    ...options,
    challenge: fromB64(String(options.challenge)),
    user: { ...user, id: fromB64(String(user.id)) },
    excludeCredentials: withIds(options.excludeCredentials),
  } as unknown as PublicKeyCredentialCreationOptions;
  const cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential;
  const res = cred.response as AuthenticatorAttestationResponse;
  return {
    id: cred.id,
    rawId: toB64(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: toB64(res.clientDataJSON),
      attestationObject: toB64(res.attestationObject),
      transports: typeof res.getTransports === 'function' ? res.getTransports() : [],
    },
  };
}

export async function getPasskey(options: Json): Promise<Json> {
  const publicKey = {
    ...options,
    challenge: fromB64(String(options.challenge)),
    allowCredentials: withIds(options.allowCredentials),
  } as unknown as PublicKeyCredentialRequestOptions;
  const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential;
  const res = cred.response as AuthenticatorAssertionResponse;
  return {
    id: cred.id,
    rawId: toB64(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: toB64(res.clientDataJSON),
      authenticatorData: toB64(res.authenticatorData),
      signature: toB64(res.signature),
      userHandle: toB64(res.userHandle),
    },
  };
}
