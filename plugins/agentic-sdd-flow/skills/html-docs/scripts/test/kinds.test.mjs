import { test } from 'node:test';
import assert from 'node:assert/strict';
import { KINDS, checkKinds, renderLegend, KIND_CSS } from '../lib/kinds.mjs';

const model = (over = {}) => ({ type: 'flowchart', nodes: [], edges: [], messages: [], definedClasses: [], ...over });

test('a class that is neither a kind nor defined by classDef is an error naming it', () => {
  const m = model({ nodes: [{ key: 'A', kinds: ['service'], classes: ['service', 'hot'] }] });
  const errors = checkKinds(m);
  assert.equal(errors.length, 1);
  assert.match(errors[0], /unknown element kind "hot" on node A/);
  assert.deepEqual(checkKinds({ ...m, definedClasses: ['hot'] }), []);
});

test('idea is a known modifier', () => {
  assert.deepEqual(checkKinds(model({ nodes: [{ key: 'A', kinds: ['store', 'idea'], classes: ['store', 'idea'] }] })), []);
});

test('the legend shows the kinds used and both line styles in Russian', () => {
  const m = model({
    nodes: [
      { key: 'A', kinds: ['service'], classes: ['service'] },
      { key: 'B', kinds: ['store', 'idea'], classes: ['store', 'idea'] },
    ],
    edges: [
      { key: 'A->B', from: 'A', to: 'B', style: 'solid' },
      { key: 'B->A', from: 'B', to: 'A', style: 'dotted' },
    ],
  });
  const html = renderLegend(m, 'ru');
  assert.match(html, /^<div class="diagram-legend">/);
  assert.deepEqual([...html.matchAll(/data-kind="([^"]+)"/g)].map((x) => x[1]), ['service', 'store', 'idea']);
  assert.match(html, /хранилище/);
  assert.match(html, /синхронный вызов/);
  assert.match(html, /асинхронное сообщение/);
  assert.doesNotMatch(html, /очередь/);
});

test('the legend speaks English on an English page', () => {
  const html = renderLegend(model({ nodes: [{ key: 'Q', kinds: ['queue'], classes: ['queue'] }] }), 'en');
  assert.match(html, /queue/);
  assert.doesNotMatch(html, /sync call/);
});

test('no legend for a diagram without kinds or of another type', () => {
  assert.equal(renderLegend(model({ edges: [{ key: 'A->B', from: 'A', to: 'B', style: 'dotted' }] }), 'ru'), '');
  assert.equal(renderLegend({ type: 'other', nodes: [], edges: [], messages: [], definedClasses: [] }, 'ru'), '');
});

test('the kind stylesheet styles every kind by its variables and dashes ideas', () => {
  for (const kind of KINDS) {
    assert.ok(KIND_CSS.includes(`[data-kind~="${kind}"]`), kind);
    assert.ok(KIND_CSS.includes(`var(--kind-${kind}-fill)`), kind);
    assert.ok(KIND_CSS.includes(`var(--kind-${kind}-stroke)`), kind);
    assert.ok(KIND_CSS.includes(`var(--kind-${kind}-text)`), kind);
  }
  assert.match(KIND_CSS, /\[data-kind~="idea"\][^{]*\{[^}]*stroke-dasharray: 6 4/);
});
