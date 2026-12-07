import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseFenceInfo } from '../lib/fence-info.mjs';

test('reads id, a quoted title and the drill-only flag', () => {
  assert.deepEqual(parseFenceInfo('mermaid id=arch title="Архитектура" drill-only'), {
    lang: 'mermaid',
    id: 'arch',
    title: 'Архитектура',
    drillOnly: true,
  });
});

test('a bare language has no id, title or flag', () => {
  assert.deepEqual(parseFenceInfo('mermaid'), { lang: 'mermaid', id: null, title: null, drillOnly: false });
});

test('the language is lower-cased and a chart takes an id too', () => {
  const info = parseFenceInfo('Chart id=cap');
  assert.equal(info.lang, 'chart');
  assert.equal(info.id, 'cap');
});

test('an empty info string has an empty language', () => {
  assert.deepEqual(parseFenceInfo(''), { lang: '', id: null, title: null, drillOnly: false });
});

test('unknown keys are ignored', () => {
  assert.equal(parseFenceInfo('mermaid foo=bar id=x').id, 'x');
});
