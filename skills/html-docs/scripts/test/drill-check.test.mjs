import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { checkDrill, diagramIdsOf } from '../lib/drill-check.mjs';
import { parseDrill } from '../lib/drill.mjs';

const flow = {
  type: 'flowchart',
  nodes: [{ key: 'HW', kinds: [], classes: [] }, { key: 'SA', kinds: [], classes: [] }],
  edges: [{ key: 'HW->SA', from: 'HW', to: 'SA', style: 'solid' }],
  messages: [],
  definedClasses: [],
};
const seq = {
  type: 'sequence',
  nodes: [{ key: 'A', kinds: [], classes: [] }, { key: 'B', kinds: [], classes: [] }],
  edges: [],
  messages: [{ n: 1, from: 'A', to: 'B' }, { n: 2, from: 'B', to: 'A' }],
  definedClasses: [],
};
const ids = new Set(['arch', 'hw-components', 'hw-algo', 'seq']);
const pages = { 'other.md': new Set(['far']) };
const opts = (model) => ({ model, diagramIds: ids, idsOfPage: (rel) => pages[rel] ?? null });
const check = (yaml, model = flow) => checkDrill(parseDrill(yaml, 12).spec, opts(model));

test('a valid block has no errors or warnings', () => {
  const r = check('for: arch\nnodes:\n  HW:\n    open: hw-components\n    tabs:\n      - { title: A, diagram: hw-algo }\nedges:\n  "HW->SA": { hint: h }\nsteps:\n  - { show: [HW, "HW->SA"], text: t }\n');
  assert.deepEqual(r, { errors: [], warnings: [] });
});

test('every error carries the block line', () => {
  for (const message of check('for: arch\nnodes:\n  NOPE: {}\n').errors) assert.match(message, /^line 12:/);
});

test('unknown for, node, edge, open and diagram ids are errors', () => {
  assert.match(check('for: gone\n').errors[0], /gone/);
  assert.match(check('for: arch\nnodes:\n  NOPE: {}\n').errors[0], /NOPE/);
  assert.match(check('for: arch\nedges:\n  "SA->HW": {}\n').errors[0], /SA->HW/);
  assert.match(check('for: arch\nnodes:\n  HW: { open: missing }\n').errors[0], /missing/);
  assert.match(check('for: arch\nnodes:\n  HW:\n    tabs:\n      - { title: A, diagram: nada }\n').errors[0], /nada/);
});

test('messages and steps: auto belong to sequence diagrams', () => {
  assert.equal(check('for: arch\nmessages:\n  1: {}\n').errors.length, 1);
  assert.equal(check('for: arch\nsteps: auto\n').errors.length, 1);
  assert.deepEqual(check('for: seq\nsteps: auto\nmessages:\n  2: { hint: x }\n', seq).errors, []);
});

test('unknown message numbers and step items are errors', () => {
  assert.match(check('for: seq\nmessages:\n  5: {}\n', seq).errors[0], /5/);
  assert.match(check('for: seq\nsteps:\n  - { show: [1, 9], text: t }\n', seq).errors[0], /9/);
  assert.match(check('for: arch\nsteps:\n  - { show: [HW, XX], text: t }\n').errors[0], /XX/);
});

test('an open target on another page is checked there and only warned about', () => {
  assert.deepEqual(check('for: arch\nnodes:\n  HW: { open: other.md#far }\n'), { errors: [], warnings: [] });
  assert.match(check('for: arch\nnodes:\n  HW: { open: other.md#near }\n').warnings[0], /other\.md#near not found/);
  assert.match(check('for: arch\nnodes:\n  HW: { open: gone.md#far }\n').warnings[0], /gone\.md#far not found/);
});

let tmp;
before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-ids-'));
  await fs.writeFile(path.join(tmp, 'p.md'), '# P\n\n```mermaid id=one\nflowchart LR\nA-->B\n```\n\n```mermaid id=two drill-only\nflowchart LR\nC-->D\n```\n\n```mermaid\nflowchart LR\nE-->F\n```\n');
});
after(async () => {
  await fs.rm(tmp, { recursive: true, force: true });
});

test('diagram ids of a page are read from its fence lines', () => {
  assert.deepEqual([...diagramIdsOf(path.join(tmp, 'p.md'))], ['one', 'two']);
  assert.equal(diagramIdsOf(path.join(tmp, 'missing.md')), null);
});
