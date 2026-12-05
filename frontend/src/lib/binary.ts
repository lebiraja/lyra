import { BinaryTag, type BinaryTagValue } from '@/types/protocol.gen';

const HEADER_BASE_LEN = 9; // byte 0: tag, bytes 1-8: uint64 seq
const HEADER_TTS_LEN = 13; // + bytes 9-12: uint32 turn_id hash

export interface UnpackedBinaryFrame {
  tag: BinaryTagValue;
  seq: bigint;
  turnHash: number | null;
  payload: ArrayBuffer;
}

/** Deterministic FNV-1a 32-bit hash matching backend/api/protocol.py:turn_id_hash. */
export function turnIdHash(turnId: string): number {
  let h = 0x811c9dc5;
  const bytes = new TextEncoder().encode(turnId);
  for (let i = 0; i < bytes.length; i++) {
    h ^= bytes[i];
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

function packBase(tag: BinaryTagValue, seq: number | bigint, payload: ArrayBuffer): ArrayBuffer {
  const buf = new ArrayBuffer(HEADER_BASE_LEN + payload.byteLength);
  const view = new DataView(buf);
  view.setUint8(0, tag);
  view.setBigUint64(1, BigInt(seq), false);
  new Uint8Array(buf, HEADER_BASE_LEN).set(new Uint8Array(payload));
  return buf;
}

export function packMicPcm16(seq: number | bigint, pcm: ArrayBuffer): ArrayBuffer {
  return packBase(BinaryTag.MIC_PCM16, seq, pcm);
}

export function packKeyframeJpeg(seq: number | bigint, jpeg: ArrayBuffer): ArrayBuffer {
  return packBase(BinaryTag.KEYFRAME_JPEG, seq, jpeg);
}

export function packTtsPcm16(
  seq: number | bigint,
  turnHash: number,
  pcm: ArrayBuffer
): ArrayBuffer {
  const buf = new ArrayBuffer(HEADER_TTS_LEN + pcm.byteLength);
  const view = new DataView(buf);
  view.setUint8(0, BinaryTag.TTS_PCM16);
  view.setBigUint64(1, BigInt(seq), false);
  view.setUint32(9, turnHash >>> 0, false);
  new Uint8Array(buf, HEADER_TTS_LEN).set(new Uint8Array(pcm));
  return buf;
}

export function unpackBinaryFrame(data: ArrayBuffer): UnpackedBinaryFrame {
  if (data.byteLength < HEADER_BASE_LEN) {
    throw new Error(`Binary frame too short: ${data.byteLength} bytes`);
  }
  const view = new DataView(data);
  const tag = view.getUint8(0);
  const seq = view.getBigUint64(1, false);

  if (tag === BinaryTag.TTS_PCM16) {
    if (data.byteLength < HEADER_TTS_LEN) {
      throw new Error(`TTS_PCM16 frame too short: ${data.byteLength} bytes`);
    }
    const turnHash = view.getUint32(9, false);
    const payload = data.slice(HEADER_TTS_LEN);
    return { tag, seq, turnHash, payload };
  }

  if (tag === BinaryTag.MIC_PCM16 || tag === BinaryTag.KEYFRAME_JPEG) {
    const payload = data.slice(HEADER_BASE_LEN);
    return { tag, seq, turnHash: null, payload };
  }

  throw new Error(`Unknown binary frame tag: 0x${tag.toString(16)}`);
}
