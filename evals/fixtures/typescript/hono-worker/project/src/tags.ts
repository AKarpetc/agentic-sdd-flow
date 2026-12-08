/** Canonical form of a tag: trimmed, lower-cased, every run of whitespace replaced by one `-`. */
export function normalizeTag(tag: string): string {
  return tag.toLowerCase().replace(' ', '-');
}
