import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { rewriteHref } from '../lib/links.mjs';

let tmp, docs, ctx;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-links-'));
  docs = path.join(tmp, 'docs');
  for (const f of ['docs/T/a.md', 'docs/T/b.md', 'docs/dashboards and alerts/c.md', 'docs/T/data.csv', 'proj/x.cs', 'proj/readme.md']) {
    await fs.mkdir(path.dirname(path.join(tmp, f)), { recursive: true });
    await fs.writeFile(path.join(tmp, f), 'x');
  }
  ctx = { fromFile: path.join(docs, 'T', 'a.md'), roots: [docs] };
});

after(async () => {
  await fs.rm(tmp, { recursive: true, force: true });
});

test('sibling markdown becomes html and keeps the anchor', () => {
  assert.deepEqual(rewriteHref('b.md#sec', ctx), { href: 'b.html#sec' });
});

test('percent-encoded markdown path keeps its spelling', () => {
  assert.deepEqual(rewriteHref('../dashboards%20and%20alerts/c.md', ctx), { href: '../dashboards%20and%20alerts/c.html' });
});

test('file outside the roots opens in vscode at the first line of a range', () => {
  const abs = path.join(tmp, 'proj', 'x.cs');
  assert.deepEqual(rewriteHref('../../proj/x.cs#L98-L113', ctx), { href: `vscode://file/${encodeURI(abs)}:98` });
});

test('single-line anchor on an outside file becomes a line suffix', () => {
  const abs = path.join(tmp, 'proj', 'x.cs');
  assert.deepEqual(rewriteHref('../../proj/x.cs#L7', ctx), { href: `vscode://file/${encodeURI(abs)}:7` });
});

test('folder outside the roots opens in vscode', () => {
  assert.deepEqual(rewriteHref('../../proj', ctx), { href: `vscode://file/${encodeURI(path.join(tmp, 'proj'))}` });
});

test('markdown outside the roots opens in vscode, not as html', () => {
  assert.deepEqual(rewriteHref('../../proj/readme.md', ctx), { href: `vscode://file/${encodeURI(path.join(tmp, 'proj', 'readme.md'))}` });
});

test('vscode uri percent-encodes spaces and cyrillic', async () => {
  const dir = path.join(tmp, 'проект с пробелом');
  await fs.mkdir(dir, { recursive: true });
  const { href } = rewriteHref('../../проект с пробелом', ctx);
  assert.equal(href, `vscode://file/${encodeURI(dir)}`);
  assert.match(href, /%20/);
  assert.doesNotMatch(href, /[\sЀ-ӿ]/);
});

test('non-markdown file inside a root is unchanged', () => {
  assert.deepEqual(rewriteHref('data.csv', ctx), { href: 'data.csv' });
});

test('missing target is unchanged with a warning', () => {
  const result = rewriteHref('missing.md', ctx);
  assert.equal(result.href, 'missing.md');
  assert.match(result.warning, /missing\.md/);
});

test('external links and pure anchors are unchanged', () => {
  for (const href of ['https://x.y/a.md', 'http://x.y', 'mailto:a@b.c', 'vscode://file/a', '#top']) {
    assert.deepEqual(rewriteHref(href, ctx), { href });
  }
});
