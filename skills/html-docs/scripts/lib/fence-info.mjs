const TOKEN = /([\w-]+)="([^"]*)"|([\w-]+)=(\S+)|(\S+)/g;

export function parseFenceInfo(info) {
  const result = { lang: '', id: null, title: null, drillOnly: false };
  let first = true;
  for (const [, qKey, qValue, key, value, bare] of String(info ?? '').trim().matchAll(TOKEN)) {
    if (first && bare) {
      result.lang = bare.toLowerCase();
      first = false;
      continue;
    }
    first = false;
    const k = qKey ?? key;
    const v = qValue ?? value;
    if (k === 'id') result.id = v;
    else if (k === 'title') result.title = v;
    else if (bare === 'drill-only') result.drillOnly = true;
  }
  return result;
}
