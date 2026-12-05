import { useCallback, useState } from 'react';
import type { RequestKeyframeMessage } from '@/types/protocol.gen';

export interface KeyframeController {
  lastShutterAt: number | null;
  handleRequestKeyframe: (req: RequestKeyframeMessage) => Promise<void>;
}

export function useKeyframe(
  captureKeyframe: () => Promise<ArrayBuffer | null>,
  sendKeyframe: (jpeg: ArrayBuffer) => void
): KeyframeController {
  const [lastShutterAt, setLastShutterAt] = useState<number | null>(null);

  const handleRequestKeyframe = useCallback(
    async (_req: RequestKeyframeMessage) => {
      const jpeg = await captureKeyframe();
      if (jpeg) {
        setLastShutterAt(Date.now());
        sendKeyframe(jpeg);
      }
    },
    [captureKeyframe, sendKeyframe]
  );

  return { lastShutterAt, handleRequestKeyframe };
}
