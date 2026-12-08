#!/usr/bin/env node
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// stdio <-> streamable HTTP bridge for the OpenConstructionERP MCP endpoint.
// Reads newline-delimited JSON-RPC from stdin, POSTs each message to
// <OCERP_URL>/api/v1/mcp/ with the token, writes the JSON answer to stdout.
// The token is taken from the environment only, so it never shows in a process list.
// Diagnostics go to stderr; stdout carries protocol messages and nothing else.
import { createInterface } from 'node:readline';

const VERSION = '0.1.0';
const TIMEOUT_MS = Number(process.env.OCERP_MCP_TIMEOUT_MS || 60000);

function log(...args) {
  process.stderr.write(`[openconstructionerp-mcp] ${args.join(' ')}\n`);
}

export function parseArgs(argv, env) {
  const opts = { url: env.OCERP_URL || '', stages: env.OCERP_MCP_STAGES || '', check: false, tokenEnv: 'OCERP_MCP_TOKEN' };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--url') opts.url = argv[++i] || '';
    else if (a === '--stages') opts.stages = argv[++i] || '';
    else if (a === '--token-env') opts.tokenEnv = argv[++i] || opts.tokenEnv;
    else if (a === '--check') opts.check = true;
    else if (a === '--version') opts.version = true;
    else if (a === '--help' || a === '-h') opts.help = true;
    else if (a === '--token' || a.startsWith('--token=')) {
      throw new Error('Pass the token in the OCERP_MCP_TOKEN environment variable, not on the command line.');
    } else throw new Error(`Unknown argument: ${a}`);
  }
  opts.token = (env[opts.tokenEnv] || '').trim();
  return opts;
}

export function endpointFor(base, stages) {
  const u = new URL(base.includes('://') ? base : `https://${base}`);
  u.pathname = u.pathname.replace(/\/+$/, '').replace(/\/api\/v1\/mcp$/, '') + '/api/v1/mcp/';
  if (stages) u.searchParams.set('stages', stages);
  return u.toString();
}

function rpcError(id, code, message, data) {
  return { jsonrpc: '2.0', id: id ?? null, error: { code, message, ...(data !== undefined ? { data } : {}) } };
}

function idsOf(msg) {
  const list = Array.isArray(msg) ? msg : [msg];
  return list.filter((m) => m && m.id !== undefined && m.id !== null).map((m) => m.id);
}

export async function forward(endpoint, token, msg, fetchImpl = fetch) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  const ids = idsOf(msg);
  const fail = (code, message, data) => {
    const errs = ids.map((id) => rpcError(id, code, message, data));
    return Array.isArray(msg) ? (errs.length ? errs : null) : errs[0] || null;
  };
  try {
    const res = await fetchImpl(endpoint, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        Accept: 'application/json, text/event-stream',
        'User-Agent': `openconstructionerp-mcp/${VERSION}`,
      },
      body: JSON.stringify(msg),
      signal: ctrl.signal,
    });
    if (res.status === 202) return null;
    const text = await res.text();
    let body;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      return fail(-32603, `Server answered HTTP ${res.status} with a non-JSON body.`);
    }
    if (body && (body.result !== undefined || body.error !== undefined || Array.isArray(body))) {
      // The server's own JSON-RPC errors (401 bad token, 429 rate limit) carry id null; give them the caller's id.
      if (!Array.isArray(body) && body.id == null && ids.length === 1 && !Array.isArray(msg)) body.id = ids[0];
      return body;
    }
    return fail(-32603, `Server answered HTTP ${res.status}.`);
  } catch (err) {
    const message = err.name === 'AbortError' ? `No answer within ${TIMEOUT_MS} ms.` : `Cannot reach the server: ${err.message}`;
    return fail(-32603, message);
  } finally {
    clearTimeout(timer);
  }
}

async function check(endpoint, token) {
  const init = await forward(endpoint, token, {
    jsonrpc: '2.0', id: 1, method: 'initialize',
    params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'openconstructionerp-mcp-check', version: VERSION } },
  });
  if (!init || init.error) {
    log('initialize failed:', JSON.stringify(init && init.error));
    return 1;
  }
  const tools = await forward(endpoint, token, { jsonrpc: '2.0', id: 2, method: 'tools/list' });
  if (!tools || tools.error) {
    log('tools/list failed:', JSON.stringify(tools && tools.error));
    return 1;
  }
  log(`ok: ${init.result.serverInfo?.name} ${init.result.serverInfo?.version || ''}, ${tools.result.tools.length} tools`);
  return 0;
}

const HELP = `openconstructionerp-mcp ${VERSION}
Bridge a stdio MCP client to an OpenConstructionERP server.

Environment:
  OCERP_URL          Server address, e.g. https://erp.example.com
  OCERP_MCP_TOKEN    MCP token from Settings > Integrations > AI clients (MCP)
  OCERP_MCP_STAGES   Optional tool stages, e.g. setup,estimate
Options:
  --url <url>        Overrides OCERP_URL
  --stages <list>    Overrides OCERP_MCP_STAGES
  --token-env <NAME> Read the token from another variable
  --check            Connect, list tools, print the result to stderr and exit
`;

export async function main(argv = process.argv.slice(2), env = process.env) {
  let opts;
  try {
    opts = parseArgs(argv, env);
  } catch (err) {
    log(err.message);
    return 2;
  }
  if (opts.help) { process.stderr.write(HELP); return 0; }
  if (opts.version) { process.stderr.write(`${VERSION}\n`); return 0; }
  if (!opts.url) { log('Set OCERP_URL (or --url) to your server address.'); return 2; }
  if (!opts.token) { log(`Set ${opts.tokenEnv} to an MCP token.`); return 2; }
  const endpoint = endpointFor(opts.url, opts.stages);
  if (opts.check) return check(endpoint, opts.token);

  const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
  let pending = Promise.resolve();
  rl.on('line', (line) => {
    if (!line.trim()) return;
    let msg;
    try {
      msg = JSON.parse(line);
    } catch {
      process.stdout.write(JSON.stringify(rpcError(null, -32700, 'Parse error.')) + '\n');
      return;
    }
    // Answers keep the order of requests, which some clients rely on.
    pending = pending.then(async () => {
      const answer = await forward(endpoint, opts.token, msg);
      if (answer !== null && answer !== undefined) process.stdout.write(JSON.stringify(answer) + '\n');
    });
  });
  await new Promise((resolve) => rl.on('close', resolve));
  await pending;
  return 0;
}

// Tests import the module with OCERP_MCP_NO_MAIN=1; npx runs it through a bin link whose name varies.
if (!process.env.OCERP_MCP_NO_MAIN) main().then((code) => {
    process.exitCode = code;
  });
