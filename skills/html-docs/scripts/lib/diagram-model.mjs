import { KINDS, IDEA } from './kinds.mjs';

// Runs inside the Playwright page next to mermaid.min.js: reads the parsed diagram and stamps the rendered SVG.
function install(kinds) {
  var KIND_SET = new Set(kinds);

  function typeOf(type) {
    if (/^flowchart|^graph/.test(type)) return 'flowchart';
    if (type === 'swimlane') return 'swimlane';
    if (type === 'sequence') return 'sequence';
    if (type === 'c4') return 'c4';
    if (type === 'er') return 'er';
    if (/^state/.test(type)) return 'state';
    return 'other';
  }

  function keyed(pairs) {
    var seen = new Map();
    return pairs.map(function (p) {
      var base = p.from + '->' + p.to;
      var n = (seen.get(base) || 0) + 1;
      seen.set(base, n);
      return Object.assign({ key: n === 1 ? base : base + '#' + n }, p);
    });
  }

  function stampAll(svg, selector, attr, value) {
    svg.querySelectorAll(selector).forEach(function (el) { el.setAttribute(attr, value); });
  }

  function byId(svg, id) {
    return '[id="' + CSS.escape(id).replace(/"/g, '\\"') + '"]';
  }

  // ER and state connectors carry the edge id in data-id; their DOM id is prefixed with the SVG id.
  function stampEdge(svg, e) {
    stampAll(svg, '[data-id="' + e.id + '"], ' + byId(svg, svg.id + '-' + e.id), 'data-edge', e.key);
  }

  function kindsOf(classes) {
    return (classes || []).filter(function (c) { return KIND_SET.has(c); });
  }

  function flowchart(db, svg, type) {
    var vertices = db.getVertices();
    var nodes = [];
    db.getData().nodes.forEach(function (n) {
      if (n.isGroup) return;
      var v = vertices.get(n.id);
      var classes = ((v && v.classes) || []).slice();
      var kinds = kindsOf(classes);
      nodes.push({ key: n.id, kinds: kinds, classes: classes });
      stampAll(svg, byId(svg, svg.id + '-' + n.domId), 'data-node', n.id);
      if (kinds.length) stampAll(svg, byId(svg, svg.id + '-' + n.domId), 'data-kind', kinds.join(' '));
    });
    var edges = keyed(db.getEdges().map(function (e) {
      return { from: e.start, to: e.end, style: e.stroke === 'dotted' ? 'dotted' : e.stroke === 'thick' ? 'thick' : 'solid', id: e.id, label: String(e.text || '') };
    }));
    edges.forEach(function (e) { stampAll(svg, '[data-id="' + e.id + '"]', 'data-edge', e.key); });
    return {
      type: type,
      nodes: nodes,
      edges: edges.map(function (e) { return { key: e.key, from: e.from, to: e.to, style: e.style, label: e.label }; }),
      messages: [],
      definedClasses: Array.from(db.getClasses().keys()),
    };
  }

  function sequence(db, svg) {
    var actors = db.getActorKeys ? db.getActorKeys() : Array.from(db.getActors().keys());
    actors.forEach(function (name) {
      svg.querySelectorAll('[data-id]').forEach(function (el) {
        if (el.getAttribute('data-id') === name && !/^messageLine/.test(el.getAttribute('class') || '')) el.setAttribute('data-node', name);
      });
    });
    var note = db.LINETYPE ? db.LINETYPE.NOTE : 2;
    var messages = db.getMessages()
      .filter(function (m) { return m.from && m.to && m.type !== note && m.placement == null; })
      .map(function (m, i) { return { n: i + 1, from: m.from, to: m.to }; });
    var lines = Array.from(svg.querySelectorAll('[class^="messageLine"]')).sort(function (a, b) {
      return Number(String(a.getAttribute('data-id')).slice(1)) - Number(String(b.getAttribute('data-id')).slice(1));
    });
    var texts = svg.querySelectorAll('.messageText');
    messages.forEach(function (m, i) {
      if (lines[i]) lines[i].setAttribute('data-message', String(m.n));
      if (texts[i]) texts[i].setAttribute('data-message', String(m.n));
    });
    return { type: 'sequence', nodes: actors.map(function (a) { return { key: a, kinds: [], classes: [] }; }), edges: [], messages: messages, definedClasses: [] };
  }

  function c4Kind(shape) {
    if (shape === 'person' || shape === 'external_person') return 'actor';
    if (/_ext$|^external_/.test(shape)) return 'external';
    if (/_db$/.test(shape)) return 'store';
    if (/_queue$/.test(shape)) return 'queue';
    if (/^component/.test(shape)) return 'component';
    return 'service';
  }

  function c4(db, svg) {
    var nodes = db.getC4ShapeArray().map(function (s) {
      var kind = c4Kind(s.typeC4Shape.text);
      stampAll(svg, byId(svg, svg.id + '-' + s.alias), 'data-node', s.alias);
      stampAll(svg, byId(svg, svg.id + '-' + s.alias), 'data-kind', kind);
      return { key: s.alias, kinds: [kind], classes: [] };
    });
    var edges = keyed(db.getRels().map(function (r) {
      var text = [r.label && r.label.text, r.techn && r.techn.text].filter(Boolean).join(' ');
      return { from: r.from, to: r.to, style: 'solid', label: text };
    }));
    var connectors = Array.from(svg.querySelectorAll('line[marker-end], path[marker-end]'));
    connectors.forEach(function (line, i) {
      var edge = edges[i];
      if (!edge) return;
      var group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      group.setAttribute('data-edge', edge.key);
      line.parentNode.insertBefore(group, line);
      var next = line;
      do {
        var after = next.nextElementSibling;
        group.appendChild(next);
        next = after;
      } while (next && next.tagName.toLowerCase() === 'text');
    });
    return { type: 'c4', nodes: nodes, edges: edges, messages: [], definedClasses: [] };
  }

  function er(db, svg) {
    var names = new Map();
    var nodes = [];
    db.getEntities().forEach(function (entity, name) {
      names.set(entity.id, name);
      nodes.push({ key: name, kinds: [], classes: [] });
      stampAll(svg, byId(svg, svg.id + '-' + entity.id), 'data-node', name);
    });
    var data = db.getData();
    var edges = keyed(data.edges.map(function (e) { return { from: names.get(e.start), to: names.get(e.end), style: 'solid', id: e.id }; }));
    edges.forEach(function (e) { stampEdge(svg, e); });
    return { type: 'er', nodes: nodes, edges: edges.map(function (e) { return { key: e.key, from: e.from, to: e.to, style: e.style }; }), messages: [], definedClasses: [] };
  }

  function state(db, svg) {
    var data = db.getData();
    var nodes = [];
    data.nodes.forEach(function (n) {
      if (n.isGroup && !n.domId) return;
      if (n.shape === 'stateStart' || n.shape === 'stateEnd' || /^root_(start|end)$/.test(n.id)) return;
      nodes.push({ key: n.id, kinds: [], classes: [] });
      stampAll(svg, byId(svg, svg.id + '-' + n.domId), 'data-node', n.id);
    });
    var edges = keyed(data.edges.map(function (e) { return { from: e.start, to: e.end, style: 'solid', id: e.id }; }));
    edges.forEach(function (e) { stampEdge(svg, e); });
    return { type: 'state', nodes: nodes, edges: edges.map(function (e) { return { key: e.key, from: e.from, to: e.to, style: e.style }; }), messages: [], definedClasses: [] };
  }

  window.__htmlDocsModel = async function (source, svg) {
    var diagram = await window.mermaid.mermaidAPI.getDiagramFromText(source);
    var type = typeOf(diagram.type);
    var db = diagram.db;
    if (type === 'flowchart' || type === 'swimlane') return flowchart(db, svg, type);
    if (type === 'sequence') return sequence(db, svg);
    if (type === 'c4') return c4(db, svg);
    if (type === 'er') return er(db, svg);
    if (type === 'state') return state(db, svg);
    return { type: 'other', nodes: [], edges: [], messages: [], definedClasses: [] };
  };
}

export const MODEL_SCRIPT = `(${install.toString()})(${JSON.stringify([...KINDS, IDEA])});`;
