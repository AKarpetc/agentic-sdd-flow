import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { langOf, counterpartOf, readDocsLang } from '../lib/lang.mjs';

test('the suffix decides the language, the default covers a bare name', () => {
  assert.equal(langOf('/d/a.en.md', 'ru'), 'en');
  assert.equal(langOf('/d/a.ru.md', 'en'), 'ru');
  assert.equal(langOf('/d/a.md', 'en'), 'en');
  assert.equal(langOf('/d/a.md'), 'ru');
});

test('a page points at the other language of its pair', () => {
  assert.deepEqual(counterpartOf('/d/arch.md', 'en'), ['/d/arch.ru.md']);
  assert.deepEqual(counterpartOf('/d/arch.ru.md', 'en'), ['/d/arch.en.md', '/d/arch.md']);
  assert.deepEqual(counterpartOf('/d/arch.md', 'ru'), ['/d/arch.en.md']);
  assert.deepEqual(counterpartOf('/d/arch.en.md', 'ru'), ['/d/arch.ru.md', '/d/arch.md']);
  assert.deepEqual(counterpartOf('/d/arch.ru.md', 'ru'), ['/d/arch.en.md']);
});

test('docsLang comes from the repository config, ru without it', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'html-docs-lang-'));
  assert.equal(readDocsLang(root), 'ru');
  fs.mkdirSync(path.join(root, '.claude'));
  fs.writeFileSync(path.join(root, '.claude', 'agentic-sdd-flow.json'), JSON.stringify({ docsLang: 'en' }));
  assert.equal(readDocsLang(root), 'en');
  fs.rmSync(root, { recursive: true, force: true });
});
