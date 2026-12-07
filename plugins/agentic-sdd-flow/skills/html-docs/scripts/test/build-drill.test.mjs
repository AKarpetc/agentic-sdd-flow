import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const fixture = path.join(scriptsDir, 'test', 'fixtures', 'drill');
let tmp, docs;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-drill-build-'));
  await fs.cp(fixture, tmp, { recursive: true });
  docs = path.join(tmp, 'docs');
});
after(() => fs.rm(tmp, { recursive: true, force: true }));

// The workspace root is the parent of HTML_DOCS_ROOT, so tab paths resolve inside the temp copy.
const build = (...args) =>
  new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(scriptsDir, 'build.mjs'), ...args], { cwd: tmp, env: { ...process.env, HTML_DOCS_ROOT: docs } });
    let stdout = '';
    child.stdout.on('data', (c) => (stdout += c));
    child.stderr.on('data', (c) => (stdout += c));
    child.on('error', reject);
    child.on('close', (code) => resolve({ code, stdout }));
  });

test('builds drill pages, reports drill errors and tracks tab files', { timeout: 120000 }, async (t) => {
  const page = path.join(docs, 'drill.md');

  await t.test('a valid drill page builds clean with its tab and legend', async () => {
    const r = await build(page);
    assert.equal(r.code, 0, r.stdout);
    assert.match(r.stdout, /^built 1, skipped 0/m);
    assert.doesNotMatch(r.stdout, /ERROR/);
    const html = await fs.readFile(path.join(docs, 'drill.html'), 'utf8');
    assert.match(html, /data-diagram-id="arch"/);
    assert.match(html, /class="diagram-legend"/);
    assert.match(html, /data-node="HW"/);
    assert.match(html, /Worker/);
    assert.match(html, /src\/worker\.cs:1/);
    assert.match(html.split('\n')[1], /; deps [0-9a-f]{12} -->/);
  });

  await t.test('a second run without changes is fresh', async () => {
    assert.match((await build(page)).stdout, /^built 0, skipped 1 \(fresh\)/m);
  });

  await t.test('touching a tab file rebuilds the page', async () => {
    const later = new Date(Date.now() + 60000);
    await fs.utimes(path.join(tmp, 'src', 'worker.cs'), later, later);
    assert.match((await build(page)).stdout, /^built 1, skipped 0/m);
  });

  await t.test('an unknown node key fails the page at the drill block line', async () => {
    const source = await fs.readFile(page, 'utf8');
    await fs.writeFile(page, source.replace('  HW:\n    hint', '  NOPE:\n    hint'));
    const r = await build(page);
    assert.equal(r.code, 1, r.stdout);
    assert.match(r.stdout, /^ERROR \S*drill\.md:8 .*NOPE/m);
    assert.match((await build(page)).stdout, /^built 1/m, 'a page with drill errors is rebuilt until fixed');
  });

  await t.test('a call arrow without tabs is warned about, one with tabs is not', async () => {
    await fs.writeFile(page, '# C\n\n```mermaid id=c\nflowchart LR\n  A -- gRPC GetPage --> B\n  A -- REST GET items --> C\n  B --> C\n```\n\n```drill\nfor: c\nedges:\n  "A->C":\n    tabs:\n      - { title: Ответ, rows: [{ id: 1 }] }\n```\n');
    const r = await build(page);
    assert.equal(r.code, 0, r.stdout);
    assert.match(r.stdout, /^WARN \S*drill\.md:3 edge A->B "gRPC GetPage" has no request, response or contract tab$/m);
    assert.doesNotMatch(r.stdout, /edge A->C/);
    assert.doesNotMatch(r.stdout, /edge B->C "/, 'an unlabelled arrow is not a call');
  });

  await t.test('in a diagram with an id every node and arrow without an entry is warned about', async () => {
    await fs.writeFile(page, '# N\n\n```mermaid id=n\nflowchart LR\n  A --> B\n  B --> C\n```\n\n```drill\nfor: n\nnodes:\n  A: { hint: a }\n  B:\n    tabs:\n      - { title: T, markdown: план }\nedges:\n  "A->B": { hint: ab }\n```\n\n```mermaid\nflowchart LR\n  X --> Y\n```\n');
    const r = await build(page);
    assert.equal(r.code, 0, r.stdout);
    assert.match(r.stdout, /^WARN \S*drill\.md:3 node C is not clickable: add a drill entry$/m);
    assert.match(r.stdout, /^WARN \S*drill\.md:3 edge B->C is not clickable: add a drill entry$/m);
    assert.doesNotMatch(r.stdout, /node A |node B |edge A->B /);
    assert.doesNotMatch(r.stdout, /node X|node Y|edge X->Y/, 'a diagram without an id is not checked');
  });

  await t.test('an unknown element kind fails the page at the diagram line', async () => {
    await fs.writeFile(page, '# K\n\n```mermaid id=k\nflowchart LR\n  A:::servise --> B\n```\n');
    const r = await build(page);
    assert.match(r.stdout, /^ERROR \S*drill\.md:3 unknown element kind "servise" on node A/m);
  });
});
