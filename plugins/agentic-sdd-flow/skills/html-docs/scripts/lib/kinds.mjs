export const KINDS = Object.freeze(['service', 'component', 'store', 'queue', 'event', 'external', 'actor', 'job']);
export const IDEA = 'idea';

const KNOWN = new Set([...KINDS, IDEA]);
const SHAPES = ':is(rect, path, polygon, circle, ellipse)';

const LABELS = {
  ru: {
    service: 'сервис',
    component: 'компонент',
    store: 'хранилище',
    queue: 'очередь',
    event: 'событие',
    external: 'внешняя система',
    actor: 'актор',
    job: 'джоба',
    idea: 'идея',
    sync: 'синхронный вызов',
    async: 'асинхронное сообщение',
  },
  en: {
    service: 'service',
    component: 'component',
    store: 'store',
    queue: 'queue',
    event: 'event',
    external: 'external system',
    actor: 'actor',
    job: 'job',
    idea: 'idea',
    sync: 'sync call',
    async: 'async message',
  },
};

const kindRule = (kind) =>
  `.diagram-stage svg [data-kind~="${kind}"] ${SHAPES}, .diagram-legend [data-kind="${kind}"] ` +
  `{ fill: var(--kind-${kind}-fill) !important; stroke: var(--kind-${kind}-stroke) !important; background: var(--kind-${kind}-fill); border-color: var(--kind-${kind}-stroke); }\n` +
  `.diagram-stage svg [data-kind~="${kind}"] :is(text, tspan) { fill: var(--kind-${kind}-text) !important; }\n` +
  `.diagram-stage svg [data-kind~="${kind}"] :is(.nodeLabel, span, p, div) { color: var(--kind-${kind}-text) !important; }\n`;

export const KIND_CSS =
  KINDS.map(kindRule).join('') +
  `.diagram-stage svg [data-kind~="${IDEA}"] ${SHAPES}, .diagram-legend [data-kind="${IDEA}"] { stroke-dasharray: 6 4 !important; border-style: dashed !important; }\n`;

export function checkKinds(model) {
  const defined = new Set(model.definedClasses);
  const errors = [];
  for (const node of model.nodes) {
    for (const cls of node.classes ?? []) {
      if (!KNOWN.has(cls) && !defined.has(cls)) errors.push(`unknown element kind "${cls}" on node ${node.key}`);
    }
  }
  return errors;
}

export function renderLegend(model, lang) {
  if (model.type === 'other') return '';
  const used = new Set(model.nodes.flatMap((n) => n.kinds));
  if (!used.size) return '';
  const labels = LABELS[lang] ?? LABELS.ru;
  const items = [...KINDS, IDEA]
    .filter((k) => used.has(k))
    .map((k) => `<span class="legend-item"><span class="legend-swatch" data-kind="${k}"></span>${labels[k]}</span>`);
  const styles = new Set(model.edges.map((e) => e.style));
  if (styles.has('solid') || styles.has('thick')) items.push(`<span class="legend-item"><span class="legend-line legend-sync"></span>${labels.sync}</span>`);
  if (styles.has('dotted')) items.push(`<span class="legend-item"><span class="legend-line legend-async"></span>${labels.async}</span>`);
  return `<div class="diagram-legend">${items.join('')}</div>`;
}
