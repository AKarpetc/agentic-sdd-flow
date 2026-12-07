import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { inlineImage } from '../lib/images.mjs';

const PNG_1X1 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

async function withTree(fn) {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-images-'));
  try {
    await fs.mkdir(path.join(tmp, 'docs', 'T', 'pics dir'), { recursive: true });
    await fs.writeFile(path.join(tmp, 'docs', 'T', 'img.png'), Buffer.from(PNG_1X1, 'base64'));
    await fs.writeFile(path.join(tmp, 'docs', 'T', 'pics dir', 'logo.svg'), '<svg xmlns="http://www.w3.org/2000/svg"/>');
    await fn(path.join(tmp, 'docs', 'T', 'a.md'));
  } finally {
    await fs.rm(tmp, { recursive: true, force: true });
  }
}

test('local png is inlined as a data uri', () => withTree((fromFile) => {
  const result = inlineImage('img.png', fromFile);
  assert.equal(result.src, `data:image/png;base64,${PNG_1X1}`);
  assert.equal(result.warning, undefined);
}));

test('percent-encoded svg path is decoded and inlined with the svg mime type', () => withTree((fromFile) => {
  assert.match(inlineImage('pics%20dir/logo.svg', fromFile).src, /^data:image\/svg\+xml;base64,/);
}));

test('missing image is unchanged with a warning', () => withTree((fromFile) => {
  const result = inlineImage('nope.png', fromFile);
  assert.equal(result.src, 'nope.png');
  assert.match(result.warning, /nope\.png/);
}));

test('external and data images are unchanged without a warning', () => withTree((fromFile) => {
  for (const src of ['https://x.y/a.png', 'data:image/png;base64,AAAA']) {
    assert.deepEqual(inlineImage(src, fromFile), { src });
  }
}));
