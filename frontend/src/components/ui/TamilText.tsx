import { splitScriptRuns } from '@/lib/tamil';

export interface TamilTextProps {
  text: string;
  className?: string;
}

export function TamilText({ text, className }: TamilTextProps) {
  const segments = splitScriptRuns(text);
  return (
    <span className={className}>
      {segments.map((seg, idx) =>
        seg.isTamil ? (
          <span key={idx} lang="ta">
            {seg.text}
          </span>
        ) : (
          <span key={idx}>{seg.text}</span>
        )
      )}
    </span>
  );
}
