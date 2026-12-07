import fs from 'node:fs';
import path from 'node:path';

const SUFFIX = /\.(en|ru)\.md$/i;

// A `.en.md` / `.ru.md` suffix names the page's language; a bare `.md` takes the repository default.
export const langOf = (mdPath, defaultLang = 'ru') => (SUFFIX.exec(mdPath)?.[1].toLowerCase() ?? defaultLang);

// Candidate paths of the page's other-language twin, most specific first. A bare `.md` is a twin only when
// the repository default is the other language.
export function counterpartOf(mdPath, defaultLang = 'ru') {
  const other = langOf(mdPath, defaultLang) === 'en' ? 'ru' : 'en';
  if (!SUFFIX.test(mdPath)) return [`${mdPath.slice(0, -3)}.${other}.md`];
  const base = mdPath.replace(SUFFIX, '');
  return other === defaultLang ? [`${base}.${other}.md`, `${base}.md`] : [`${base}.${other}.md`];
}

export function readDocsLang(repoRoot) {
  if (process.env.HTML_DOCS_LANG) return process.env.HTML_DOCS_LANG;
  try {
    const config = JSON.parse(fs.readFileSync(path.join(repoRoot, '.claude', 'agentic-sdd-flow.json'), 'utf8'));
    return typeof config.docsLang === 'string' && config.docsLang ? config.docsLang : 'ru';
  } catch {
    return 'ru';
  }
}
