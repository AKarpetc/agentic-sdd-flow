import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { createRenderer } from '../lib/mermaid-renderer.mjs';

const require = createRequire(import.meta.url);
let tmp;
let renderer;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-model-'));
  renderer = await createRenderer({ cacheDir: path.join(tmp, 'cache') });
});

after(async () => {
  await renderer?.close();
  await fs.rm(tmp, { recursive: true, force: true });
});

const T = { timeout: 60000 };
const count = (text, needle) => text.split(needle).length - 1;
const keys = (list) => list.map((x) => x.key);

test('flowchart: node keys, kinds, duplicate edge keys and styles, stamped in both themes', T, async () => {
  const r = await renderer.render('flowchart LR\n A_1[Svc]:::service --> B[(Db)]\n A_1 -.->|evt| C\n A_1 --> B\n class B store\n class B idea');
  assert.equal(r.model.type, 'flowchart');
  assert.deepEqual(keys(r.model.nodes), ['A_1', 'B', 'C']);
  assert.deepEqual(r.model.nodes[0].kinds, ['service']);
  assert.deepEqual(r.model.nodes[0].classes, ['service']);
  assert.ok(r.light.includes('data-kind="store idea"'));
  assert.ok(r.model.nodes[1].kinds.includes('store') && r.model.nodes[1].kinds.includes('idea'));
  assert.deepEqual(keys(r.model.edges), ['A_1->B', 'A_1->C', 'A_1->B#2']);
  assert.deepEqual(r.model.edges.map((e) => e.style), ['solid', 'dotted', 'solid']);
  assert.deepEqual(r.model.edges[1], { key: 'A_1->C', from: 'A_1', to: 'C', style: 'dotted', label: 'evt' });
  assert.equal(r.model.edges[0].label, '');
  for (const svg of [r.light, r.dark]) {
    assert.ok(svg.startsWith('<svg'));
    assert.ok(svg.includes('data-node="A_1"'));
    assert.ok(svg.includes('data-edge="A_1-&gt;B#2"') || svg.includes('data-edge="A_1->B#2"'));
  }
});

test('flowchart: classes defined by classDef are listed', T, async () => {
  const r = await renderer.render('flowchart LR\n A:::hot --> B\n classDef hot fill:#f00');
  assert.deepEqual(r.model.definedClasses, ['hot']);
  assert.deepEqual(r.model.nodes[0].kinds, []);
  assert.deepEqual(r.model.nodes[0].classes, ['hot']);
});

test('swimlane: lanes are not nodes, edges keep flowchart keys', T, async () => {
  const r = await renderer.render('swimlane-beta LR\n subgraph Shop\n A-->B\n end\n subgraph PS\n C\n end\n B-->C');
  assert.equal(r.model.type, 'swimlane');
  assert.deepEqual(keys(r.model.nodes), ['A', 'B', 'C']);
  assert.deepEqual(keys(r.model.edges), ['A->B', 'B->C']);
  assert.ok(r.light.includes('data-node="C"'));
});

test('sequence: messages are numbered past notes and loops and stamped once each', T, async () => {
  const r = await renderer.render('sequenceDiagram\nautonumber\nA->>B: one\nNote over A: n\nloop x\nB-->>A: two\nend\nA->>A: self');
  assert.equal(r.model.type, 'sequence');
  assert.deepEqual(r.model.messages, [
    { n: 1, from: 'A', to: 'B' },
    { n: 2, from: 'B', to: 'A' },
    { n: 3, from: 'A', to: 'A' },
  ]);
  assert.deepEqual(keys(r.model.nodes), ['A', 'B']);
  const doc = new DOMParserLite(r.light);
  assert.equal(doc.count('data-message="2"'), 2);
  assert.ok(doc.tagWith('data-message="2"', 'two'));
  assert.ok(r.light.includes('data-node="A"'));
});

test('c4: aliases, kinds by shape type and relations mapped in order', T, async () => {
  const r = await renderer.render('C4Container\nPerson(u,"User")\nContainer(api,"API")\nContainerDb(db,"DB")\nRel(u,api,"calls")\nRel(api,db,"reads")');
  assert.equal(r.model.type, 'c4');
  assert.deepEqual(keys(r.model.nodes), ['u', 'api', 'db']);
  assert.deepEqual(r.model.nodes.map((n) => n.kinds), [['actor'], ['service'], ['store']]);
  assert.ok(r.light.includes('data-kind="store"'));
  assert.deepEqual(keys(r.model.edges), ['u->api', 'api->db']);
  assert.equal(r.model.edges[1].label, 'reads');
  const group = new DOMParserLite(r.light).elementWith('data-edge="api-&gt;db"') ?? new DOMParserLite(r.light).elementWith('data-edge="api->db"');
  assert.ok(group && group.includes('reads'), 'the stamped relation carries its label');
});

test('er: entity names are keys, the alias only labels them', T, async () => {
  const r = await renderer.render('erDiagram\nSTORE["catalog.store"] {\n int id PK\n}\nPRODUCT { int id PK }\nSTORE ||--o{ PRODUCT : has');
  assert.equal(r.model.type, 'er');
  assert.deepEqual(keys(r.model.nodes), ['STORE', 'PRODUCT']);
  assert.deepEqual(keys(r.model.edges), ['STORE->PRODUCT']);
  assert.ok(r.light.includes('data-node="STORE"'));
  assert.match(r.light, /data-edge="STORE-(&gt;|>)PRODUCT"/);
});

test('state: states and transitions', T, async () => {
  const r = await renderer.render('stateDiagram-v2\n[*] --> Draft\nDraft --> Pub: go');
  assert.equal(r.model.type, 'state');
  const nodeKeys = keys(r.model.nodes);
  assert.ok(nodeKeys.includes('Draft') && nodeKeys.includes('Pub'));
  assert.ok(keys(r.model.edges).includes('Draft->Pub'));
  assert.ok(r.light.includes('data-node="Draft"'));
  assert.match(r.light, /data-edge="Draft-(&gt;|>)Pub"/);
});

test('other diagram types get an empty model', T, async () => {
  const r = await renderer.render('pie\n"a": 1');
  assert.deepEqual(r.model, { type: 'other', nodes: [], edges: [], messages: [], definedClasses: [] });
  assert.ok(!r.light.includes('data-node'));
});

test('a block with an init directive is stamped too', T, async () => {
  const r = await renderer.render("%%{init: {'theme': 'forest'}}%%\nflowchart LR\nP-->Q");
  assert.equal(r.dark, null);
  assert.ok(r.light.includes('data-node="P"'));
});

test('a cache entry from before stamping is a miss', T, async () => {
  const cacheDir = path.join(tmp, 'legacy');
  await fs.mkdir(cacheDir, { recursive: true });
  const source = 'flowchart TD\nOld-->Entry';
  const legacyConfig = crypto
    .createHash('sha256')
    .update(JSON.stringify({ securityLevel: 'strict', maxTextSize: 200000, maxEdges: 2000, themes: { light: 'default', dark: 'dark' } }))
    .digest('hex')
    .slice(0, 12);
  const file = path.join(cacheDir, `${crypto.createHash('sha256').update(source).digest('hex')}.json`);
  const mermaid = require('mermaid/package.json').version;
  await fs.writeFile(file, JSON.stringify({ mermaid, config: legacyConfig, light: '<svg>old</svg>', dark: '<svg>old</svg>' }));
  const fresh = await createRenderer({ cacheDir });
  try {
    const r = await fresh.render(source);
    assert.ok(r.model, 'rendered again with a model');
    assert.ok(r.light.includes('data-node="Old"'));
  } finally {
    await fresh.close();
  }
});

// String helpers: the node test runner has no DOM.
class DOMParserLite {
  constructor(svg) { this.svg = svg; }
  count(attr) { return count(this.svg, attr); }
  elementWith(attr) {
    const at = this.svg.indexOf(attr);
    if (at < 0) return null;
    const start = this.svg.lastIndexOf('<', at);
    const tag = /^<(\w+)/.exec(this.svg.slice(start))[1];
    const close = this.svg.indexOf(`</${tag}>`, at);
    return this.svg.slice(start, close < 0 ? at + 200 : close);
  }
  tagWith(attr, text) {
    let from = 0;
    for (;;) {
      const at = this.svg.indexOf(attr, from);
      if (at < 0) return false;
      const start = this.svg.lastIndexOf('<', at);
      const end = this.svg.indexOf('<', this.svg.indexOf('>', at) + 1);
      if (this.svg.slice(start, end).includes(text) || this.svg.slice(this.svg.indexOf('>', at) + 1, end).includes(text)) return true;
      from = at + attr.length;
    }
  }
}

test('the cache config id follows the model script', async () => {
  const { configIdFor } = await import('../lib/mermaid-renderer.mjs');
  assert.notEqual(configIdFor('a'), configIdFor('b'));
  assert.equal(configIdFor('a'), configIdFor('a'));
});
