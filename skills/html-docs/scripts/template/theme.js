(function () {
  'use strict';

  var KEY = 'html-docs-theme';
  var MODES = ['auto', 'light', 'dark'];
  var root = document.documentElement;
  var system = window.matchMedia('(prefers-color-scheme: dark)');
  var mode = 'auto';

  function storage(action, value) {
    try {
      var store = window.localStorage;
      if (action === 'get') return store.getItem(KEY);
      if (action === 'set') store.setItem(KEY, value);
      else store.removeItem(KEY);
    } catch (error) {
      return null;
    }
    return null;
  }

  function apply() {
    var theme = mode === 'auto' ? (system.matches ? 'dark' : 'light') : mode;
    var changed = root.getAttribute('data-theme') !== theme;
    root.setAttribute('data-theme', theme);
    root.setAttribute('data-theme-mode', mode);
    if (changed) document.dispatchEvent(new CustomEvent('html-docs-theme'));
  }

  function setMode(next) {
    mode = MODES.indexOf(next) > 0 ? next : 'auto';
    if (mode === 'auto') storage('remove');
    else storage('set', mode);
    apply();
  }

  var stored = storage('get');
  mode = MODES.indexOf(stored) > 0 ? stored : 'auto';
  apply();

  system.addEventListener('change', function () {
    if (mode === 'auto') apply();
  });
  window.addEventListener('storage', function (event) {
    if (event.key === KEY) setMode(event.newValue);
  });
  document.addEventListener('click', function (event) {
    if (event.target.closest('.theme-button')) setMode(MODES[(MODES.indexOf(mode) + 1) % MODES.length]);
  });
})();
