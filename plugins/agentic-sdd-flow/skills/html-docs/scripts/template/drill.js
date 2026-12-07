// html-docs drill: navigation between diagram levels, the side panel, hints and the URL hash.
(function () {
  'use strict';
  var H = window.htmlDocs;
  if (!H) return;

  var LABELS = {
    ru: { back: 'Назад', open: 'Открыть схему', expand: 'Развернуть', close: 'Закрыть' },
    en: { back: 'Back', open: 'Open diagram', expand: 'Expand', close: 'Close' },
  };
  var DRAG = 5;
  var EMPTY = { nodes: {}, edges: {}, messages: {}, steps: [], model: { type: 'other', nodes: [], edges: [], messages: [] }, lang: 'ru' };
  var copies = 0;
  var dataCache = new WeakMap();
  var navs = new Map();
  var openPanels = [];
  var byId = {};

  document.querySelectorAll('figure.diagram[data-diagram-id]').forEach(function (figure) {
    var id = figure.getAttribute('data-diagram-id');
    if (!byId[id]) byId[id] = figure;
  });

  function dataOf(figure) {
    if (!dataCache.has(figure)) {
      var script = figure.querySelector(':scope > script.drill-data');
      dataCache.set(figure, script ? JSON.parse(script.textContent) : EMPTY);
    }
    return dataCache.get(figure);
  }

  function labels(figure) {
    return LABELS[dataOf(figure).lang] || LABELS.ru;
  }

  function titleOf(figure) {
    return figure.getAttribute('data-diagram-title') || figure.getAttribute('data-diagram-id') || '';
  }

  function mainStage(root) {
    return root.querySelector(':scope > .diagram-body > .diagram-stage');
  }

  function navOf(root) {
    if (!navs.has(root)) navs.set(root, { stack: [{ id: root.getAttribute('data-diagram-id'), figure: root }], drilled: false });
    return navs.get(root);
  }

  function currentLevel(root) {
    var stack = navOf(root).stack;
    var top = stack[stack.length - 1];
    return { id: top.id, figure: top.figure, data: dataOf(top.figure) };
  }

  // Builds the theme containers of a figure from its pristine copy; a suffix renames its SVG ids
  // so the page never holds two of one id.
  function themesOf(source, rename) {
    var suffix = '';
    if (rename) {
      copies += 1;
      suffix = '-v' + copies;
    }
    return H.pristineOf(source).map(function (part) {
      var container = document.createElement('div');
      container.className = part.className;
      var match = /<svg[^>]*\sid="([^"]+)"/.exec(part.html);
      container.innerHTML = suffix && match ? part.html.split(match[1]).join(match[1] + suffix) : part.html;
      return container;
    });
  }

  function cloneThemes(source) {
    return themesOf(source, true);
  }

  function attrSelector(name, value) {
    return '[' + name + '="' + String(value).replace(/["\\]/g, '\\$&') + '"]';
  }

  function markDrillable(root) {
    var stage = mainStage(root);
    var data = currentLevel(root).data;
    var mark = function (attr, group) {
      Object.keys(group).forEach(function (key) {
        var entry = group[key];
        var active = entry.open || entry.href || (entry.tabs && entry.tabs.length);
        stage.querySelectorAll(attrSelector(attr, key)).forEach(function (el) {
          el.classList.toggle('is-drillable', Boolean(active));
          el.classList.toggle('has-hint', Boolean(entry.hint));
        });
      });
    };
    mark('data-node', data.nodes);
    mark('data-edge', data.edges);
    mark('data-message', data.messages);
  }

  function renderCrumbs(root) {
    var nav = navOf(root);
    var crumbs = root.querySelector(':scope > .drill-crumbs');
    crumbs.replaceChildren();
    crumbs.hidden = nav.stack.length < 2;
    if (crumbs.hidden) return;
    var back = document.createElement('button');
    back.type = 'button';
    back.className = 'crumb-back';
    back.textContent = '←';
    back.setAttribute('aria-label', labels(root).back);
    back.addEventListener('click', function () { popTo(root, nav.stack.length - 2, true); });
    crumbs.append(back);
    nav.stack.forEach(function (level, i) {
      if (i) crumbs.append(document.createTextNode(' › '));
      var item = document.createElement(i === nav.stack.length - 1 ? 'span' : 'button');
      item.textContent = titleOf(level.figure);
      if (item.tagName === 'BUTTON') {
        item.type = 'button';
        item.addEventListener('click', function () { popTo(root, i, true); });
      } else item.setAttribute('aria-current', 'page');
      crumbs.append(item);
    });
  }

  function hashOf(root) {
    var ids = navOf(root).stack.map(function (level) { return level.id; });
    return ids.every(Boolean) ? '#drill=' + ids.map(encodeURIComponent).join('/') : null;
  }

  function show(root, push) {
    var nav = navOf(root);
    var top = nav.stack[nav.stack.length - 1];
    closePanel(root);
    var state = H.ensureFigure(root);
    var stage = mainStage(root);
    stage.classList.toggle('light-only', !top.figure.classList.contains('has-dark'));
    if (nav.stack.length === 1) {
      if (nav.drilled) H.setStage(state, themesOf(root, false));
      nav.drilled = false;
      stage.classList.remove('light-only');
    } else {
      nav.drilled = true;
      H.setStage(state, cloneThemes(top.figure));
    }
    swapLegend(root, nav, top);
    renderCrumbs(root);
    markDrillable(root);
    if (push) {
      var hash = hashOf(root);
      if (hash) history.pushState(null, '', hash);
    }
    document.dispatchEvent(new CustomEvent('html-docs-level', { detail: { root: root } }));
    if (top.view) restoreView(root, top.view);
  }

  // A level remembers its panel, step, pan and zoom when the reader drills deeper, and gets them back on return.
  function snapshot(root) {
    var panel = panelOf(root);
    var state = H.stateOf(root);
    var instance = state && state.instance;
    return {
      panel: panel && !panel.hidden && panel.entry ? { entry: panel.entry, tab: panel.tab || 0 } : null,
      step: H.stepOf ? H.stepOf(root) : -1,
      zoom: instance ? instance.getZoom() : null,
      pan: instance ? instance.getPan() : null,
    };
  }

  function restoreView(root, view) {
    if (view.panel) openPanel(root, view.panel.entry, view.panel.tab);
    if (view.step >= 0) document.dispatchEvent(new CustomEvent('html-docs-step', { detail: { root: root, step: view.step + 1 } }));
    var state = H.stateOf(root);
    if (state && state.instance && view.zoom !== null) {
      state.instance.zoom(view.zoom);
      state.instance.pan(view.pan);
    }
  }

  // The legend under the stage describes the diagram on stage.
  function swapLegend(root, nav, top) {
    var current = root.querySelector(':scope > .diagram-legend');
    if (!('rootLegend' in nav)) nav.rootLegend = current;
    var wanted = nav.stack.length === 1 ? nav.rootLegend : top.figure.querySelector(':scope > .diagram-legend');
    if (wanted && wanted !== current && nav.stack.length > 1) wanted = wanted.cloneNode(true);
    if (current === wanted) return;
    if (current) current.remove();
    if (wanted) root.querySelector(':scope > script.drill-data').before(wanted);
  }

  function navigate(root, id) {
    var target = byId[id];
    if (!target) return;
    var stack = navOf(root).stack;
    stack[stack.length - 1].view = snapshot(root);
    stack.push({ id: id, figure: target });
    show(root, true);
  }

  function popTo(root, depth, push) {
    var nav = navOf(root);
    if (depth < 0 || depth >= nav.stack.length - (push ? 1 : 0)) return;
    nav.stack.length = depth + 1;
    show(root, push);
  }

  // Panel

  function button(text, action, label) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = text;
    b.setAttribute('data-action', action);
    if (label) b.setAttribute('aria-label', label);
    return b;
  }

  function panelOf(root) {
    return root.querySelector(':scope > .diagram-body > .drill-panel');
  }

  function dropPanelStage(panel) {
    if (panel.stageState) H.detachStage(panel.stageState);
    panel.stageState = null;
  }

  function overlaysStage(root) {
    var panel = panelOf(root);
    return !!panel && getComputedStyle(panel).position === 'absolute';
  }

  function relayoutOf(root) {
    var state = H.stateOf(root);
    if (state) H.relayout(state);
  }

  function closePanel(root) {
    var panel = panelOf(root);
    if (!panel || panel.hidden) return;
    dropPanelStage(panel);
    panel.hidden = true;
    panel.replaceChildren();
    panel.entry = null;
    root.classList.remove('has-panel');
    openPanels = openPanels.filter(function (r) { return r !== root; });
    if (!overlaysStage(root)) relayoutOf(root);
  }

  function showTab(root, panel, content, tabs, tab, index) {
    panel.tab = index;
    tabs.forEach(function (t, i) { t.setAttribute('aria-selected', String(i === index)); });
    dropPanelStage(panel);
    content.replaceChildren();
    if (tab.diagram) {
      var source = byId[tab.diagram];
      if (!source) return;
      var wrapper = document.createElement('div');
      wrapper.className = 'panel-diagram';
      var bar = document.createElement('div');
      bar.className = 'panel-diagram-bar';
      if (mainStage(root)) {
        var expand = button(labels(root).expand, 'expand');
        expand.addEventListener('click', function () { navigate(root, tab.diagram); });
        bar.append(expand);
      }
      var stage = document.createElement('div');
      stage.className = 'diagram-stage panel-stage' + (source.classList.contains('has-dark') ? '' : ' light-only');
      stage.append.apply(stage, cloneThemes(source));
      wrapper.append(bar, stage);
      content.append(wrapper);
      panel.stageState = H.attachStage(wrapper, stage);
    } else {
      content.innerHTML = tab.html || '';
    }
  }

  function openPanel(root, entry, tabIndex) {
    var panel = panelOf(root);
    if (!panel) return;
    closePanel(root);
    panel.entry = entry;
    var text = labels(root);
    var head = document.createElement('div');
    head.className = 'panel-head';
    var title = document.createElement('span');
    title.className = 'panel-title';
    title.textContent = entry.title || '';
    var close = button('×', 'panel-close', text.close);
    close.addEventListener('click', function () { closePanel(root); });
    head.append(title, close);
    panel.append(head);
    if (entry.hint) {
      var hint = document.createElement('p');
      hint.className = 'panel-hint';
      hint.textContent = entry.hint;
      panel.append(hint);
    }
    if (entry.open || entry.href) {
      var open = button(text.open, 'open');
      open.className = 'panel-open';
      open.addEventListener('click', function () {
        if (entry.href) location.href = entry.href;
        else navigate(root, entry.open);
      });
      panel.append(open);
    }
    var entries = entry.tabs || [];
    if (entries.length) {
      var list = document.createElement('div');
      list.className = 'panel-tabs';
      list.setAttribute('role', 'tablist');
      var content = document.createElement('div');
      content.className = 'panel-content';
      content.setAttribute('role', 'tabpanel');
      var tabs = entries.map(function (tab, i) {
        var t = document.createElement('button');
        t.type = 'button';
        t.setAttribute('role', 'tab');
        t.textContent = tab.title;
        t.addEventListener('click', function () { showTab(root, panel, content, tabs, tab, i); });
        list.append(t);
        return t;
      });
      panel.append(list, content);
      panel.hidden = false;
      var first = tabIndex > 0 && tabIndex < entries.length ? tabIndex : 0;
      showTab(root, panel, content, tabs, entries[first], first);
    }
    panel.hidden = false;
    root.classList.add('has-panel');
    openPanels.push(root);
    if (!overlaysStage(root)) relayoutOf(root);
  }

  // Clicks and hints on the main stage

  function targetOf(root, event) {
    var stage = mainStage(root);
    var el = event.target.closest && event.target.closest('[data-node], [data-edge], [data-message]');
    if (!el || !stage.contains(el)) return null;
    var data = currentLevel(root).data;
    if (el.hasAttribute('data-message')) return { el: el, entry: data.messages[el.getAttribute('data-message')], title: el.textContent.trim() };
    if (el.hasAttribute('data-edge')) return { el: el, entry: data.edges[el.getAttribute('data-edge')], title: edgeTitle(stage, data, el.getAttribute('data-edge')) };
    return { el: el, entry: data.nodes[el.getAttribute('data-node')], title: el.textContent.trim() || el.getAttribute('data-node') };
  }

  // "Воркер холдера → Server": node labels as drawn, the key when a label is missing.
  function edgeTitle(stage, data, key) {
    var edge = (data.model.edges || []).filter(function (e) { return e.key === key; })[0];
    if (!edge) return key.replace('->', ' → ');
    var label = function (id) {
      var el = stage.querySelector(attrSelector('data-node', id));
      var text = el && el.textContent.replace(/\s+/g, ' ').trim();
      return text || id;
    };
    return label(edge.from) + ' → ' + label(edge.to);
  }

  function activate(root, entry, title) {
    if (entry.href && !(entry.tabs && entry.tabs.length)) {
      location.href = entry.href;
      return;
    }
    if (entry.tabs && entry.tabs.length) openPanel(root, { title: title, hint: entry.hint, tabs: entry.tabs, open: entry.open, href: entry.href });
    else if (entry.open) navigate(root, entry.open);
  }

  var hintBox = document.createElement('div');
  hintBox.className = 'drill-hint';
  hintBox.hidden = true;
  document.body.append(hintBox);

  function placeHint(event) {
    hintBox.style.left = event.clientX + 14 + 'px';
    hintBox.style.top = event.clientY + 14 + 'px';
  }

  function initRoot(root) {
    var stage = mainStage(root);
    var down = null;
    var tapUntil = 0;
    var act = function (event) {
      if (down && Math.hypot(event.clientX - down.x, event.clientY - down.y) >= DRAG) return;
      var target = targetOf(root, event);
      if (!target || !target.entry) return;
      if (H.shouldIgnoreClick && H.shouldIgnoreClick(target.el, event)) return;
      activate(root, target.entry, target.title);
    };
    stage.addEventListener('pointerdown', function (event) { down = { x: event.clientX, y: event.clientY }; });
    // svg-pan-zoom swallows the click a touch would synthesize, so a short touch is the tap.
    stage.addEventListener('pointerup', function (event) {
      if (event.pointerType !== 'touch') return;
      tapUntil = Date.now() + 600;
      act(event);
    });
    stage.addEventListener('click', function (event) {
      if (Date.now() < tapUntil) return;
      act(event);
    });
    stage.addEventListener('pointerover', function (event) {
      var target = targetOf(root, event);
      if (!target || !target.entry || !target.entry.hint) return;
      hintBox.textContent = target.entry.hint;
      hintBox.hidden = false;
      placeHint(event);
    });
    stage.addEventListener('pointermove', function (event) { if (!hintBox.hidden) placeHint(event); });
    stage.addEventListener('pointerout', function (event) {
      var target = targetOf(root, event);
      if (target && event.relatedTarget && target.el.contains(event.relatedTarget)) return;
      hintBox.hidden = true;
    });
    markDrillable(root);
  }

  var roots = [];
  document.querySelectorAll('figure.diagram').forEach(function (figure) {
    if (!mainStage(figure)) return;
    roots.push(figure);
    initRoot(figure);
  });

  // Hash

  function resetAll(except) {
    roots.forEach(function (root) {
      if (root !== except && navOf(root).stack.length > 1) popTo(root, 0, false);
    });
  }

  function applyHash(onLoad) {
    var match = /^#drill=([^&]*)(?:&step=(\d+))?$/.exec(location.hash);
    if (!match) {
      if (!onLoad && (location.hash === '' || location.hash === '#')) resetAll(null);
      return;
    }
    var ids = [];
    match[1].split('/').some(function (part) {
      try {
        ids.push(decodeURIComponent(part));
        return false;
      } catch (error) {
        return true;
      }
    });
    var root = byId[ids[0]];
    if (!root) return;
    if (root.hidden) {
      root.hidden = false;
      root.setAttribute('data-drill-root', '');
    }
    resetAll(root);
    var nav = navOf(root);
    var stack = [nav.stack[0]];
    for (var i = 1; i < ids.length && byId[ids[i]]; i++) {
      var kept = nav.stack[i];
      stack.push(kept && kept.id === ids[i] && stack.length === i ? kept : { id: ids[i], figure: byId[ids[i]] });
    }
    var same = stack.length === nav.stack.length && stack.every(function (l, j) { return l.id === nav.stack[j].id; });
    if (!same || onLoad) {
      nav.stack = stack;
      show(root, false);
    }
    H.pendingStep = match[2] ? { root: root, step: Number(match[2]) } : null;
    if (!onLoad) document.dispatchEvent(new CustomEvent('html-docs-step', { detail: { root: root, step: match[2] ? Number(match[2]) : 0 } }));
    if (onLoad) root.scrollIntoView({ block: 'center' });
  }

  window.addEventListener('popstate', function () { applyHash(false); });
  window.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape' || !openPanels.length) return;
    closePanel(openPanels[openPanels.length - 1]);
    event.stopPropagation();
  }, true);

  H.openPanel = openPanel;
  H.closePanel = closePanel;
  H.currentLevel = currentLevel;
  H.mainStage = mainStage;
  H.dataOf = dataOf;
  H.hashOf = hashOf;
  applyHash(true);
})();
