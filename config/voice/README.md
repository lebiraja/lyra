# Lyra Voice Embedding (`config/voice/lyra.pt`)

Lyra uses a single fixed voice identity (D-11, D-47) stored as a MioCodec
`global_embedding` tensor at `config/voice/lyra.pt`.

## How to generate `lyra.pt`

1. Choose a clean 10–30 s female Indian English/Tamil reference clip (WAV,
   24 kHz mono, no background music or reverb) that you are licensed to use
   (e.g. an Indic-Mio sample or a custom recording).
2. Run the MioCodec speaker encoder once on the host or inside the `tts`
   container:

   ```python
   import soundfile as sf
   import torch
   from miocodec import MioCodec  # model: Aratako/MioCodec-25Hz-24kHz

   audio, sr = sf.read("reference_clip.wav", dtype="float32")
   codec = MioCodec.from_pretrained("models/tts/miocodec").cuda().eval()
   with torch.no_grad():
       global_emb = codec.encode_global(torch.from_numpy(audio).cuda(), sr)
   torch.save(global_emb.cpu(), "config/voice/lyra.pt")
   ```

3. Verify with `GET /health` (`voice_loaded: true`) and Gate G3 listening.
