import { test } from 'node:test';
import assert from 'node:assert/strict';
import { splitFrontMatter } from '../lib/frontmatter.mjs';

test('extracts the front matter block and counts removed lines', () => {
  const r = splitFrontMatter('---\ntitle: X\n---\n# A');
  assert.equal(r.data.title, 'X');
  assert.equal(r.body, '# A');
  assert.equal(r.bodyLineOffset, 3);
});

test('a file without front matter is returned unchanged', () => {
  const src = '# A\n\ntext\n';
  assert.deepEqual(splitFrontMatter(src), { data: {}, body: src, bodyLineOffset: 0 });
});

test('a horizontal rule after line 1 is not front matter', () => {
  const src = '# A\n\n---\ntitle: X\n---\nmore';
  assert.deepEqual(splitFrontMatter(src), { data: {}, body: src, bodyLineOffset: 0 });
});

test('an empty string yields empty data and body', () => {
  assert.deepEqual(splitFrontMatter(''), { data: {}, body: '', bodyLineOffset: 0 });
});

test('CRLF front matter is recognised', () => {
  const r = splitFrontMatter('---\r\ntitle: X\r\n---\r\n# A');
  assert.equal(r.data.title, 'X');
  assert.equal(r.body, '# A');
  assert.equal(r.bodyLineOffset, 3);
});

test('an unclosed opening fence is not front matter', () => {
  const src = '---\ntitle: X\n# A';
  assert.deepEqual(splitFrontMatter(src), { data: {}, body: src, bodyLineOffset: 0 });
});
