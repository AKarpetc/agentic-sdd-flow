(function () {
  'use strict';

  var narrowQuery = window.matchMedia('(max-width: 899px)');
  var figures = [];
  var mountHooks = [];

  function isDark() {
    return document.documentElement.getAttribute('data-theme') === 'dark';
  }

  function visibleSvg(stage) {
    var themed = stage.querySelector(isDark() ? ':scope > .theme-dark svg' : ':scope > .theme-light svg');
    return themed || stage.querySelector(':scope > .theme-light svg');
  }

  function setStageHeight(state) {
    var box = (state.svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
    var stage = state.stage;
    if (box.length !== 4 || !(box[2] > 0) || !(box[3] > 0)) return;
    var natural = Math.min(box[3], (stage.clientWidth * box[3]) / box[2]);
    stage.style.height = Math.round(Math.min(window.innerHeight * 0.7, natural)) + 'px';
  }

  function refit(state) {
    if (!state.instance) return;
    state.instance.resize();
    state.instance.fit();
    state.instance.center();
  }

  function mount(state) {
    if (state.instance) state.instance.destroy();
    state.svg = visibleSvg(state.stage);
    setStageHeight(state);
    state.instance = svgPanZoom(state.svg, {
      controlIconsEnabled: false,
      dblClickZoomEnabled: false,
      mouseWheelZoomEnabled: false,
      fit: true,
      center: true,
      minZoom: 0.1,
      maxZoom: 40,
    });

    mountHooks.forEach(function (fn) { fn(state, state.svg); });
  }

  function toggleFullscreen(state, on) {
    state.figure.classList.toggle('is-fullscreen', on);
    document.body.classList.toggle('has-fullscreen', figures.some(function (s) {
      return s.figure.classList.contains('is-fullscreen');
    }));
    if (!on) setStageHeight(state);
    refit(state);
  }

  // Kind colours live in page CSS variables; a saved SVG gets them resolved for the current theme.
  function withKindCss(markup) {
    var source = document.getElementById('kind-css');
    if (!source || markup.indexOf('data-kind=') < 0) return markup;
    var styles = getComputedStyle(document.documentElement);
    var css = source.textContent.replace(/\.diagram-stage svg /g, '').replace(/var\((--kind-[\w-]+)\)/g, function (_, name) {
      return styles.getPropertyValue(name).trim();
    });
    var open = markup.indexOf('>') + 1;
    return markup.slice(0, open) + '<style>' + css.replace(/&/g, '&amp;').replace(/</g, '&lt;') + '</style>' + markup.slice(open);
  }

  function download(state) {
    var blob = new Blob([withKindCss(state.sources.get(state.svg))], { type: 'image/svg+xml' });
    var url = URL.createObjectURL(blob);
    var link = document.createElement('a');
    link.href = url;
    link.download = state.figure.getAttribute('data-download') || 'diagram.svg';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 0);
  }

  // Serialize before svg-pan-zoom adds its transform; XML keeps foreignObject labels well-formed.
  function readSources(state) {
    state.sources = new Map();
    state.stage.querySelectorAll(':scope > div > svg').forEach(function (svg) {
      var copy = svg.cloneNode(true);
      copy.querySelectorAll('.edge-hit').forEach(function (el) { el.remove(); });
      copy.removeAttribute('data-hits');
      state.sources.set(svg, new XMLSerializer().serializeToString(copy));
    });
  }

  // The theme containers of a figure as built, before pan-zoom or highlight touch them.
  var pristine = new WeakMap();
  function pristineOf(figure) {
    if (!pristine.has(figure)) {
      var stage = figure.querySelector(':scope > .diagram-body > .diagram-stage');
      pristine.set(figure, stage ? Array.prototype.map.call(stage.children, function (c) {
        return { className: c.className, html: c.innerHTML };
      }) : []);
    }
    return pristine.get(figure);
  }

  function relayout(state) {
    if (!state.figure.classList.contains('is-fullscreen')) setStageHeight(state);
    refit(state);
  }

  function setStage(state, nodes) {
    state.stage.replaceChildren.apply(state.stage, nodes);
    readSources(state);
    mount(state);
  }

  // A stage outside a figure toolbar (a diagram inside the drill panel): pan-zoom and theme remounts only.
  function attachStage(wrapper, stage) {
    var state = { figure: wrapper, stage: stage, sources: new Map(), detached: true };
    readSources(state);
    mount(state);
    figures.push(state);
    return state;
  }

  function detachStage(state) {
    if (state.instance) state.instance.destroy();
    var i = figures.indexOf(state);
    if (i >= 0) figures.splice(i, 1);
  }

  function stateOf(figure) {
    for (var i = 0; i < figures.length; i++) if (figures[i].figure === figure) return figures[i];
    return null;
  }

  function ensureFigure(figure) {
    return stateOf(figure) || initFigure(figure);
  }

  function initFigure(figure) {
    pristineOf(figure);
    var state = { figure: figure, stage: figure.querySelector('.diagram-stage') };
    readSources(state);
    var actions = {
      'zoom-in': function () { state.instance.zoomIn(); },
      'zoom-out': function () { state.instance.zoomOut(); },
      reset: function () { refit(state); },
      fullscreen: function () { toggleFullscreen(state, !figure.classList.contains('is-fullscreen')); },
      download: function () { download(state); },
    };
    figure.querySelector(':scope > .diagram-toolbar').addEventListener('click', function (event) {
      var button = event.target.closest('button[data-action]');
      if (button && actions[button.getAttribute('data-action')]) actions[button.getAttribute('data-action')]();
    });
    state.stage.addEventListener('dblclick', function () { refit(state); });
    // Inline, a plain wheel scrolls the page; Ctrl/⌘ + wheel (and trackpad pinch) zooms. Fullscreen zooms on any wheel.
    state.stage.addEventListener('wheel', function (event) {
      if (!figure.classList.contains('is-fullscreen') && !event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      var rect = state.svg.getBoundingClientRect();
      var point = { x: event.clientX - rect.left, y: event.clientY - rect.top };
      state.instance.zoomAtPointBy(Math.exp(-event.deltaY * 0.002), point);
    }, { passive: false });
    mount(state);
    figures.push(state);
    return state;
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  var charts = [];

  function applyChartTheme() {
    if (typeof Chart === 'undefined') return;
    // Grid colours go on the scale defaults: changing Chart.defaults.borderColor switches off the default palette.
    Chart.defaults.color = cssVar('--muted');
    Chart.defaults.scale.grid.color = cssVar('--border');
    Chart.defaults.scale.border.color = cssVar('--border');
    charts.forEach(function (chart) { chart.update(); });
  }

  // A chart with drill points gets the same side panel as a diagram.
  function chartPanel(figure, canvas) {
    var body = document.createElement('div');
    body.className = 'diagram-body chart-body';
    var holder = document.createElement('div');
    holder.className = 'chart-canvas';
    canvas.replaceWith(body);
    holder.append(canvas);
    var panel = document.createElement('aside');
    panel.className = 'drill-panel';
    panel.hidden = true;
    body.append(holder, panel);
  }

  function pointKey(chart, element) {
    var label = String(chart.data.labels[element.index]);
    var dataset = chart.data.datasets[element.datasetIndex];
    return { label: label, full: (dataset && dataset.label ? dataset.label + '/' : '') + label };
  }

  function initChart(figure) {
    var canvas = figure.querySelector('canvas');
    var config = figure.querySelector('script[type="application/json"]');
    var drillScript = figure.querySelector('script.chart-drill');
    try {
      var settings = JSON.parse(config.textContent);
      var plugins = (settings.options && settings.options.plugins) || {};
      if (plugins.datalabels && typeof ChartDataLabels !== 'undefined') settings.plugins = [ChartDataLabels];
      if (drillScript) {
        var points = JSON.parse(drillScript.textContent).points || {};
        chartPanel(figure, canvas);
        settings.options = settings.options || {};
        settings.options.onClick = function (event, elements, chart) {
          if (!elements.length || !window.htmlDocs.openPanel) return;
          var key = pointKey(chart, elements[0]);
          var entry = points[key.full] || points[key.label];
          if (entry) window.htmlDocs.openPanel(figure, { title: key.label, hint: entry.hint, tabs: entry.tabs, open: entry.open, href: entry.href });
        };
      }
      var chart = new Chart(canvas, settings);
      charts.push(chart);
      if (plugins.zoom && chart.resetZoom) {
        var reset = document.createElement('button');
        reset.type = 'button';
        reset.className = 'chart-reset';
        reset.setAttribute('data-action', 'chart-reset');
        reset.setAttribute('aria-label', 'Reset zoom');
        reset.textContent = '⟲';
        reset.addEventListener('click', function () { chart.resetZoom(); });
        figure.prepend(reset);
      }
    } catch (error) {
      var box = document.createElement('div');
      box.className = 'render-error';
      var message = document.createElement('p');
      message.textContent = 'Chart: ' + error.message;
      var source = document.createElement('pre');
      source.textContent = config.textContent;
      box.append(message, source);
      figure.replaceWith(box);
    }
  }

  var menuButton = document.querySelector('.menu-button');

  function setDrawer(open) {
    var body = document.body;
    if (narrowQuery.matches) {
      body.classList.toggle('drawer-open', open);
    } else {
      body.classList.remove('drawer-open');
      body.classList.toggle('drawer-collapsed', !open);
      window.dispatchEvent(new Event('resize'));
    }
    if (menuButton) menuButton.setAttribute('aria-expanded', String(open));
  }

  function drawerIsOpen() {
    return narrowQuery.matches
      ? document.body.classList.contains('drawer-open')
      : !document.body.classList.contains('drawer-collapsed');
  }

  if (menuButton) {
    menuButton.addEventListener('click', function () { setDrawer(!drawerIsOpen()); });
    menuButton.setAttribute('aria-expanded', String(drawerIsOpen()));
  }
  var scrim = document.querySelector('.scrim');
  if (scrim) scrim.addEventListener('click', function () { setDrawer(false); });
  var drawer = document.querySelector('.drawer');
  if (drawer) {
    drawer.addEventListener('click', function (event) {
      if (narrowQuery.matches && event.target.closest('a')) setDrawer(false);
    });
  }

  // Marks the contents link of the last heading scrolled past the app bar.
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll('.toc a[href^="#"]'));
  var tocTargets = tocLinks.map(function (link) {
    return document.getElementById(decodeURIComponent(link.getAttribute('href').slice(1)));
  });
  var activeLink = null;

  function onScroll() {
    document.body.classList.toggle('is-scrolled', window.scrollY > 0);
    var offset = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--app-bar-height')) + 24;
    var current = null;
    tocTargets.forEach(function (target, i) {
      if (target && target.getBoundingClientRect().top <= offset) current = tocLinks[i];
    });
    var scrollHeight = document.documentElement.scrollHeight;
    var scrolls = scrollHeight > window.innerHeight + 2;
    if (scrolls && window.innerHeight + window.scrollY >= scrollHeight - 2 && tocLinks.length) {
      current = tocLinks[tocLinks.length - 1];
    }
    if (current === activeLink) return;
    if (activeLink) activeLink.classList.remove('active');
    if (current) current.classList.add('active');
    activeLink = current;
  }

  var scrollFrame = 0;
  window.addEventListener('scroll', function () {
    if (scrollFrame) return;
    scrollFrame = requestAnimationFrame(function () { scrollFrame = 0; onScroll(); });
  }, { passive: true });

  document.querySelectorAll('figure.diagram:not([hidden])').forEach(initFigure);
  applyChartTheme();
  if (typeof Chart !== 'undefined') document.querySelectorAll('figure.chart').forEach(initChart);
  onScroll();

  document.addEventListener('html-docs-theme', function () {
    figures.forEach(mount);
    applyChartTheme();
  });
  narrowQuery.addEventListener('change', function () {
    document.body.classList.remove('drawer-open', 'drawer-collapsed');
    if (menuButton) menuButton.setAttribute('aria-expanded', String(drawerIsOpen()));
  });

  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    if (narrowQuery.matches && drawerIsOpen()) setDrawer(false);
    figures.forEach(function (state) {
      if (state.figure.classList.contains('is-fullscreen')) toggleFullscreen(state, false);
    });
  });

  var resizeTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      figures.forEach(function (state) {
        if (!state.figure.classList.contains('is-fullscreen')) setStageHeight(state);
        refit(state);
      });
    }, 150);
  });

  window.htmlDocs = {
    figures: figures,
    stateOf: stateOf,
    pristineOf: pristineOf,
    ensureFigure: ensureFigure,
    setStage: setStage,
    attachStage: attachStage,
    detachStage: detachStage,
    relayout: relayout,
    isDark: isDark,
    onMount: function (fn) { mountHooks.push(fn); },
    ready: false,
  };
})();
