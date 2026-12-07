import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseDrill } from '../lib/drill.mjs';

const EXAMPLE = `for: arch
nodes:
  HW:
    hint: Берёт холдер с готовой работой, собирает карточки
    open: hw-components
    tabs:
      - title: Псевдокод
        markdown: |
          1. Взять холдер.
      - title: Код
        code: projects/x/src/RecordWorker.cs#L40-L90
      - title: Алгоритм
        diagram: hw-algo
      - title: Пример события
        json: projects/x/tests/samples/product-changed.json
edges:
  "HW->SA":
    hint: gRPC batch, до 500 карточек
messages:
  3: { hint: Подписчик подтверждает сообщение }
steps:
  - { show: [1, 2], text: Событие приходит }
  - { show: [3], text: Подтверждение }
`;

test('parses nodes, edges, messages and steps of the spec example', () => {
  const { spec, errors } = parseDrill(EXAMPLE, 10);
  assert.deepEqual(errors, []);
  assert.equal(spec.for, 'arch');
  assert.equal(spec.line, 10);
  assert.equal(spec.nodes.HW.open, 'hw-components');
  assert.equal(spec.nodes.HW.hint, 'Берёт холдер с готовой работой, собирает карточки');
  assert.deepEqual(spec.nodes.HW.tabs.map((t) => t.kind), ['markdown', 'code', 'diagram', 'json']);
  assert.equal(spec.nodes.HW.tabs[1].value, 'projects/x/src/RecordWorker.cs#L40-L90');
  assert.equal(spec.edges['HW->SA'].hint, 'gRPC batch, до 500 карточек');
  assert.deepEqual(spec.edges['HW->SA'].tabs, []);
  assert.equal(spec.messages[3].hint, 'Подписчик подтверждает сообщение');
  assert.deepEqual(spec.steps[1], { show: [3], text: 'Подтверждение' });
});

test('steps: auto is kept as auto', () => {
  assert.equal(parseDrill('for: s\nsteps: auto\n', 1).spec.steps, 'auto');
});

test('an entry without hint or open gets nulls and empty tabs', () => {
  const { spec } = parseDrill('for: a\nnodes:\n  X: {}\n', 1);
  assert.deepEqual(spec.nodes.X, { hint: null, open: null, tabs: [] });
  assert.deepEqual(spec.edges, {});
  assert.deepEqual(spec.messages, {});
  assert.equal(spec.steps, null);
});

test('rows is a table tab', () => {
  const { spec, errors } = parseDrill('for: a\nnodes:\n  X:\n    tabs:\n      - { title: T, rows: [{a: 1}] }\n', 1);
  assert.deepEqual(errors, []);
  assert.deepEqual(spec.nodes.X.tabs[0], { title: 'T', kind: 'table', value: { rows: [{ a: 1 }] } });
});

const errorsOf = (yaml) => parseDrill(yaml, 7).errors;

test('a tab with two kinds or none is an error', () => {
  const two = errorsOf('for: a\nnodes:\n  X:\n    tabs:\n      - { title: T, code: a.cs, json: b.json }\n');
  assert.equal(two.length, 1);
  assert.match(two[0], /exactly one of/);
  assert.match(two[0], /^line 7:/);
  assert.match(errorsOf('for: a\nnodes:\n  X:\n    tabs:\n      - { title: T }\n')[0], /exactly one of/);
});

test('an unknown key is an error that names it', () => {
  assert.match(errorsOf('for: a\nnodez: {}\n')[0], /nodez/);
});

test('a missing for is an error', () => {
  assert.match(errorsOf('nodes: {}\n')[0], /for/);
});

test('invalid YAML gives no spec and one error', () => {
  const { spec, errors } = parseDrill('for: [a\n', 3);
  assert.equal(spec, null);
  assert.equal(errors.length, 1);
  assert.match(errors[0], /^line 3:/);
});

test('rows that are not a list of objects is an error', () => {
  assert.equal(errorsOf("for: a\nnodes:\n  X:\n    tabs:\n      - { title: T, table: { rows: 'x' } }\n").length, 1);
});

test('a step without show is an error', () => {
  assert.equal(errorsOf('for: a\nsteps:\n  - { text: t }\n').length, 1);
});

test('an unknown key in a step is an error, so a comma in an unquoted text cannot truncate it', () => {
  const errors = parseDrill('for: a\nsteps:\n  - { show: [1], text: Ключ удаляется, только если seq не изменился }\n', 4).errors;
  assert.equal(errors.length, 1);
  assert.match(errors[0], /step 1: unknown key "только если seq не изменился"/);
});
