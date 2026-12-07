import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const code = fs.readFileSync(new URL('../template/theme.js', import.meta.url), 'utf8');

function run({ systemDark = false, stored = null, storageThrows = false } = {}) {
  const attrs = {};
  const listeners = {};
  const media = { matches: systemDark, addEventListener: (_, fn) => { media.onchange = fn; } };
  const store = new Map(stored ? [['html-docs-theme', stored]] : []);
  const localStorage = {
    getItem: (k) => { if (storageThrows) throw new Error('denied'); return store.get(k) ?? null; },
    setItem: (k, v) => { if (storageThrows) throw new Error('denied'); store.set(k, v); },
    removeItem: (k) => { if (storageThrows) throw new Error('denied'); store.delete(k); },
  };
  const document = {
    documentElement: { setAttribute: (k, v) => { attrs[k] = v; }, getAttribute: (k) => attrs[k] },
    addEventListener: (type, fn) => { listeners[type] = fn; },
    dispatchEvent: () => true,
  };
  const window = { matchMedia: () => media, addEventListener: () => {} };
  Object.defineProperty(window, 'localStorage', { get: () => localStorage });
  vm.runInNewContext(code, { window, document, CustomEvent: class { constructor(t) { this.type = t; } } });
  const click = () => listeners.click({ target: { closest: (sel) => (sel === '.theme-button' ? {} : null) } });
  return { attrs, media, store, click };
}

test('without a stored choice the theme follows the system', () => {
  assert.equal(run({ systemDark: true }).attrs['data-theme'], 'dark');
  assert.equal(run({ systemDark: false }).attrs['data-theme'], 'light');
  assert.equal(run().attrs['data-theme-mode'], 'auto');
});

test('a stored choice wins over the system', () => {
  const { attrs } = run({ systemDark: true, stored: 'light' });
  assert.equal(attrs['data-theme'], 'light');
  assert.equal(attrs['data-theme-mode'], 'light');
});

test('in auto mode a system change switches the theme live', () => {
  const t = run({ systemDark: false });
  t.media.matches = true;
  t.media.onchange();
  assert.equal(t.attrs['data-theme'], 'dark');
});

test('the theme button cycles auto, light, dark and back to auto', () => {
  const t = run({ systemDark: true });
  t.click();
  assert.deepEqual([t.attrs['data-theme-mode'], t.attrs['data-theme'], t.store.get('html-docs-theme')], ['light', 'light', 'light']);
  t.click();
  assert.deepEqual([t.attrs['data-theme-mode'], t.attrs['data-theme']], ['dark', 'dark']);
  t.click();
  assert.deepEqual([t.attrs['data-theme-mode'], t.attrs['data-theme'], t.store.has('html-docs-theme')], ['auto', 'dark', false]);
});

test('blocked storage falls back to the system theme and the button still works', () => {
  const t = run({ systemDark: true, storageThrows: true });
  assert.equal(t.attrs['data-theme'], 'dark');
  t.click();
  assert.equal(t.attrs['data-theme'], 'light');
});
