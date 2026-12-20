# 3. Python core + Swift audio helper (not pure Swift, not pure Python)

Date: 2026-12-18 · Status: accepted

## Background
The core language has to be chosen between "real-time audio framework capability" and "model iteration speed". Measured on this machine:

- Apple `SpeechTranscriber` (zh_CN installed, streaming supported) **exists only inside `Speech.swiftmodule`**: the SDK's `Speech.framework/Headers/` contains only the older `SFSpeechRecognizer`, `grep SpeechTranscriber Headers/*` returns 0 hits, and the framework exports no ObjC modulemap → **Swift-only; Python/TS cannot call it directly**.
- The reverse does not hold: `sherpa-onnx` (online Chinese ASR plus the speaker-embedding `SpeakerEmbeddingExtractor`/`OnlineRecognizer`) **imports directly** under this machine's Python 3.13, and has no official SwiftPM package (C FFI only).
- Local model iteration (FR-3 question detection / FR-8 rebuttals) depends on torch 2.9 + transformers 5.5 + mlx 0.31 + modelscope, all already present in the system Python; measured Qwen3-1.7B generates 23.6 tok/s and FunASR runs at RTF 0.09.
- The real knowledge-base material is a local directory of 240 xlsx + 162 pptx; `openpyxl 3.9` / `python-pptx 1.0` are installed and there is no workable pptx parsing on the TS side.
- This machine's TypeScript inventory (6010 ts/tsx files in the local working directory) is **98.3% inside node_modules** — only 43 files are first-party, so it is not a basis for the decision.

## Decision

- **Python core**: question detection, rebuttals, knowledge base, stance-aware answers, post-meeting summary, UI (pywebview).
- **Swift audio helper, ~600–1000 lines**: CoreAudio tap (system audio, measured status 0) + `AVAudioEngine` microphone + `SpeechTranscriber` zh_CN + sherpa-onnx voiceprint, emitting timestamped transcript events as NDJSON.
- The inter-process seam follows an already-validated approach (cuecard's `listen.py` relays the Swift helper over NDJSON).

## Consequences

- Two build artifacts must be maintained; cross-process timestamp alignment is a known error-prone point, so the clock must be unified on the helper side.
- NFR-5 resident memory is shared by two processes, and the Python side can load models lazily.
- Rejects pure Swift: iterating the differentiating features (FR-3/FR-8) would cost about 3× more, and xlsx/pptx parsing would have to be hand-written.
- Rejects pure Python: gives up the zh_CN end-to-end streaming ASR that was already installed and working on this machine.
