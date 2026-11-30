# Bundled models

## `silero_vad.onnx`

- Source: `silero-vad` 6.3 wheel (`silero_vad/data/silero_vad.onnx`), downloaded from the Aliyun PyPI mirror.
- Model: Silero VAD, 16 kHz, opset 16 ONNX export.
- SHA256: `f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31`
- Size: 2,204,103 bytes
- License: MIT. The original license text is in `LICENSE.silero-vad`.
- Inputs: `input` float32 dynamic shape (the wrapper sends 64 context + 512 new samples = 576 samples per 32 ms step at 16 kHz), `state` (2, 1, 128) float32, `sr` int64 scalar.
- Outputs: `output` (1, 1) speech probability, `stateN` (2, 1, 128) next state.

The wrapper lives in `storyforge/vad.py`; it uses `onnxruntime` only and never imports torch.