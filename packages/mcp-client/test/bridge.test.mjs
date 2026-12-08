// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

process.env.OCERP_MCP_NO_MAIN = '1';
const { parseArgs, endpointFor, forward } = await import('../bin/openconstructionerp-mcp.js');
const BIN = fileURLToPath(new URL('../bin/openconstructionerp-mcp.js', import.meta.url));

function fakeServer() {
  const seen = [];
  const server = createServer((req, res) => {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const msg = JSON.parse(body);
      seen.push({ url: req.url, auth: req.headers.authorization, msg });
      if (req.headers.authorization !== 'Bearer good') {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: -32002, message: 'Invalid token.' } }));
        return;
      }
      if (msg.id === undefined) { res.writeHead(202); res.end(); return; }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      const result = msg.method === 'tools/list' ? { tools: [{ name: 'list_projects' }] } : { serverInfo: { name: 'openconstructionerp' } };
      res.end(JSON.stringify({ jsonrpc: '2.0', id: msg.id, result }));
    });
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve({ server, seen, url: `http://127.0.0.1:${server.address().port}` })));
}

test('token is refused on the command line and read from the environment', () => {
  assert.throws(() => parseArgs(['--token', 'x'], {}), /environment variable/);
  assert.equal(parseArgs([], { OCERP_MCP_TOKEN: ' t ' }).token, 't');
  assert.equal(parseArgs(['--token-env', 'MY'], { MY: 'k' }).token, 'k');
});

test('endpoint is normalised', () => {
  assert.equal(endpointFor('https://erp.example.com/', ''), 'https://erp.example.com/api/v1/mcp/');
  assert.equal(endpointFor('https://erp.example.com/api/v1/mcp', 'setup,estimate'), 'https://erp.example.com/api/v1/mcp/?stages=setup%2Cestimate');
  assert.equal(endpointFor('erp.example.com/sub', ''), 'https://erp.example.com/sub/api/v1/mcp/');
});

test('forward relays answers, drops notifications and maps auth errors to the request id', async () => {
  const { server, seen, url } = await fakeServer();
  try {
    const ep = endpointFor(url, '');
    const ok = await forward(ep, 'good', { jsonrpc: '2.0', id: 7, method: 'tools/list' });
    assert.deepEqual(ok.result.tools, [{ name: 'list_projects' }]);
    assert.equal(await forward(ep, 'good', { jsonrpc: '2.0', method: 'notifications/initialized' }), null);
    const bad = await forward(ep, 'bad', { jsonrpc: '2.0', id: 8, method: 'tools/list' });
    assert.equal(bad.id, 8);
    assert.equal(bad.error.code, -32002);
    assert.equal(seen[0].url, '/api/v1/mcp/');
    const down = await forward('http://127.0.0.1:1/api/v1/mcp/', 'good', { jsonrpc: '2.0', id: 9, method: 'ping' });
    assert.equal(down.id, 9);
    assert.match(down.error.message, /Cannot reach/);
  } finally {
    server.close();
  }
});

test('stdio round trip keeps stdout protocol-only and in request order', async () => {
  const { server, url } = await fakeServer();
  try {
    const child = spawn(process.execPath, [BIN], { env: { ...process.env, OCERP_MCP_NO_MAIN: '', OCERP_URL: url, OCERP_MCP_TOKEN: 'good' } });
    let out = '';
    child.stdout.on('data', (d) => (out += d));
    child.stdin.write('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n');
    child.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n');
    child.stdin.write('not json\n');
    child.stdin.end('{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n');
    const code = await new Promise((r) => child.on('close', r));
    assert.equal(code, 0);
    const lines = out.trim().split('\n').map((l) => JSON.parse(l));
    assert.deepEqual(lines.map((l) => l.id), [null, 1, 2]);
    assert.equal(lines[0].error.code, -32700);
  } finally {
    server.close();
  }
});
