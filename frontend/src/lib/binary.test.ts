import { describe, expect, it } from 'vitest';
import { packKeyframeJpeg, packMicPcm16, packTtsPcm16, turnIdHash, unpackBinaryFrame } from './binary';
import { BinaryTag } from '@/types/protocol.gen';

describe('binary frame pack/unpack', () => {
  it('packs and unpacks 0x01 mic PCM16', () => {
    const payload = new Uint8Array([1, 2, 3, 4, 5, 6]).buffer;
    const packed = packMicPcm16(42, payload);
    expect(packed.byteLength).toBe(9 + 6);
    const frame = unpackBinaryFrame(packed);
    expect(frame.tag).toBe(BinaryTag.MIC_PCM16);
    expect(frame.seq).toBe(42n);
    expect(frame.turnHash).toBeNull();
    expect(new Uint8Array(frame.payload)).toEqual(new Uint8Array([1, 2, 3, 4, 5, 6]));
  });

  it('packs and unpacks 0x02 TTS PCM16 with turn_id hash', () => {
    const th = turnIdHash('turn-abc-123');
    const payload = new Uint8Array([10, 20, 30, 40]).buffer;
    const packed = packTtsPcm16(999, th, payload);
    expect(packed.byteLength).toBe(13 + 4);
    const frame = unpackBinaryFrame(packed);
    expect(frame.tag).toBe(BinaryTag.TTS_PCM16);
    expect(frame.seq).toBe(999n);
    expect(frame.turnHash).toBe(th);
    expect(new Uint8Array(frame.payload)).toEqual(new Uint8Array([10, 20, 30, 40]));
  });

  it('packs and unpacks 0x03 keyframe JPEG', () => {
    const payload = new Uint8Array([0xff, 0xd8, 0xff, 0xe0]).buffer;
    const packed = packKeyframeJpeg(7, payload);
    const frame = unpackBinaryFrame(packed);
    expect(frame.tag).toBe(BinaryTag.KEYFRAME_JPEG);
    expect(frame.seq).toBe(7n);
    expect(frame.turnHash).toBeNull();
  });

  it('rejects short or unknown frames', () => {
    expect(() => unpackBinaryFrame(new ArrayBuffer(4))).toThrow();
    const bad = new ArrayBuffer(10);
    new DataView(bad).setUint8(0, 0x7f);
    expect(() => unpackBinaryFrame(bad)).toThrow();
  });
});
