// Design module (ERP side of the design editor link).
/**
 * `ddc-web-bridge/1` (contract/README.md §11): the messages between this page and the browser editor. Every message
 * from the editor is checked against the contract schema before the host acts on it.
 */
import rawSchema from '../data/web-bridge.schema.json';
import rawEditorSchema from '../data/web-editor.schema.json';
import { validate, type Schema, type SchemaError } from '../data/schemaCheck';

export const BRIDGE_VERSION = 1;
const SCHEMA = rawSchema as unknown as { $defs: Record<string, Schema> };

export type Binary = ArrayBuffer | Uint8Array | string;
export type ErrorCode = 'locked' | 'no_permission' | 'rejected' | 'too_large' | 'integrity' | 'network' | 'version'
  | 'unavailable' | 'declined' | 'not_found' | 'other';
export interface BridgeError { code: ErrorCode; status?: number; message: string }
export interface SelectedElement { element_key: string; ifc_class?: string; type_key?: string }
export interface RevisionFile { path: string; role: string; url: string; bytes: number }
export interface RevisionRef { revision_id: string; number: number; status: 'shared' | 'published' }
export interface DraftRef { revision_id: string; updated_at: string; element_count: number }
export const DRAFT_FILE = 'draft.ddcrev';

export interface OpenMsg {
  bridge: 1; type: 'open';
  project: { id: string; name: string };
  brief: Record<string, unknown> | null;
  brief_version: number | null;
  revision: (RevisionRef & { files: RevisionFile[] }) | null;
  draft: (DraftRef & { parent_revision_id: string | null }) | null;
  mode: 'edit' | 'view';
  locale: string;
  theme: 'light' | 'dark';
  permissions: { can_edit: boolean; can_accept: boolean };
  /** `model` is a display name only: no key or address ever crosses the bridge. */
  ai: { available: boolean; chat?: boolean; model?: string };
  /** title_bar false: the ERP bar carries the editor's title row (undo, redo, import, search, settings, help). */
  ui?: { title_bar?: boolean };
  /** What the ERP answers beside the chat: erp_query topics, and its revision step on create_revision. */
  erp?: { read?: ErpTopic[]; create_revision?: boolean };
}

/** Topics of erp_query; the host lists in open.erp.read only those it answers truthfully. */
export const ERP_TOPICS = ['estimate', 'rules', 'revision'] as const;
export type ErpTopic = typeof ERP_TOPICS[number];
export interface ErpEstimatePosition {
  code?: string; name: string; unit?: string; qty?: number; rate?: number | null; amount: number; elements?: string[];
}
export interface ErpEstimate {
  currency?: string; total: number; truncated?: boolean; draft_revision_id?: string; positions?: ErpEstimatePosition[];
}
export interface ErpRuleFinding { id?: string; title: string; severity?: string; status?: string; elements?: string[] }
export interface ErpRevisionState { number?: number | null; status?: string; approval?: string }
export interface ErpAnswer { estimate?: ErpEstimate; rules?: ErpRuleFinding[]; revision?: ErpRevisionState }

/** Title-row commands the ERP bar may send; the editor runs nothing else. */
export const HOST_COMMANDS = ['edit.undo', 'edit.redo', 'file.import', 'app.palette', 'mgr.settings', 'app.help'] as const;
export type HostCommand = typeof HOST_COMMANDS[number];
export interface UndoState { undo: boolean; redo: boolean }

/** Wire of the editor's AI envelopes (host_bridge.rs). */
export const AI_WIRE = 'ddc-web-bridge/1';
/** Kinds the editor's host_bridge `error_of` knows; anything else reads as a generic host error. */
export type AiErrorKind = 'auth' | 'rate_limited' | 'context_too_long' | 'no_tools' | 'blocked' | 'network' | 'http'
  | 'cancelled';
export type AiReply = Record<string, unknown> & { bridge: typeof AI_WIRE };

export type EditorMsg =
  | { bridge: 1; type: 'ready'; versions: number[]; editor: { name: string; version: string } }
  | { bridge: 1; type: 'dirty'; dirty: boolean }
  | { bridge: 1; type: 'save'; request_id: string; package: Binary; package_bytes: number; package_sha256: string }
  | { bridge: 1; type: 'ai_request'; request_id: string; action: 'brief_from_text'; text: string }
  | { bridge: 1; type: 'ai_request'; request_id: string; action: 'chat' | 'models'; request?: Record<string, unknown> }
  | { bridge: 1; type: 'read_file'; request_id: string; path: string }
  | { bridge: 1; type: 'state'; undo: boolean; redo: boolean }
  | { bridge: 1; type: 'select'; elements: SelectedElement[] }
  | { bridge: 1; type: 'erp_query'; request_id: string; topics: ErpTopic[]; draft_revision_id?: string }
  | { bridge: 1; type: 'create_revision'; draft_revision_id?: string }
  | { bridge: 1; type: 'ai_setup' };

export type HostMsg =
  | OpenMsg
  | { bridge: 1; type: 'refused'; supported: number[] }
  | { bridge: 1; type: 'settings'; locale: string; theme: 'light' | 'dark' }
  | { bridge: 1; type: 'save_result'; request_id: string; ok: boolean; draft?: DraftRef; error?: BridgeError }
  | { bridge: 1; type: 'ai_result'; request_id: string; status: 'confirmed' | 'declined' | 'unavailable' | 'failed';
      brief_version?: number; brief?: Record<string, unknown>; confirmed?: string[]; error?: BridgeError;
      reply?: Record<string, unknown> }
  | { bridge: 1; type: 'file'; request_id: string; ok: boolean; bytes?: Binary; error?: BridgeError }
  | { bridge: 1; type: 'command'; id: HostCommand }
  | { bridge: 1; type: 'select'; elements: SelectedElement[] }
  | ({ bridge: 1; type: 'erp_result'; request_id: string; ok: boolean; error?: BridgeError } & ErpAnswer);

const FROM_EDITOR = new Set(['ready', 'dirty', 'save', 'ai_request', 'read_file', 'select', 'state', 'erp_query',
  'create_revision', 'ai_setup']);
const FROM_HOST = new Set(['open', 'refused', 'settings', 'save_result', 'ai_result', 'file', 'select', 'command',
  'erp_result']);
const BINARY = new Set(['package', 'bytes']);

/** Binary members are not JSON: check them here, then the rest against the schema with a placeholder. */
function jsonShape(msg: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(msg)) out[k] = BINARY.has(k) && isBinary(v) ? '' : v;
  return out;
}

export function isBinary(v: unknown): v is Binary {
  return v instanceof ArrayBuffer || v instanceof Uint8Array || typeof v === 'string';
}

/** Schema problems of a message of one direction; [] = valid. */
export function checkMessage(msg: unknown, from: 'editor' | 'host'): SchemaError[] {
  if (typeof msg !== 'object' || msg === null || Array.isArray(msg)) return [{ pointer: '', code: 'type', param: 'object' }];
  const m = msg as Record<string, unknown>;
  const allowed = from === 'editor' ? FROM_EDITOR : FROM_HOST;
  if (typeof m.type !== 'string' || !allowed.has(m.type)) return [{ pointer: '/type', code: 'enum', param: [...allowed].join(', ') }];
  for (const k of BINARY) if (k in m && !isBinary(m[k])) return [{ pointer: `/${k}`, code: 'type', param: 'binary' }];
  return validate(jsonShape(m), { $defs: SCHEMA.$defs, $ref: `#/$defs/${m.type}` });
}

export function isEditorMsg(msg: unknown): msg is EditorMsg {
  return checkMessage(msg, 'editor').length === 0;
}

/** Bytes of a binary field (base64 when a JSON carrier was used). */
export function toBytes(b: Binary): Uint8Array {
  if (b instanceof Uint8Array) return b;
  if (b instanceof ArrayBuffer) return new Uint8Array(b);
  const raw = atob(b);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes as BufferSource);
  return [...new Uint8Array(digest)].map((x) => x.toString(16).padStart(2, '0')).join('');
}

/* ── Bundle manifest ddc-web-editor/1 ─────────────────────────────────── */

export interface EditorBundle {
  schema: 'ddc-web-editor/1';
  version: string;
  bridge: number[];
  entry: string;
  /** `load` on_demand: the page fetches it itself when needed (locale catalogs, script fonts). */
  files: { path: string; bytes: number; sha256: string; load?: 'start' | 'on_demand' }[];
}

export function checkBundle(doc: unknown): SchemaError[] {
  return validate(doc, rawEditorSchema as unknown as Schema);
}

/** Files the ERP downloads before the first open. */
export function startFiles(b: EditorBundle): EditorBundle['files'] {
  return b.files.filter((f) => f.load !== 'on_demand');
}

export function bundleBytes(b: EditorBundle): number {
  return startFiles(b).reduce((s, f) => s + f.bytes, 0);
}
