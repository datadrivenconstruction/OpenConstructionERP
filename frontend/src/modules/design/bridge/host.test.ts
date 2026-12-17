import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHash } from 'node:crypto';
import { BridgeFailure, aiErrorReply, connectBridge, framePort, modulePort, type HostHandlers, type Port } from './host';
import { checkMessage, type HostMsg, type OpenMsg } from './protocol';

const PID = '746402cb-14a8-430c-b3b9-9c6908fa75d7';
const RID = '9c1d2e3f-4a5b-4c6d-8e7f-0a1b2c3d4e5f';
const OPEN: OpenMsg = {
  bridge: 1, type: 'open', project: { id: PID, name: 'Wohnanlage' }, brief: null, brief_version: null,
  revision: { revision_id: RID, number: 2, status: 'published', files: [
    { path: 'model.ddc', role: 'source', url: `/api/v1/design/revisions/${RID}/files/model.ddc`, bytes: 3 }] },
  draft: null, mode: 'edit',
  locale: 'de', theme: 'light', permissions: { can_edit: true, can_accept: false }, ai: { available: false },
};
const DRAFT = { revision_id: '5b0c7e21-9d3f-4a8e-b6c1-2f4d8a9e0c13', updated_at: '2026-11-15T10:42:00Z', element_count: 214 };
const READY = { bridge: 1, type: 'ready', versions: [1], editor: { name: 'editor', version: '0.4.0' } };
const PKG = new Uint8Array([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
const SHA = createHash('sha256').update(PKG).digest('hex');

function memoryPort() {
  const sent: HostMsg[] = [];
  let cb: ((m: unknown) => void) | null = null;
  const port: Port = { send: (m) => sent.push(m), listen: (f) => { cb = f; return () => { cb = null; }; }, close: vi.fn() };
  return { port, sent, emit: (m: unknown) => cb?.(m) };
}

function handlers(over: Partial<HostHandlers> = {}): HostHandlers {
  return {
    open: vi.fn(async () => OPEN),
    save: vi.fn(async () => DRAFT),
    ai: vi.fn(async () => ({ status: 'declined' as const })),
    readFile: vi.fn(async () => new Uint8Array([1, 2, 3])),
    select: vi.fn(), dirty: vi.fn(), state: vi.fn(),
    ...over,
  };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => vi.useRealTimers());

describe('protocol', () => {
  it('accepts each editor message and refuses wrong direction, bad ids and non-binary packages', () => {
    expect(checkMessage(READY, 'editor')).toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'save', request_id: 's1', package: PKG, package_bytes: 22, package_sha256: SHA }, 'editor')).toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'select', elements: [{ element_key: 'L01/wall/1', ifc_class: 'IfcWall' }] }, 'editor')).toEqual([]);
    expect(checkMessage(OPEN, 'host')).toEqual([]);
    expect(checkMessage(OPEN, 'editor')).not.toEqual([]);
    expect(checkMessage({ ...READY, bridge: 2 }, 'editor')).not.toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'save', request_id: 'a b', package: PKG, package_bytes: 22, package_sha256: SHA }, 'editor')).not.toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'save', request_id: 's1', package: 42, package_bytes: 22, package_sha256: SHA }, 'editor')).not.toEqual([]);
    expect(checkMessage({ ...OPEN, token: 'ddcl_x' }, 'host')).not.toEqual([]);
    expect(checkMessage('hello', 'editor')).not.toEqual([]);
  });
});

describe('connectBridge', () => {
  it('opens the project after ready, and ignores everything before it', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers();
    connectBridge(port, h);
    emit({ bridge: 1, type: 'select', elements: [] });
    emit(READY);
    await flush();
    expect(sent).toEqual([OPEN]);
    expect(h.select).not.toHaveBeenCalled();
    expect(h.state).toHaveBeenLastCalledWith({ status: 'open', editor: { name: 'editor', version: '0.4.0' } });
    emit({ bridge: 1, type: 'select', elements: [{ element_key: 'k1', ifc_class: 'IfcWall' }] });
    emit({ bridge: 1, type: 'dirty', dirty: true });
    expect(h.select).toHaveBeenCalledWith([{ element_key: 'k1', ifc_class: 'IfcWall' }]);
    expect(h.dirty).toHaveBeenCalledWith(true);
  });

  it('answers a read_file the editor posts while it handles open (the real bundle asks for the model at once)', async () => {
    const sent: HostMsg[] = [];
    let cb: ((m: unknown) => void) | null = null;
    const port: Port = {
      send: (m) => {
        sent.push(m);
        if (m.type === 'open') cb?.({ bridge: 1, type: 'read_file', request_id: 'r1', path: 'model.ddc' });
      },
      listen: (f) => { cb = f; return () => { cb = null; }; },
      close: vi.fn(),
    };
    const h = handlers();
    connectBridge(port, h);
    cb!(READY);
    await flush();
    await flush();
    expect(h.readFile).toHaveBeenCalledWith('model.ddc');
    expect(sent[1]).toMatchObject({ type: 'file', request_id: 'r1', ok: true });
  });

  it('refuses an editor without a common major and opens nothing', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers();
    connectBridge(port, h);
    emit({ ...READY, versions: [2] });
    await flush();
    expect(sent).toEqual([{ bridge: 1, type: 'refused', supported: [1] }]);
    expect(h.open).not.toHaveBeenCalled();
    expect(h.state).toHaveBeenLastCalledWith({ status: 'refused', versions: [2] });
  });

  it('fails when the editor never says ready', () => {
    vi.useFakeTimers();
    const h = handlers();
    connectBridge(memoryPort().port, h, { readyTimeoutMs: 1000 });
    vi.advanceTimersByTime(1001);
    expect(h.state).toHaveBeenLastCalledWith({ status: 'failed', reason: 'no ready message from the editor' });
  });

  it('autosaves a package whose size and hash agree as the draft', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers();
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'save', request_id: 's1', package: PKG.buffer.slice(0), package_bytes: 22, package_sha256: SHA });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect((h.save as ReturnType<typeof vi.fn>).mock.calls[0]![0]).toEqual(PKG);
    expect(sent[1]).toEqual({ bridge: 1, type: 'save_result', request_id: 's1', ok: true, draft: DRAFT });
    expect(checkMessage(sent[1], 'host')).toEqual([]);
  });

  it('view mode (tablet, phone, no edit right) never stores anything', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers({ open: vi.fn(async () => ({ ...OPEN, mode: 'view' as const })) });
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'save', request_id: 's1', package: PKG, package_bytes: 22, package_sha256: SHA });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ ok: false, error: { code: 'no_permission' } });
    expect(h.save).not.toHaveBeenCalled();
  });

  it('reopen sends the new state after a revision was made from the draft', async () => {
    const { port, sent, emit } = memoryPort();
    let tip = OPEN;
    const h = handlers({ open: vi.fn(async () => tip) });
    const b = connectBridge(port, h);
    emit(READY);
    await flush();
    tip = { ...OPEN, revision: { ...OPEN.revision!, number: 3, status: 'shared' }, draft: null };
    await b.reopen();
    expect(sent.map((m) => m.type)).toEqual(['open', 'open']);
    expect((sent[1] as OpenMsg).revision?.number).toBe(3);
  });

  it('never uploads a package that does not match its hash; ERP refusals come back named', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers({ save: vi.fn(async () => { throw Object.assign(new Error('Take the project lock'), { status: 409 }); }) });
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'save', request_id: 's1', package: PKG, package_bytes: 22, package_sha256: 'f'.repeat(64) });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(h.save).not.toHaveBeenCalled();
    expect(sent[1]).toMatchObject({ ok: false, error: { code: 'integrity' } });
    emit({ bridge: 1, type: 'save', request_id: 's2', package: PKG, package_bytes: 22, package_sha256: SHA });
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    expect(sent[2]).toMatchObject({ request_id: 's2', ok: false, error: { code: 'locked', status: 409 } });
    expect(checkMessage(sent[2], 'host')).toEqual([]);
  });

  it('reads only files of the open revision and the draft when there is one', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers({ open: vi.fn(async () => ({ ...OPEN, draft: { ...DRAFT, parent_revision_id: RID } })) });
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'read_file', request_id: 'f1', path: 'model.ddc' });
    emit({ bridge: 1, type: 'read_file', request_id: 'f2', path: '../../etc/passwd' });
    emit({ bridge: 1, type: 'read_file', request_id: 'f3', path: 'draft.ddcrev' });
    await vi.waitFor(() => expect(sent).toHaveLength(4));
    const byId = Object.fromEntries(sent.slice(1).map((m) => [(m as { request_id: string }).request_id, m]));
    expect(byId.f1).toMatchObject({ ok: true, bytes: new Uint8Array([1, 2, 3]) });
    expect(byId.f2).toMatchObject({ ok: false, error: { code: 'not_found' } });
    expect(byId.f3).toMatchObject({ ok: true });
    expect(h.readFile).toHaveBeenCalledTimes(2);
  });

  it('passes AI requests to the ERP and answers with what the person confirmed', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers({ ai: vi.fn(async () => ({ status: 'confirmed' as const, brief_version: 5, confirmed: ['/massing/floors_above'] })) });
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'ai_request', request_id: 'a1', action: 'brief_from_text', text: '4 Geschosse' });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(h.ai).toHaveBeenCalledWith('4 Geschosse');
    expect(sent[1]).toEqual({ bridge: 1, type: 'ai_result', request_id: 'a1', status: 'confirmed', brief_version: 5,
      confirmed: ['/massing/floors_above'] });
  });

  it('maps a BridgeFailure as given and drops malformed messages', async () => {
    const { port, sent, emit } = memoryPort();
    const h = handlers({ ai: vi.fn(async () => { throw new BridgeFailure({ code: 'unavailable', message: 'no AI' }); }) });
    connectBridge(port, h);
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'ai_request', request_id: 'a1', action: 'write_prices', text: 'x' });
    emit({ bridge: 1, type: 'ai_request', request_id: 'a2', action: 'brief_from_text', text: 'x' });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ request_id: 'a2', status: 'failed', error: { code: 'unavailable' } });
  });
});

describe('the ERP bar carries the editor title row', () => {
  it('open asks for it, state reaches the bar, and a bar button becomes a command', async () => {
    const { port, sent, emit } = memoryPort();
    const undo = vi.fn();
    const link = connectBridge(port, handlers({ open: vi.fn(async () => ({ ...OPEN, ui: { title_bar: false } })), undo }));
    link.command('edit.undo');
    expect(sent).toEqual([]);
    emit(READY);
    await flush();
    expect(checkMessage(sent[0], 'host')).toEqual([]);
    emit({ bridge: 1, type: 'state', undo: true, redo: false });
    expect(undo).toHaveBeenCalledWith({ undo: true, redo: false });
    link.command('edit.redo');
    expect(sent.at(-1)).toEqual({ bridge: 1, type: 'command', id: 'edit.redo' });
    expect(checkMessage(sent.at(-1), 'host')).toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'command', id: 'file.save_as' }, 'host')).not.toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'state', undo: 'yes', redo: false }, 'editor')).not.toEqual([]);
  });
});

describe('editor AI chat through the ERP', () => {
  const AI_OPEN: OpenMsg = { ...OPEN, ai: { available: true, chat: true, model: 'anthropic/claude-sonnet-5.5' } };
  const CHAT = {
    bridge: 'ddc-web-bridge/1', op: 'chat', model: 'm', max_output_tokens: 4096, temperature: null,
    messages: [{ role: 'user', parts: [{ type: 'text', text: 'build a 6x6 m carport' }] }],
    tools: [{ name: 'add_wall', description: 'd', input_schema: { type: 'object' } }],
  };

  async function asked(over: Partial<HostHandlers>, msg: Record<string, unknown>) {
    const { port, sent, emit } = memoryPort();
    connectBridge(port, handlers(over));
    emit(READY);
    await flush();
    emit({ bridge: 1, type: 'ai_request', request_id: 'c1', ...msg });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    return sent[1] as Extract<HostMsg, { type: 'ai_result' }>;
  }

  it('open carries the model name and the chat flag, never a key', () => {
    expect(checkMessage(AI_OPEN, 'host')).toEqual([]);
    expect(checkMessage({ ...AI_OPEN, ai: { ...AI_OPEN.ai, key: 'sk-x' } }, 'host')).not.toEqual([]);
    expect(checkMessage({ bridge: 1, type: 'ai_request', request_id: 'c1', action: 'chat', request: CHAT }, 'editor')).toEqual([]);
  });

  it('hands the envelope to the ERP and returns the reply with tool calls as is', async () => {
    const reply = {
      bridge: 'ddc-web-bridge/1', text: '', finish: 'tool_calls', usage: { input_tokens: 10, output_tokens: 5 },
      tool_calls: [{ id: 't1', name: 'add_wall', args: { length_m: 6 } }],
    } as const;
    const aiChat = vi.fn(async () => ({ ...reply }));
    const r = await asked({ open: vi.fn(async () => AI_OPEN), aiChat }, { action: 'chat', request: CHAT });
    expect(aiChat).toHaveBeenCalledWith(CHAT);
    expect(r).toEqual({ bridge: 1, type: 'ai_result', request_id: 'c1', status: 'confirmed', reply });
    expect(checkMessage(r, 'host')).toEqual([]);
  });

  it('passes a provider auth error through, and maps an ERP refusal to an editor error kind', async () => {
    const authReply = { bridge: 'ddc-web-bridge/1', error: { kind: 'auth', message: 'key refused' } } as const;
    const r1 = await asked({ open: vi.fn(async () => AI_OPEN), aiChat: vi.fn(async () => ({ ...authReply })) },
      { action: 'chat', request: CHAT });
    expect(r1).toMatchObject({ status: 'failed', reply: authReply });
    const limited = Object.assign(new Error('slow down'), { status: 429 });
    const r2 = await asked({ open: vi.fn(async () => AI_OPEN), aiChat: vi.fn(async () => { throw limited; }) },
      { action: 'models' });
    expect(r2).toMatchObject({ status: 'failed', reply: { error: { kind: 'rate_limited', retry_after_s: 60 } } });
  });

  it('answers unavailable without calling the ERP when no AI is set up', async () => {
    const aiChat = vi.fn();
    const r = await asked({ aiChat }, { action: 'chat', request: CHAT });
    expect(aiChat).not.toHaveBeenCalled();
    expect(r).toMatchObject({ status: 'unavailable', reply: { bridge: 'ddc-web-bridge/1', error: { kind: 'blocked' } } });
  });

  it('models goes to the ERP as an op models envelope and returns the list', async () => {
    const aiChat = vi.fn(async () => ({ bridge: 'ddc-web-bridge/1' as const, models: ['a/b', 'c/d'] }));
    const r = await asked({ open: vi.fn(async () => AI_OPEN), aiChat }, { action: 'models' });
    expect(aiChat).toHaveBeenCalledWith({ bridge: 'ddc-web-bridge/1', op: 'models' });
    expect(r).toMatchObject({ status: 'confirmed', reply: { models: ['a/b', 'c/d'] } });
  });

  it('a request over 2 MB never leaves the page', async () => {
    const aiChat = vi.fn();
    const big = { ...CHAT, messages: [{ role: 'user', parts: [{ type: 'text', text: 'x'.repeat(2 * 1024 * 1024) }] }] };
    const r = await asked({ open: vi.fn(async () => AI_OPEN), aiChat }, { action: 'chat', request: big });
    expect(aiChat).not.toHaveBeenCalled();
    expect(r).toMatchObject({ status: 'failed', reply: { error: { kind: 'http', status: 413 } } });
  });

  it('the old brief_from_text path still goes to the brief handler', async () => {
    const ai = vi.fn(async () => ({ status: 'declined' as const }));
    const aiChat = vi.fn();
    const r = await asked({ open: vi.fn(async () => AI_OPEN), ai, aiChat }, { action: 'brief_from_text', text: 'hotel' });
    expect(ai).toHaveBeenCalledWith('hotel');
    expect(aiChat).not.toHaveBeenCalled();
    expect(r).toMatchObject({ status: 'declined' });
  });
});

describe('aiErrorReply', () => {
  it('maps ERP refusals to the kinds the editor knows', () => {
    const err = (status?: number) => Object.assign(new Error('m'), status ? { status } : {});
    expect(aiErrorReply(err()).error).toMatchObject({ kind: 'network' });
    expect(aiErrorReply(err(401)).error).toMatchObject({ kind: 'auth' });
    expect(aiErrorReply(err(403)).error).toMatchObject({ kind: 'blocked' });
    expect(aiErrorReply(err(429)).error).toEqual({ kind: 'rate_limited', message: 'm', retry_after_s: 60 });
    expect(aiErrorReply(err(502)).error).toEqual({ kind: 'http', message: 'm', status: 502 });
    expect(aiErrorReply(err(502)).bridge).toBe('ddc-web-bridge/1');
  });
});

describe('carriers', () => {
  it('module: keeps the ready posted during mount', async () => {
    const posted: unknown[] = [];
    const mod = {
      mount: vi.fn(async (_el: HTMLElement, host: { post(m: unknown): void }) => {
        host.post(READY);
        return { post: (m: unknown) => posted.push(m), unmount: vi.fn() };
      }),
    };
    const port = await modulePort(mod, document.createElement('div'));
    const h = handlers();
    connectBridge(port, h);
    await flush();
    expect(posted).toEqual([OPEN]);
  });

  it('iframe: listens only to its own frame', () => {
    const frame = document.createElement('iframe');
    document.body.appendChild(frame);
    const port = framePort(frame);
    const got: unknown[] = [];
    port.listen((m) => got.push(m));
    window.dispatchEvent(new MessageEvent('message', { data: READY, source: window }));
    window.dispatchEvent(new MessageEvent('message', { data: READY, source: frame.contentWindow }));
    expect(got).toEqual([READY]);
    port.close();
    window.dispatchEvent(new MessageEvent('message', { data: READY, source: frame.contentWindow }));
    expect(got).toHaveLength(1);
    frame.remove();
  });
});

describe('the chat reads the ERP and opens its revision step', () => {
  const ERP_OPEN: OpenMsg = { ...OPEN, erp: { read: ['estimate', 'revision'], create_revision: true } };
  const ANSWER = {
    estimate: { currency: 'EUR', total: 2040, draft_revision_id: DRAFT.revision_id, positions: [
      { code: '01.001', name: 'Wall', unit: 'm2', qty: 25.5, rate: 80, amount: 2040, elements: ['L01/wall/1'] },
      { code: '01.002', name: 'Slab', unit: 'm3', qty: 12.5, rate: null, amount: 0, elements: [] }] },
    rules: [{ id: 'x', title: 'not offered', elements: [] }],
    revision: { number: 2, status: 'published', approval: 'accepted' },
  };

  async function opened(over: Partial<HostHandlers>) {
    const { port, sent, emit } = memoryPort();
    connectBridge(port, handlers({ open: vi.fn(async () => ERP_OPEN), ...over }));
    emit(READY);
    await flush();
    return { sent, emit };
  }

  it('open carries the offer, and a query is answered with only the topics offered and asked', async () => {
    expect(checkMessage(ERP_OPEN, 'host')).toEqual([]);
    const erp = vi.fn(async () => ANSWER);
    const { sent, emit } = await opened({ erp });
    const q = { bridge: 1, type: 'erp_query', request_id: 'q1', topics: ['estimate', 'rules'], draft_revision_id: DRAFT.revision_id };
    expect(checkMessage(q, 'editor')).toEqual([]);
    emit(q);
    await flush();
    expect(erp).toHaveBeenCalledWith({ topics: ['estimate'], draft_revision_id: DRAFT.revision_id });
    const r = sent.at(-1)!;
    expect(r).toEqual({ bridge: 1, type: 'erp_result', request_id: 'q1', ok: true, estimate: ANSWER.estimate });
    expect(checkMessage(r, 'host')).toEqual([]);
  });

  it('a failing ERP or a topic not offered answers ok false', async () => {
    const down = Object.assign(new Error('gone'), { status: 503 });
    const { sent, emit } = await opened({ erp: vi.fn(async () => { throw down; }) });
    emit({ bridge: 1, type: 'erp_query', request_id: 'q1', topics: ['revision'] });
    emit({ bridge: 1, type: 'erp_query', request_id: 'q2', topics: ['rules'] });
    await flush();
    const byId = Object.fromEntries(sent.filter((m) => m.type === 'erp_result').map((m) => [(m as { request_id: string }).request_id, m]));
    expect(byId.q1).toMatchObject({ ok: false, error: { code: 'unavailable', status: 503 } });
    expect(byId.q2).toMatchObject({ ok: false, error: { code: 'unavailable' } });
    for (const m of Object.values(byId)) expect(checkMessage(m, 'host')).toEqual([]);
  });

  it('create_revision runs the page step only when offered and editable', async () => {
    const createRevision = vi.fn();
    const { emit } = await opened({ createRevision });
    emit({ bridge: 1, type: 'create_revision', draft_revision_id: DRAFT.revision_id });
    expect(createRevision).toHaveBeenCalledWith(DRAFT.revision_id);

    const view = vi.fn();
    const v = memoryPort();
    connectBridge(v.port, handlers({ open: vi.fn(async () => ({ ...ERP_OPEN, mode: 'view' as const })), createRevision: view }));
    v.emit(READY);
    await flush();
    v.emit({ bridge: 1, type: 'create_revision' });
    const plain = vi.fn();
    const p = memoryPort();
    connectBridge(p.port, handlers({ createRevision: plain }));
    p.emit(READY);
    await flush();
    p.emit({ bridge: 1, type: 'create_revision' });
    expect(view).not.toHaveBeenCalled();
    expect(plain).not.toHaveBeenCalled();
  });

  it('ai_setup opens the ERP AI settings only while no AI is set up', async () => {
    const aiSetup = vi.fn();
    const { emit } = await opened({ aiSetup });
    emit({ bridge: 1, type: 'ai_setup' });
    expect(aiSetup).toHaveBeenCalledTimes(1);
    const on = vi.fn();
    const p = memoryPort();
    connectBridge(p.port, handlers({ open: vi.fn(async () => ({ ...ERP_OPEN, ai: { available: true } })), aiSetup: on }));
    p.emit(READY);
    await flush();
    p.emit({ bridge: 1, type: 'ai_setup' });
    expect(on).not.toHaveBeenCalled();
  });
});
