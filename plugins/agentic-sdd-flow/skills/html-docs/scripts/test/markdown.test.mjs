import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { renderMarkdown, renderFragment } from '../lib/markdown.mjs';

const fence = (info, body) => '```' + info + '\n' + body + '\n```\n';

let tmp, ctx;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-markdown-'));
  await fs.writeFile(path.join(tmp, 'a.md'), 'x');
  await fs.writeFile(path.join(tmp, 'b.md'), 'x');
  await fs.writeFile(path.join(tmp, 'img.png'), Buffer.from([0x89, 0x50, 0x4e, 0x47]));
  ctx = { fromFile: path.join(tmp, 'a.md'), roots: [tmp], lineOffset: 0 };
});

after(async () => {
  await fs.rm(tmp, { recursive: true, force: true });
});

test('first h1 is the title; h2 and h3 become headings with Cyrillic slugs', () => {
  const r = renderMarkdown('# Т\n## Раздел один\n### Sub\n#### Deep\n', ctx);
  assert.equal(r.title, 'Т');
  assert.deepEqual(r.headings, [
    { level: 2, id: 'раздел-один', text: 'Раздел один' },
    { level: 3, id: 'sub', text: 'Sub' },
  ]);
  assert.match(r.html, /id="раздел-один"/);
});

test('title is plain text and slugs drop punctuation', () => {
  const r = renderMarkdown('# A `code` *b*\n## Шаг 1: план, v2!\n', ctx);
  assert.equal(r.title, 'A code b');
  assert.equal(r.headings[0].id, 'шаг-1-план-v2');
});

test('duplicate headings get unique ids', () => {
  const r = renderMarkdown('## Итог\n## Итог\n', ctx);
  assert.deepEqual(r.headings.map((h) => h.id), ['итог', 'итог-1']);
});

test('body without h1 has no title', () => {
  assert.equal(renderMarkdown('## Only\ntext\n', ctx).title, null);
});

test('mermaid fences become placeholders with their line in the file', () => {
  const body = 'intro\n\n' + fence('mermaid', 'graph TD\nA-->B') + '\ntext\n\n' + fence('Mermaid', 'sequenceDiagram\nA->>B: hi');
  const r = renderMarkdown(body, { ...ctx, lineOffset: 3 });
  assert.equal(r.diagrams.length, 2);
  assert.ok(r.html.includes('<!--html-docs:diagram:0-->'));
  assert.ok(r.html.includes('<!--html-docs:diagram:1-->'));
  assert.deepEqual(r.diagrams[0], { index: 0, source: 'graph TD\nA-->B\n', line: 6, id: null, title: null, drillOnly: false });
  assert.equal(r.diagrams[1].index, 1);
  assert.equal(r.diagrams[1].line, 13);
  assert.ok(!r.html.includes('graph TD'));
});

test('valid chart fence becomes a canvas with its JSON config', () => {
  const config = { type: 'bar', data: { labels: ['a'], datasets: [{ data: [1] }] } };
  const r = renderMarkdown(fence('chart', JSON.stringify(config)), ctx);
  assert.equal(r.charts, 1);
  const m = /<figure class="chart"><canvas><\/canvas><script type="application\/json">(.*)<\/script><\/figure>/s.exec(r.html);
  assert.ok(m, r.html);
  assert.deepEqual(JSON.parse(m[1]), config);
  assert.deepEqual(r.warnings, []);
});

test('chart JSON cannot close its script element', () => {
  const config = { type: 'bar', options: { plugins: { title: { text: '</script><b>' } } } };
  const r = renderMarkdown(fence('chart', JSON.stringify(config)), ctx);
  const json = /<script type="application\/json">(.*?)<\/script><\/figure>/s.exec(r.html)[1];
  assert.ok(!json.includes('<'));
  assert.deepEqual(JSON.parse(json), config);
});

test('invalid chart JSON renders an escaped error and a warning', () => {
  const r = renderMarkdown('text\n\n' + fence('chart', '{bad <b>'), { ...ctx, lineOffset: 2 });
  assert.equal(r.charts, 0);
  assert.equal(r.warnings.length, 1);
  assert.match(r.warnings[0], /chart/);
  assert.match(r.warnings[0], /line 5/);
  assert.match(r.html, /<div class="render-error">/);
  assert.ok(r.html.includes('{bad &lt;b&gt;'));
  assert.ok(!r.html.includes('<canvas>'));
});

test('known language is highlighted at build time', () => {
  const r = renderMarkdown(fence('csharp', 'var x = 1;'), ctx);
  assert.match(r.html, /hljs-keyword/);
});

test('unknown language is escaped, not highlighted', () => {
  const r = renderMarkdown(fence('nosuchlang', '<b>x</b>'), ctx);
  assert.ok(r.html.includes('&lt;b&gt;x&lt;/b&gt;'));
  assert.ok(!r.html.includes('hljs-'));
});

test('raw HTML passes through', () => {
  const r = renderMarkdown('<details><summary>s</summary>t</details>\n', ctx);
  assert.ok(r.html.includes('<details><summary>s</summary>t</details>'));
});

test('links go through rewriteHref and images through inlineImage', () => {
  const r = renderMarkdown('[b](b.md#x) [gone](missing.md) ![i](img.png) ![no](nope.png)\n', ctx);
  assert.match(r.html, /href="b\.html#x"/);
  assert.match(r.html, /src="data:image\/png;base64,/);
  assert.deepEqual(r.warnings, ['broken link missing.md', 'broken image nope.png']);
});

test('file names in prose are not turned into links', () => {
  const r = renderMarkdown('See CLAUDE.md and https://example.com\n', ctx);
  assert.ok(!r.html.includes('http://CLAUDE.md'));
  assert.match(r.html, /<a href="https:\/\/example\.com" target="_blank" rel="noopener noreferrer">/);
});

test('web links open in a new tab, links to other docs and to the editor stay in place', () => {
  const r = renderMarkdown('[web](http://example.com/x#L4) [doc](b.md) [here](#part)\n', ctx);
  assert.match(r.html, /<a href="http:\/\/example\.com\/x#L4" target="_blank" rel="noopener noreferrer">web<\/a>/);
  assert.match(r.html, /<a href="b\.html">doc<\/a>/);
  assert.match(r.html, /<a href="#part">here<\/a>/);
});

test('task list items render disabled checkboxes', () => {
  const r = renderMarkdown('- [ ] a\n- [x] b\n- [X] c\n- plain [ ] d\n', ctx);
  assert.match(r.html, /<li class="task-list-item"><input type="checkbox" disabled> a<\/li>/);
  assert.match(r.html, /<li class="task-list-item"><input type="checkbox" disabled checked> b<\/li>/);
  assert.match(r.html, /<input type="checkbox" disabled checked> c<\/li>/);
  assert.match(r.html, /<li>plain \[ \] d<\/li>/);
});

test('a mermaid fence carries its id, title and drill-only flag; a drill fence renders nothing', () => {
  const body = fence('mermaid id=a title="Схема" drill-only', 'flowchart LR\nA-->B') + '\n' + fence('drill', 'for: a\nnodes: {}');
  const r = renderMarkdown(body, ctx);
  assert.equal(r.diagrams[0].id, 'a');
  assert.equal(r.diagrams[0].title, 'Схема');
  assert.equal(r.diagrams[0].drillOnly, true);
  assert.deepEqual(r.drills, [{ text: 'for: a\nnodes: {}\n', line: 6 }]);
  assert.ok(!r.html.includes('for: a'));
});

test('a fragment renders markdown and rejects a mermaid fence', () => {
  assert.match(renderFragment('**b**', ctx).html, /<strong>b<\/strong>/);
  const r = renderFragment(fence('mermaid', 'flowchart LR\nA-->B'), ctx);
  assert.equal(r.errors.length, 1);
  assert.match(r.errors[0], /diagram:/);
});

const barChart = (drill) => ({
  type: 'bar',
  data: { labels: ['Mon', 'Tue'], datasets: [{ label: 'errors', data: [1, 2] }] },
  options: { plugins: { annotation: { annotations: {} }, zoom: { zoom: { wheel: { enabled: true } } } } },
  ...(drill ? { drill } : {}),
});

test('a chart takes an id and drill points; the drill key leaves the Chart.js config', () => {
  const r = renderMarkdown(fence('chart id=cap', JSON.stringify(barChart({ points: { Mon: { hint: 'h' }, 'errors/Tue': {} } }))), ctx);
  assert.deepEqual(r.errors, []);
  assert.match(r.html, /<figure class="chart" data-chart-id="cap">/);
  const config = JSON.parse(/<canvas><\/canvas><script type="application\/json">(.*?)<\/script>/s.exec(r.html)[1]);
  assert.equal(config.drill, undefined);
  assert.equal(r.chartDrills.length, 1);
  assert.deepEqual(Object.keys(r.chartDrills[0].points), ['Mon', 'errors/Tue']);
  assert.equal(r.chartDrills[0].points.Mon.hint, 'h');
  assert.ok(r.html.includes(`<!--html-docs:chart-drill:${r.chartDrills[0].index}-->`));
});

test('a drill point missing from the data is an error with its line', () => {
  const r = renderMarkdown('x\n\n' + fence('chart', JSON.stringify(barChart({ points: { Sun: {} } }))), ctx);
  assert.equal(r.errors.length, 1);
  assert.match(r.errors[0], /^line 3: chart drill point "Sun" not in data/);
});

test('chart plugins are detected from the options', () => {
  const r = renderMarkdown(fence('chart', JSON.stringify(barChart())), ctx);
  assert.deepEqual([...r.chartPlugins].sort(), ['annotation', 'zoom']);
  assert.deepEqual(r.chartDrills, []);
});
