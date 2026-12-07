import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { collectDeps, depsHash } from '../lib/deps.mjs';

let root;
const fence = (info, body) => '```' + info + '\n' + body + '\n```\n';

before(async () => {
  root = await fsp.mkdtemp(path.join(os.tmpdir(), 'html-docs-deps-'));
  await fsp.writeFile(path.join(root, 'a.cs'), 'x');
  await fsp.writeFile(path.join(root, 't.csv'), 'a\n1\n');
});

after(async () => {
  await fsp.rm(root, { recursive: true, force: true });
});

const body = () =>
  fence('drill', 'for: a\nnodes:\n  X:\n    tabs:\n      - { title: C, code: "a.cs#L1-L1" }\n      - { title: T, table: t.csv }\n      - { title: M, markdown: x }\n      - { title: R, rows: [{a: 1}] }\n  Y:\n    tabs:\n      - { title: C2, code: a.cs }');

test('collects the files of code, json and table tabs once each', () => {
  assert.deepEqual(collectDeps(body(), root), [path.join(root, 'a.cs'), path.join(root, 't.csv')]);
});

test('a broken drill block contributes nothing', () => {
  assert.deepEqual(collectDeps(fence('drill', 'for: [a'), root), []);
});

test('the hash follows the mtime of every file and marks missing ones', () => {
  const files = collectDeps(body(), root);
  const first = depsHash(files);
  assert.match(first, /^[0-9a-f]{12}$/);
  assert.equal(depsHash(files), first);
  const later = new Date(Date.now() + 60000);
  fs.utimesSync(files[0], later, later);
  assert.notEqual(depsHash(files), first);
  assert.notEqual(depsHash([path.join(root, 'gone.cs')]), depsHash([]));
});

test('files of chart drill tabs are dependencies too', () => {
  const chart = fence('chart', JSON.stringify({ type: 'bar', data: { labels: ['a'], datasets: [{ data: [1] }] }, drill: { points: { a: { tabs: [{ title: 'C', code: 'a.cs#L1-L1' }] } } } }));
  assert.deepEqual(collectDeps(chart, root), [path.join(root, 'a.cs')]);
});
