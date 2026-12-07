// html-docs relations: hover highlight of neighbours, wide hit areas for edges, step-by-step scenarios.
(function () {
  'use strict';
  var H = window.htmlDocs;
  if (!H || !H.currentLevel) return;

  var STEP_LABEL = { ru: function (i, n) { return 'шаг ' + i + ' из ' + n; }, en: function (i, n) { return 'step ' + i + ' of ' + n; } };
  var TARGETS = '[data-node], [data-edge], [data-message]';
  var steps = new Map();
  var lastTouch = { root: null, key: null, touch: false };

  function attr(name, value) {
    return '[' + name + '="' + String(value).replace(/["\\]/g, '\\$&') + '"]';
  }

  // Thin edges are hard to point at: a transparent wide copy of each connector takes the pointer.
  function addHitAreas(svg) {
    if (!svg || svg.hasAttribute('data-hits')) return;
    svg.setAttribute('data-hits', '');
    svg.querySelectorAll('path[data-edge], line[data-message], path[data-message], [data-edge] > line, [data-edge] > path').forEach(function (line) {
      if (line.classList.contains('edge-hit')) return;
      var key = line.getAttribute('data-edge') || line.parentNode.getAttribute('data-edge');
      var message = line.getAttribute('data-message');
      var hit = line.cloneNode(false);
      hit.removeAttribute('id');
      hit.removeAttribute('marker-end');
      hit.removeAttribute('marker-start');
      hit.removeAttribute('style');
      hit.setAttribute('class', 'edge-hit');
      if (key) hit.setAttribute('data-edge', key);
      if (message) hit.setAttribute('data-message', message);
      line.parentNode.insertBefore(hit, line.nextSibling);
    });
  }

  function rootOf(el) {
    var figure = el.closest('figure.diagram');
    return figure && H.mainStage(figure) && H.mainStage(figure).contains(el) ? figure : null;
  }

  function clear(root) {
    H.mainStage(root).querySelectorAll('.is-lit, .is-dimmed').forEach(function (el) { el.classList.remove('is-lit', 'is-dimmed'); });
  }

  function paint(root, lit) {
    H.mainStage(root).querySelectorAll(TARGETS).forEach(function (el) {
      var on = lit(el);
      el.classList.toggle('is-lit', on);
      el.classList.toggle('is-dimmed', !on);
    });
  }

  function neighbours(model, key) {
    var nodes = { };
    var edges = {};
    var messages = {};
    nodes[key] = true;
    model.edges.forEach(function (e) {
      if (e.from === key || e.to === key) {
        edges[e.key] = true;
        nodes[e.from] = true;
        nodes[e.to] = true;
      }
    });
    model.messages.forEach(function (m) {
      if (m.from === key || m.to === key) {
        messages[m.n] = true;
        nodes[m.from] = true;
        nodes[m.to] = true;
      }
    });
    return { nodes: nodes, edges: edges, messages: messages };
  }

  function litBy(set) {
    return function (el) {
      if (el.hasAttribute('data-node')) return Boolean(set.nodes[el.getAttribute('data-node')]);
      if (el.hasAttribute('data-edge')) return Boolean(set.edges[el.getAttribute('data-edge')]);
      return Boolean(set.messages[el.getAttribute('data-message')]);
    };
  }

  function lightNode(root, key) {
    paint(root, litBy(neighbours(H.currentLevel(root).data.model, key)));
  }

  // Steps

  function stepsOf(root) {
    return H.currentLevel(root).data.steps || [];
  }

  function controls(root) {
    var bar = root.querySelector(':scope > .diagram-toolbar');
    var box = bar.querySelector('.step-controls');
    if (!box) {
      box = document.createElement('span');
      box.className = 'step-controls';
      box.innerHTML = '<button type="button" data-action="step-prev">◀</button><span class="step-label"></span><button type="button" data-action="step-next">▶</button>';
      bar.insertBefore(box, bar.querySelector('button[data-action]'));
    }
    var text = root.querySelector(':scope > .step-text');
    if (!text) {
      text = document.createElement('p');
      text.className = 'step-text';
      text.hidden = true;
      root.querySelector(':scope > .diagram-body').after(text);
    }
    return { box: box, label: box.querySelector('.step-label'), text: text };
  }

  function writeHash(root, index) {
    var hash = H.hashOf(root);
    if (hash) history.replaceState(null, '', index >= 0 ? hash + '&step=' + (index + 1) : hash);
  }

  function renderStep(root) {
    var list = stepsOf(root);
    var index = steps.has(root) ? steps.get(root) : -1;
    var ui = controls(root);
    ui.box.hidden = !list.length;
    var lang = H.currentLevel(root).data.lang;
    var label = STEP_LABEL[lang] || STEP_LABEL.ru;
    ui.label.textContent = index >= 0 ? label(index + 1, list.length) : list.length ? label(0, list.length).replace(/^\S+ 0/, '').trim() : '';
    if (index < 0) {
      ui.text.hidden = true;
      clear(root);
      return;
    }
    var step = list[index];
    var isSequence = H.currentLevel(root).data.model.type === 'sequence';
    var set = { nodes: {}, edges: {}, messages: {} };
    var byNumber = {};
    H.currentLevel(root).data.model.messages.forEach(function (m) { byNumber[m.n] = m; });
    step.show.forEach(function (item) {
      if (isSequence) {
        set.messages[item] = true;
        if (byNumber[item]) {
          set.nodes[byNumber[item].from] = true;
          set.nodes[byNumber[item].to] = true;
        }
      } else {
        set.nodes[item] = true;
        set.edges[item] = true;
      }
    });
    paint(root, litBy(set));
    ui.text.textContent = step.text;
    ui.text.hidden = !step.text;
  }

  function goStep(root, index, hash) {
    var list = stepsOf(root);
    if (!list.length) return;
    if (index < -1) index = -1;
    if (index >= list.length) index = list.length - 1;
    steps.set(root, index);
    renderStep(root);
    if (hash !== false) writeHash(root, index);
  }

  function stepping(root) {
    return steps.has(root) && steps.get(root) >= 0;
  }

  // Events

  document.querySelectorAll('figure.diagram').forEach(function (root) {
    var stage = H.mainStage(root);
    if (!stage) return;
    stage.addEventListener('pointerover', function (event) {
      if (stepping(root) || lastTouch.touch) return;
      var el = event.target.closest('[data-node]');
      if (el && stage.contains(el)) lightNode(root, el.getAttribute('data-node'));
    });
    stage.addEventListener('pointerout', function (event) {
      if (stepping(root) || lastTouch.touch) return;
      var from = event.target.closest('[data-node]');
      var to = event.relatedTarget && event.relatedTarget.closest && event.relatedTarget.closest('[data-node]');
      if (from && from !== to) clear(root);
    });
    stage.addEventListener('pointerdown', function (event) { lastTouch.touch = event.pointerType === 'touch'; });
    root.querySelector(':scope > .diagram-toolbar').addEventListener('click', function (event) {
      var button = event.target.closest('button[data-action]');
      if (!button) return;
      var action = button.getAttribute('data-action');
      var current = steps.has(root) ? steps.get(root) : -1;
      if (action === 'step-next') goStep(root, current + 1);
      if (action === 'step-prev') goStep(root, Math.max(current - 1, 0));
    });
    if (stepsOf(root).length) renderStep(root);
  });

  // On touch the first tap lights a node; the second tap on the same node acts on it.
  H.stepOf = function (root) { return steps.has(root) ? steps.get(root) : -1; };

  H.shouldIgnoreClick = function (el, event) {
    if (!lastTouch.touch || !el.hasAttribute('data-node')) return false;
    var root = rootOf(el);
    var key = el.getAttribute('data-node');
    if (lastTouch.root === root && lastTouch.key === key) return false;
    lastTouch.root = root;
    lastTouch.key = key;
    lightNode(root, key);
    return true;
  };

  H.onMount(function (state, svg) {
    addHitAreas(svg);
    if (state.detached) return;
    var root = state.figure;
    var other = root.querySelector(':scope > .diagram-body > .diagram-stage');
    if (other) other.querySelectorAll(':scope > div > svg').forEach(addHitAreas);
  });
  H.figures.forEach(function (state) {
    state.stage.querySelectorAll(':scope > div > svg').forEach(addHitAreas);
  });

  document.addEventListener('html-docs-level', function (event) {
    var root = event.detail.root;
    steps.delete(root);
    lastTouch.key = null;
    H.mainStage(root).querySelectorAll(':scope > div > svg').forEach(addHitAreas);
    renderStep(root);
  });

  // Back and forward: the hash names the step to show; 0 leaves step mode.
  document.addEventListener('html-docs-step', function (event) {
    var root = event.detail.root;
    var step = event.detail.step;
    if (step > stepsOf(root).length) return;
    goStep(root, step - 1, false);
  });

  document.addEventListener('keydown', function (event) {
    var active = null;
    steps.forEach(function (index, root) { if (index >= 0) active = root; });
    if (!active) return;
    if (event.key === 'Escape') {
      goStep(active, -1);
    } else if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      if (!active.classList.contains('is-fullscreen') && !active.contains(document.activeElement)) return;
      event.preventDefault();
      goStep(active, steps.get(active) + (event.key === 'ArrowRight' ? 1 : -1));
    }
  });

  if (H.pendingStep && H.pendingStep.step <= stepsOf(H.pendingStep.root).length) goStep(H.pendingStep.root, H.pendingStep.step - 1, false);
  H.ready = true;
})();
