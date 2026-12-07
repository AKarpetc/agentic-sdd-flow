import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { renderTab } from '../lib/tabs.mjs';

let root, opts;

before(async () => {
  root = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-tabs-'));
  await fs.mkdir(path.join(root, 'src dir'));
  await fs.writeFile(path.join(root, 'src dir', 'a.cs'), 'line1\nvar two = 2;\nvar three = 3;\nline4\n');
  await fs.writeFile(path.join(root, 'bad.json'), '{oops');
  await fs.writeFile(path.join(root, 'indented.cs'), 'class A\n{\n        var a = 1;\n            var b = 2;\n}\n');
  await fs.writeFile(path.join(root, 'ok.json'), '{"a":1,"b":[true]}');
  await fs.writeFile(path.join(root, 't.csv'), 'name,count\n"a,b",2\nc,3\n');
  await fs.writeFile(path.join(root, 'rows.json'), '[{"x":1},{"y":2}]');
  opts = { workspaceRoot: root, fragmentCtx: { fromFile: path.join(root, 'doc.md'), roots: [root], lineOffset: 0 } };
});

after(async () => {
  await fs.rm(root, { recursive: true, force: true });
});

const tab = (kind, value, title = 'T') => ({ title, kind, value });

test('a code tab shows its line range with a VS Code link to the first line', () => {
  const r = renderTab(tab('code', 'src dir/a.cs#L2-L3'), opts);
  assert.deepEqual(r.errors, []);
  assert.match(r.html, /<pre class="tab-code" data-start="2"><span class="line-numbers"[^>]*>2\n3<\/span><code class="hljs language-csharp">/);
  assert.ok(r.html.includes('two') && r.html.includes('three'));
  assert.ok(!r.html.includes('line1') && !r.html.includes('line4'));
  assert.match(r.html, /href="vscode:\/\/file\/[^"]*src%20dir\/a\.cs:2"/);
  assert.deepEqual(r.deps, [path.join(root, 'src dir', 'a.cs')]);
  assert.equal(r.title, 'T');
  assert.equal(r.diagram, null);
});

test('a code tab without a range shows the whole file', () => {
  const r = renderTab(tab('code', 'src dir/a.cs'), opts);
  assert.ok(r.html.includes('line1') && r.html.includes('line4'));
  assert.match(r.html, /data-start="1"/);
});

test('a range past the end of the file is an error', () => {
  assert.match(renderTab(tab('code', 'src dir/a.cs#L3-L9'), opts).errors[0], /outside the file/);
});

test('a missing file is an error that still records the dependency', () => {
  const r = renderTab(tab('json', 'nope.json'), opts);
  assert.match(r.errors[0], /not found/);
  assert.deepEqual(r.deps, [path.join(root, 'nope.json')]);
});

test('a path outside the workspace root is an error', () => {
  assert.match(renderTab(tab('code', '../outside.cs'), opts).errors[0], /outside/);
});

test('a JSON tab pretty-prints and highlights; invalid JSON is an error', () => {
  const r = renderTab(tab('json', 'ok.json'), opts);
  assert.match(r.html, /hljs/);
  assert.ok(r.html.includes('\n  '), 'indented by two spaces');
  assert.equal(renderTab(tab('json', 'bad.json'), opts).errors.length, 1);
});

test('a CSV table keeps a quoted comma inside one cell', () => {
  const r = renderTab(tab('table', 't.csv'), opts);
  assert.deepEqual(r.errors, []);
  assert.match(r.html, /^<div class="table-wrap"><table>/);
  assert.match(r.html, /<th>name<\/th><th>count<\/th>/);
  assert.match(r.html, /<td>a,b<\/td><td>2<\/td>/);
});

test('table rows take the union of keys in first-seen order, from a file or inline', () => {
  for (const value of ['rows.json', { rows: [{ x: 1 }, { y: 2 }] }]) {
    const r = renderTab(tab('table', value), opts);
    assert.match(r.html, /<th>x<\/th><th>y<\/th>/);
    assert.match(r.html, /<tr><td>1<\/td><td><\/td><\/tr>/);
  }
});

test('table cells are escaped', () => {
  assert.match(renderTab(tab('table', { rows: [{ a: '<b>' }] }), opts).html, /<td>&lt;b&gt;<\/td>/);
});

test('a markdown tab renders a fragment and a diagram tab is a reference', () => {
  assert.match(renderTab(tab('markdown', '1. **x**'), opts).html, /<strong>x<\/strong>/);
  assert.deepEqual(renderTab(tab('diagram', 'hw-algo', 'Алгоритм'), opts), { title: 'Алгоритм', html: null, diagram: 'hw-algo', deps: [], errors: [] });
});

test('a code tab numbers its lines and drops the indent the range shares', () => {
  const r = renderTab(tab('code', 'indented.cs#L3-L4'), opts);
  assert.match(r.html, /<span class="line-numbers" aria-hidden="true">3\n4<\/span>/);
  const code = /<code[^>]*>([^]*)<\/code>/.exec(r.html)[1].replace(/<[^>]+>/g, '');
  assert.equal(code, 'var a = 1;\n    var b = 2;');
});
