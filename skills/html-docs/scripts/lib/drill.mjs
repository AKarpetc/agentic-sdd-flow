import * as yaml from 'js-yaml';

const TAB_KINDS = ['markdown', 'code', 'json', 'table', 'diagram'];
const TOP_KEYS = new Set(['for', 'nodes', 'edges', 'messages', 'steps']);
const ENTRY_KEYS = new Set(['hint', 'open', 'tabs']);

const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const isRows = (v) => Array.isArray(v) && v.every(isObject);

function parseTab(raw, where, errors) {
  if (!isObject(raw)) {
    errors.push(`${where}: a tab must be a mapping`);
    return null;
  }
  const kinds = TAB_KINDS.filter((k) => k in raw).concat('rows' in raw ? ['rows'] : []);
  if (kinds.length !== 1) {
    errors.push(`${where}: a tab needs exactly one of ${TAB_KINDS.join(', ')}`);
    return null;
  }
  const title = raw.title == null ? '' : String(raw.title);
  if (kinds[0] === 'rows' || kinds[0] === 'table') {
    const value = kinds[0] === 'rows' ? { rows: raw.rows } : raw.table;
    if (typeof value === 'string') return { title, kind: 'table', value };
    if (isObject(value) && isRows(value.rows)) return { title, kind: 'table', value: { rows: value.rows } };
    errors.push(`${where}: table is a file path or { rows: [ {…} ] }`);
    return null;
  }
  const value = raw[kinds[0]];
  if (typeof value !== 'string') {
    errors.push(`${where}: ${kinds[0]} must be a string`);
    return null;
  }
  return { title, kind: kinds[0], value };
}

export function parseEntry(raw, where, errors) {
  const entry = { hint: null, open: null, tabs: [] };
  if (raw == null) return entry;
  if (!isObject(raw)) {
    errors.push(`${where} must be a mapping`);
    return entry;
  }
  for (const key of Object.keys(raw)) if (!ENTRY_KEYS.has(key)) errors.push(`${where}: unknown key "${key}"`);
  if (raw.hint != null) entry.hint = String(raw.hint);
  if (raw.open != null) entry.open = String(raw.open);
  if (raw.tabs != null) {
    if (!Array.isArray(raw.tabs)) errors.push(`${where}: tabs must be a list`);
    else entry.tabs = raw.tabs.map((t, i) => parseTab(t, `${where} tab ${i + 1}`, errors)).filter(Boolean);
  }
  return entry;
}

function parseEntries(raw, name, errors, keyOf = (k) => k) {
  const out = {};
  if (raw == null) return out;
  if (!isObject(raw)) {
    errors.push(`${name} must be a mapping`);
    return out;
  }
  for (const [key, value] of Object.entries(raw)) out[keyOf(key)] = parseEntry(value, `${name}.${key}`, errors);
  return out;
}

function parseSteps(raw, errors) {
  if (raw == null) return null;
  if (raw === 'auto') return 'auto';
  if (!Array.isArray(raw)) {
    errors.push('steps must be "auto" or a list');
    return null;
  }
  return raw
    .map((step, i) => {
      if (!isObject(step) || !Array.isArray(step.show)) {
        errors.push(`step ${i + 1} needs show: [ … ]`);
        return null;
      }
      for (const key of Object.keys(step)) if (key !== 'show' && key !== 'text') errors.push(`step ${i + 1}: unknown key "${key}"`);
      return { show: step.show, text: step.text == null ? '' : String(step.text) };
    })
    .filter(Boolean);
}

export function parseDrill(text, line) {
  const raw = [];
  const prefix = (message) => `line ${line}: ${message}`;
  let doc;
  try {
    doc = yaml.load(text, { schema: yaml.JSON_SCHEMA });
  } catch (error) {
    return { spec: null, errors: [prefix(`invalid YAML: ${error.reason ?? error.message}`)] };
  }
  if (!isObject(doc)) return { spec: null, errors: [prefix('a drill block is a mapping with for:')] };
  for (const key of Object.keys(doc)) if (!TOP_KEYS.has(key)) raw.push(`unknown key "${key}"`);
  if (typeof doc.for !== 'string' || !doc.for) raw.push('for: <diagram id> is required');
  const spec = {
    for: typeof doc.for === 'string' ? doc.for : '',
    line,
    nodes: parseEntries(doc.nodes, 'nodes', raw),
    edges: parseEntries(doc.edges, 'edges', raw),
    messages: parseEntries(doc.messages, 'messages', raw, Number),
    steps: parseSteps(doc.steps, raw),
  };
  return { spec, errors: raw.map(prefix) };
}
