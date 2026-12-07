import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createRenderer } from '../lib/mermaid-renderer.mjs';

let tmp;
let renderer;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-mermaid-'));
  renderer = await createRenderer({ cacheDir: path.join(tmp, 'cache') });
});

after(async () => {
  await renderer?.close();
  await fs.rm(tmp, { recursive: true, force: true });
});

const svgId = (svg) => svg.match(/^<svg[^>]*\bid="([^"]+)"/)[1];

test('renders a sequence diagram in both themes with distinct ids', { timeout: 60000 }, async () => {
  const result = await renderer.render('sequenceDiagram\nA->>B: hi');
  assert.equal(result.error, undefined);
  assert.ok(result.light.startsWith('<svg'));
  assert.ok(result.dark.startsWith('<svg'));
  assert.notEqual(svgId(result.light), svgId(result.dark));
});

test('renders an ER diagram', { timeout: 60000 }, async () => {
  const result = await renderer.render('erDiagram\nA ||--o{ B : has');
  assert.ok(result.light.startsWith('<svg'));
});

test('reports a broken diagram as an error and keeps rendering afterwards', { timeout: 60000 }, async () => {
  const result = await renderer.render('flowchart LR\nA-->');
  assert.equal(typeof result.error, 'string');
  assert.ok(result.error.includes('\n'), 'parse error keeps its detail lines');
  assert.match(result.error, /Expecting/);
  assert.ok(result.error.length <= 2000);
  assert.doesNotMatch(result.error, /\n\s+at /);
  assert.equal(result.light, undefined);

  const next = await renderer.render('flowchart LR\nX-->Y');
  assert.ok(next.light.startsWith('<svg'));
});

test('renders a block with an init directive once, as is', { timeout: 60000 }, async () => {
  const result = await renderer.render("%%{init: {'theme': 'forest'}}%%\nflowchart LR\nP-->Q");
  assert.ok(result.light.startsWith('<svg'));
  assert.equal(result.dark, null);
});

test('serializes concurrent renders', { timeout: 60000 }, async () => {
  const [a, b] = await Promise.all([
    renderer.render('flowchart LR\nC1-->C2'),
    renderer.render('sequenceDiagram\nC3->>C4: yo'),
  ]);
  assert.match(a.light, /C1/);
  assert.match(b.light, /C3/);
});

test('renders a 300-message sequence diagram', { timeout: 60000 }, async () => {
  const lines = ['sequenceDiagram'];
  for (let i = 0; i < 300; i++) lines.push(`P${i % 7}->>P${(i + 3) % 7}: message ${i}`);
  const result = await renderer.render(lines.join('\n'));
  assert.equal(result.error, undefined);
  assert.ok(result.light.startsWith('<svg'));
  assert.ok(result.dark.startsWith('<svg'));
});

test('renders a 40-entity ER diagram', { timeout: 60000 }, async () => {
  const lines = ['erDiagram'];
  for (let i = 0; i < 40; i++) {
    lines.push(`E${i} {\n  int id PK\n  string name\n}`);
    if (i > 0) lines.push(`E${i - 1} ||--o{ E${i} : owns`);
  }
  const result = await renderer.render(lines.join('\n'));
  assert.equal(result.error, undefined);
  assert.ok(result.light.startsWith('<svg'));
});

test('a second renderer serves a rendered source from cache without a browser', { timeout: 60000 }, async () => {
  const cacheDir = path.join(tmp, 'cache-reuse');
  const source = 'flowchart TD\nCached-->Hit';
  const first = await createRenderer({ cacheDir });
  let rendered;
  try {
    rendered = await first.render(source);
  } finally {
    await first.close();
  }

  const offline = await createRenderer({ cacheDir, launch: () => { throw new Error('no browser'); } });
  try {
    assert.deepEqual(await offline.render(source), rendered);
    await assert.rejects(offline.render('flowchart TD\nNot-->Cached'), /no browser/);
  } finally {
    await offline.close();
  }
});

test('a cache entry written under another render config is a miss', { timeout: 60000 }, async () => {
  const cacheDir = path.join(tmp, 'cache-config');
  const source = 'flowchart TD\nConfig-->Miss';
  const first = await createRenderer({ cacheDir });
  try {
    await first.render(source);
  } finally {
    await first.close();
  }
  const file = path.join(cacheDir, `${crypto.createHash('sha256').update(source).digest('hex')}.json`);
  const entry = JSON.parse(await fs.readFile(file, 'utf8'));
  await fs.writeFile(file, JSON.stringify({ ...entry, config: 'another' }));

  const offline = await createRenderer({ cacheDir, launch: () => { throw new Error('no browser'); } });
  try {
    await assert.rejects(offline.render(source), /no browser/);
  } finally {
    await offline.close();
  }
});

test('a page that fails to load closes its browser and the next render starts a new one', async () => {
  let launches = 0;
  let closed = 0;
  const launch = async () => {
    launches += 1;
    return {
      newPage: async () => ({ setContent: async () => { throw new Error('page broke'); } }),
      close: async () => { closed += 1; },
    };
  };
  const broken = await createRenderer({ cacheDir: path.join(tmp, 'broken-page'), launch });
  try {
    await assert.rejects(broken.render('flowchart LR\nA-->B'), /page broke/);
    assert.equal(closed, 1);
    await assert.rejects(broken.render('flowchart LR\nA-->B'), /page broke/);
    assert.equal(launches, 2);
  } finally {
    await broken.close();
  }
  assert.equal(closed, 2);
});

test('close is a no-op when the browser never started', async () => {
  const idle = await createRenderer({ cacheDir: path.join(tmp, 'idle'), launch: () => { throw new Error('no browser'); } });
  await idle.close();
});
