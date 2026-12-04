import { Button } from '@/components/ui/Button';
import { VoiceLineCanvas } from '@/components/VoiceLineCanvas';

export interface ArrivalScreenProps {
  onStart: (opts: { camera: boolean }) => void;
}

export function ArrivalScreen({ onStart }: ArrivalScreenProps) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center px-6 text-center">
      <h1 className="font-serif text-4xl font-normal tracking-tight text-ink sm:text-5xl">
        Lyra
      </h1>

      <div className="my-10 w-full max-w-md">
        <VoiceLineCanvas state="idle" micAnalyser={null} ttsAnalyser={null} />
      </div>

      <div className="flex flex-wrap items-center justify-center gap-3">
        <Button variant="ember" onClick={() => onStart({ camera: false })}>
          talk
        </Button>
        <Button variant="outline" onClick={() => onStart({ camera: true })}>
          talk + see me
        </Button>
      </div>

      <p className="mt-6 max-w-md text-xs text-ink-faint">
        brain runs through an API in POC mode; audio and pixels never leave this laptop.
      </p>
    </div>
  );
}
