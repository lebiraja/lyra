export interface ScriptSegment {
  text: string;
  isTamil: boolean;
}

const TAMIL_RUN_RE = /([\u0B80-\u0BFF]+(?:\s+[\u0B80-\u0BFF]+)*)/g;

/** Split mixed English/Tanglish/Tamil text into script runs so Tamil gets lang="ta". */
export function splitScriptRuns(text: string): ScriptSegment[] {
  if (!text) return [];
  const out: ScriptSegment[] = [];
  let lastIndex = 0;
  for (const match of text.matchAll(TAMIL_RUN_RE)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      out.push({ text: text.slice(lastIndex, idx), isTamil: false });
    }
    out.push({ text: match[0], isTamil: true });
    lastIndex = idx + match[0].length;
  }
  if (lastIndex < text.length) {
    out.push({ text: text.slice(lastIndex), isTamil: false });
  }
  return out;
}
