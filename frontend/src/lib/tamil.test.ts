import { describe, expect, it } from 'vitest';
import { splitScriptRuns } from './tamil';

describe('splitScriptRuns', () => {
  it('handles pure English and pure Tamil', () => {
    expect(splitScriptRuns('hello world')).toEqual([{ text: 'hello world', isTamil: false }]);
    expect(splitScriptRuns('வணக்கம் நண்பா')).toEqual([{ text: 'வணக்கம் நண்பா', isTamil: true }]);
  });

  it('splits mixed Tanglish text into Latin and Tamil runs', () => {
    expect(splitScriptRuns('dei நலமா bro?')).toEqual([
      { text: 'dei ', isTamil: false },
      { text: 'நலமா', isTamil: true },
      { text: ' bro?', isTamil: false },
    ]);
  });

  it('returns empty array for empty string', () => {
    expect(splitScriptRuns('')).toEqual([]);
  });
});
