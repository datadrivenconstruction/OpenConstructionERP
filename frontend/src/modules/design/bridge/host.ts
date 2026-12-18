// Design module (ERP side of the design editor link).
/**
 * ERP side of `ddc-web-bridge/1`: two carriers (JS module mounted on an element, sandboxed iframe) behind one Port,
 * and the host that answers the editor. Free of React and of ERP calls: the page passes the handlers.
 */
import {
  AI_WIRE, BRIDGE_VERSION, DRAFT_FILE, checkMessage, sha256Hex, toBytes,
  type AiErrorKind, type AiReply, type BridgeError, type EditorMsg, type ErrorCode, type HostMsg, type DraftRef, type OpenMsg, type SelectedElement,
  type HostCommand, type UndoState, type ErpAnswer, type ErpTopic,
} from './protocol';

export interface Port {
  send(msg: HostMsg, transfer?: Transferable[]): void;
  listen(cb: (msg: unknown) => void): () => void;
  close(): void;
}

/** What a bundle entry `*.js` exports. */
export interface EditorModule {
  mount(element: HTMLElement, host: { post(msg: unknown, transfer?: Transferable[]): void }): Promise<{
    post(msg: unknown, transfer?: Transferable[]): void;
    unmount(): void;
  }>;
}

/** Messages the editor posts before the host listens (its `ready` during mount) are kept, not lost. */
function inbox() {
  const early: unknown[] = [];
  let sink: ((m: unknown) => void) | null = null;
  return {
    push: (m: unknown) => (sink ? sink(m) : early.push(m)),
    listen(cb: (m: unknown) => void) {
      sink = cb;
      for (const m of early.splice(0)) cb(m);
      return () => { sink = null; };
    },
  };
}

export async function modulePort(mod: EditorModule, element: HTMLElement): Promise<Port> {
  if (typeof mod?.mount !== 'function') throw new Error('editor bundle has no mount()');
  const box = inbox();
  const handle = await mod.mount(element, { post: (m) => box.push(m) });
  return {
    send: (m, transfer) => handle.post(m, transfer),
    listen: box.listen,
    close: () => handle.unmount(),
  };
}

/**
 * The frame is sandboxed without same-origin, so its origin is opaque ("null") and replies go to '*'; what makes a
 * message the editor's is that it comes from this frame's window.
 */
export function framePort(frame: HTMLIFrameElement, win: Window = window): Port {
  const box = inbox();
  const onMessage = (e: MessageEvent) => {
    if (e.source && e.source === frame.contentWindow) box.push(e.data);
  };
  win.addEventListener('message', onMessage);
  return {
    send: (m, transfer) => frame.contentWindow?.postMessage(m, '*', transfer ?? []),
    listen: box.listen,
    close: () => win.removeEventListener('message', onMessage),
  };
}

export class BridgeFailure extends Error {
  constructor(public readonly error: BridgeError) {
    super(error.message);
  }
}

export interface HostHandlers {
  open(): Promise<OpenMsg>;
  /** Autosave: store the package as the person's draft. */
  save(bytes: Uint8Array): Promise<DraftRef>;
  ai(text: string): Promise<Omit<Extract<HostMsg, { type: 'ai_result' }>, 'bridge' | 'type' | 'request_id'>>;
  /** The editor's own AI conversation (op chat or models), answered by the ERP's AI settings. */
  aiChat?(request: Record<string, unknown>): Promise<AiReply>;
  readFile(path: string): Promise<Uint8Array>;
  select(elements: SelectedElement[]): void;
  dirty(dirty: boolean): void;
  state(state: BridgeState): void;
  /** Undo and redo availability, sent only by an editor whose title row the ERP bar carries. */
  undo?(state: UndoState): void;
  /** erp_query: the ERP's own figures for the topics open.erp.read offers; read-only. */
  erp?(query: { topics: ErpTopic[]; draft_revision_id?: string }): Promise<ErpAnswer>;
  /** The chat's "Create revision": the page's own revision step for the stored draft. */
  createRevision?(draftRevisionId: string | undefined): void;
  /** The chat's "Set up in ERP" while no AI is configured: the page opens its AI settings. */
  aiSetup?(): void;
}

export type BridgeState =
  | { status: 'connecting' }
  | { status: 'open'; editor: { name: string; version: string } }
  | { status: 'refused'; versions: number[] }
  | { status: 'failed'; reason: string };

/** ERP errors as the bridge names them; anything without an HTTP status is the network. */
export function bridgeError(err: unknown): BridgeError {
  if (err instanceof BridgeFailure) return err.error;
  const status = typeof (err as { status?: unknown })?.status === 'number' ? (err as { status: number }).status : 0;
  const message = err instanceof Error ? err.message : String(err);
  const code: ErrorCode = status === 0 ? 'network'
    : status === 409 ? 'locked'
      : status === 401 || status === 403 ? 'no_permission'
        : status === 413 ? 'too_large'
          : status === 422 || status === 400 ? 'rejected'
            : status === 426 ? 'version'
              : status === 404 ? 'not_found'
                : status === 503 ? 'unavailable' : 'other';
  return { code, ...(status ? { status } : {}), message: message.slice(0, 4000) };
}

/** An ERP-side failure of the chat call, in the error shape the editor reads. */
export function aiErrorReply(err: unknown): AiReply {
  const status = typeof (err as { status?: unknown })?.status === 'number' ? (err as { status: number }).status : 0;
  const message = (err instanceof Error ? err.message : String(err)).slice(0, 500);
  const kind: AiErrorKind = status === 0 ? 'network'
    : status === 429 ? 'rate_limited'
      : status === 401 ? 'auth'
        : status === 403 ? 'blocked' : 'http';
  return {
    bridge: AI_WIRE,
    error: { kind, message, ...(kind === 'rate_limited' ? { retry_after_s: 60 } : {}), ...(kind === 'http' ? { status } : {}) },
  };
}

const MAX_AI_REQUEST_BYTES = 2 * 1024 * 1024;

export interface BridgeHost {
  /** Send open again: a revision was made from the draft, or the chain tip moved. */
  reopen(): Promise<void>;
  /** Highlight elements the person picked in an ERP list. */
  select(elements: SelectedElement[]): void;
  settings(locale: string, theme: 'light' | 'dark'): void;
  /** A button of the ERP bar that stands in for the editor's title row. */
  command(id: HostCommand): void;
  close(): void;
}

export function connectBridge(port: Port, h: HostHandlers, opts: { readyTimeoutMs?: number } = {}): BridgeHost {
  let open = false;
  let opened: OpenMsg | null = null;
  let closed = false;
  let saving = false;
  const send = (m: HostMsg, transfer?: Transferable[]) => { if (!closed) port.send(m, transfer); };
  h.state({ status: 'connecting' });
  const timer = setTimeout(() => {
    if (!open && !closed) h.state({ status: 'failed', reason: 'no ready message from the editor' });
  }, opts.readyTimeoutMs ?? 30_000);

  const onReady = async (m: Extract<EditorMsg, { type: 'ready' }>) => {
    clearTimeout(timer);
    if (!m.versions.includes(BRIDGE_VERSION)) {
      send({ bridge: 1, type: 'refused', supported: [BRIDGE_VERSION] });
      h.state({ status: 'refused', versions: m.versions });
      return;
    }
    try {
      opened = await h.open();
      // open first: the editor may ask for the model's files while it still handles this message
      open = true;
      send(opened);
      h.state({ status: 'open', editor: m.editor });
    } catch (e) {
      h.state({ status: 'failed', reason: e instanceof Error ? e.message : String(e) });
    }
  };

  const onSave = async (m: Extract<EditorMsg, { type: 'save' }>) => {
    const reply = (r: { ok: true; draft: DraftRef } | { ok: false; error: BridgeError }) =>
      send({ bridge: 1, type: 'save_result', request_id: m.request_id, ...r });
    if (opened?.mode !== 'edit') return reply({ ok: false, error: { code: 'no_permission', message: 'view only here' } });
    if (saving) return reply({ ok: false, error: { code: 'other', message: 'a save is already running' } });
    saving = true;
    try {
      const bytes = toBytes(m.package);
      if (bytes.byteLength !== m.package_bytes || (await sha256Hex(bytes)) !== m.package_sha256) {
        return reply({ ok: false, error: { code: 'integrity', message: 'package size or SHA-256 does not match' } });
      }
      reply({ ok: true, draft: await h.save(bytes) });
    } catch (e) {
      reply({ ok: false, error: bridgeError(e) });
    } finally {
      saving = false;
    }
  };

  const onAiChat = async (m: Extract<EditorMsg, { type: 'ai_request'; action: 'chat' | 'models' }>) => {
    const result = (status: 'confirmed' | 'unavailable' | 'failed', reply: AiReply) =>
      send({ bridge: 1, type: 'ai_result', request_id: m.request_id, status, reply });
    if (!h.aiChat || !opened?.ai.available) {
      return result('unavailable', { bridge: AI_WIRE, error: { kind: 'blocked', message: 'No AI is set up in the ERP (Settings > AI)' } });
    }
    const request = m.request ?? { bridge: AI_WIRE, op: m.action };
    if (new TextEncoder().encode(JSON.stringify(request)).byteLength > MAX_AI_REQUEST_BYTES) {
      return result('failed', { bridge: AI_WIRE, error: { kind: 'http', status: 413, message: 'request over 2 MB' } });
    }
    try {
      const reply = await h.aiChat({ ...request, op: m.action });
      result(reply.error ? 'failed' : 'confirmed', reply);
    } catch (e) {
      result('failed', aiErrorReply(e));
    }
  };

  const onAi = async (m: Extract<EditorMsg, { type: 'ai_request' }>) => {
    if (m.action !== 'brief_from_text') return onAiChat(m);
    const text = m.text;
    try {
      if (!text) throw new BridgeFailure({ code: 'rejected', message: 'brief_from_text needs text' });
      send({ bridge: 1, type: 'ai_result', request_id: m.request_id, ...(await h.ai(text)) });
    } catch (e) {
      send({ bridge: 1, type: 'ai_result', request_id: m.request_id, status: 'failed', error: bridgeError(e) });
    }
  };

  const onRead = async (m: Extract<EditorMsg, { type: 'read_file' }>) => {
    try {
      const listed = opened?.revision?.files.some((f) => f.path === m.path) || (m.path === DRAFT_FILE && opened?.draft);
      if (!listed) {
        throw new BridgeFailure({ code: 'not_found', message: `not a file of the open revision: ${m.path}` });
      }
      const bytes = await h.readFile(m.path);
      const copy = bytes.slice();
      send({ bridge: 1, type: 'file', request_id: m.request_id, ok: true, bytes: copy }, [copy.buffer]);
    } catch (e) {
      send({ bridge: 1, type: 'file', request_id: m.request_id, ok: false, error: bridgeError(e) });
    }
  };

  const onErpQuery = async (m: Extract<EditorMsg, { type: 'erp_query' }>) => {
    const offered = new Set(opened?.erp?.read ?? []);
    const topics = m.topics.filter((x) => offered.has(x));
    try {
      if (!h.erp || !topics.length) throw new BridgeFailure({ code: 'unavailable', message: 'the ERP offers none of these topics' });
      const a = await h.erp({ topics, ...(m.draft_revision_id ? { draft_revision_id: m.draft_revision_id } : {}) });
      // only what was asked and offered travels back, whatever the handler returned
      const answer: ErpAnswer = {};
      if (topics.includes('estimate') && a.estimate) answer.estimate = a.estimate;
      if (topics.includes('rules') && a.rules) answer.rules = a.rules;
      if (topics.includes('revision') && a.revision) answer.revision = a.revision;
      send({ bridge: 1, type: 'erp_result', request_id: m.request_id, ok: true, ...answer });
    } catch (e) {
      send({ bridge: 1, type: 'erp_result', request_id: m.request_id, ok: false, error: bridgeError(e) });
    }
  };

  const stop = port.listen((raw) => {
    if (closed || checkMessage(raw, 'editor').length) return; // not ours or malformed: never acted on
    const m = raw as EditorMsg;
    if (m.type === 'ready') { void onReady(m); return; }
    if (!open) return;
    if (m.type === 'save') void onSave(m);
    else if (m.type === 'ai_request') void onAi(m);
    else if (m.type === 'read_file') void onRead(m);
    else if (m.type === 'select') h.select(m.elements);
    else if (m.type === 'dirty') h.dirty(m.dirty);
    else if (m.type === 'state') h.undo?.({ undo: m.undo, redo: m.redo });
    else if (m.type === 'erp_query') void onErpQuery(m);
    else if (m.type === 'create_revision') {
      if (opened?.erp?.create_revision && opened.mode === 'edit' && opened.permissions.can_edit) h.createRevision?.(m.draft_revision_id);
    } else if (m.type === 'ai_setup') {
      if (!opened?.ai.available) h.aiSetup?.();
    }
  });

  return {
    reopen: async () => {
      if (!open) return;
      opened = await h.open();
      send(opened);
    },
    select: (elements) => { if (open) send({ bridge: 1, type: 'select', elements }); },
    settings: (locale, theme) => { if (open) send({ bridge: 1, type: 'settings', locale, theme }); },
    command: (id) => { if (open) send({ bridge: 1, type: 'command', id }); },
    close() {
      closed = true;
      clearTimeout(timer);
      stop();
      port.close();
    },
  };
}
