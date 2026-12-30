# WinTalk

**Win this conversation.** A real-time conversation copilot: it follows what the other side is saying, notices when they are questioning or asking *you*, finds the gaps in their argument, and hands you an evidence-backed answer plus wording you can say out loud.

The name, in one line: **win the conversation**.

> Language: [简体中文](README.md) · **English**

## Interface

▶ **[Try it in 60 seconds (nothing to install, right in your browser)](https://waterwater123.github.io/wintalk/demo/)**

**The second you get put on the spot, it takes the other side's words apart and hands you an answer you can read aloud.**

38-second live capture: the other side pushes back → answer cards pop up (① an opener to read aloud, ② a script to keep going; stance / points / flaw tucked under "for reference").

![demo](docs/assets/demo.gif)

▶ [Full demo video with audio (38s)](https://github.com/waterwater123/wintalk/releases/download/v1.1.1/wintalk-demo-en.mp4)

| Transcript stream (left) · who said what | Answer cards (right) · suggested answers and gaps |
|---|---|
| ![transcript](docs/assets/shot-01-transcript.png) | ![cards](docs/assets/shot-02-cards.png) |

| Pre-meeting prep · topics / materials / knowledge base / hotwords |
|---|
| ![prep](docs/assets/shot-03-prep.png) |

> The screenshots above come from a **synthetic-audio demo** (dialogue generated with system TTS; it contains no real meeting content, client names or price quotes).
> See [docs/assets/README.md](docs/assets/README.md) (Chinese) to reproduce them.

---

## What it is

**Never be caught speechless when someone puts you on the spot.**

WinTalk is your **real-time conversation copilot**: when the other side challenges you, presses you, or lays a trap, it hands you — live, in the right pane —

- **An answer you can read aloud**: an opener plus a follow-up line, no improvising;
- **Ammunition to push back**: it catches the flaw in their argument and gives you the rebuttal / follow-up;
- **Your own cards**: answers grounded in your project and materials, constrained to what your résumé supports — not generic definitions.

You just talk normally; it makes sure you **can field it, answer it, and win it**. Live answering is the core; post-meeting minutes on demand.

## Four typical scenarios

| Scenario | What it does for you |
|---|---|
| **Interviews** | Instant answer skeletons for technical questions, constrained to what your résumé actually supports |
| **Reviews / defenses** | Catches the link where a reviewer's evidence fails to support their claim, and gives you the follow-up phrasing |
| **Bids / negotiations** | When the other side changes their story or contradicts themselves, it produces verbatim evidence with timestamps |
| **Arguments / debates** | Detects category errors, broken causality and a shifted burden of proof, and gives you the rebuttal |

## Quick start

**Requirements**

- macOS (uses the CoreAudio Process Tap for system audio and AVAudioEngine for the microphone; **no other platform is supported**)
- Python 3.11+
- Microphone permission (the system prompt appears on first run)
- Network access (in-meeting answers go to a cloud model by default)

**1. Install dependencies**

```bash
cd prototype
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Tested environment: Python 3.11.14 on macOS (Apple Silicon); versions are pinned in `requirements.txt`.
`modelscope / torch / torchaudio` are only used by the voiceprint path — skip them if you do not need speaker attribution, and start with `--no-voiceprint`.
> Two gotchas in the voiceprint dependencies: `torch` and `torchaudio` must match (`torchaudio` is frozen at 2.11.1 → `torch==2.11.0`), and `modelscope` 1.40.3 does not declare its `addict` dependency. `requirements.txt` now pins a working combination — see `docs/adr/0018` §18.8.

**2. Get the ASR models** (about 1 GB, not committed)

The CLI's `--models` default is `./models` **relative to the current directory**, so run the following from inside `prototype/`:

```bash
cd prototype && mkdir -p models
curl -L -o models/silero_vad_v5.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad_v5.onnx
curl -L -o models/asr.tar.bz2 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-paraformer-bilingual-zh-en.tar.bz2
tar -xjf models/asr.tar.bz2 -C models && rm models/asr.tar.bz2
```

Both links come from the `asr-models` release of k2-fsa/sherpa-onnx and were verified to return 200 (VAD 2.3 MB, ASR 1047 MB).
After extraction the layout should be `models/sherpa-onnx-streaming-paraformer-bilingual-zh-en/{tokens.txt,encoder.int8.onnx,decoder.int8.onnx}`.

The speaker model (CAM++) needs no manual download: `modelscope` fetches it on first run and caches it under `~/.wintalk/models/cache`.

**3. Configure the API key**

`--keys` reads `keys.env` from the **current directory** by default (already in `.gitignore`; never commit it):

```bash
# prototype/keys.env
WIN_TALK_API_KEY=your DeepSeek API key
```

Lookup order: `WIN_TALK_API_KEY` in `keys.env` → the legacy variable name `KEY_DS` (kept for backward compatibility) → an environment variable of the same name.
You can also simply `export WIN_TALK_API_KEY=...`. With `--no-llm` you get transcription and speaker attribution only, no answer cards.

**4. Build the capture helper and start**

```bash
# still inside prototype/
swiftc -O swift/capture.swift -o swift/capture
python -m wintalk.cli --source capture --port 8765
# open http://127.0.0.1:8765/ in a browser
```

Replay a local audio file (does not occupy the microphone, convenient for debugging):

```bash
python -m wintalk.cli --source replay --file /path/to/your.wav --speed 10
```

### Web capture (zero-install on the meeting machine)

If the meeting machine can't install software or you lack admin rights, let it capture via the **browser** and use the Mac as the assistant:

```bash
cd prototype && .venv/bin/python -m wintalk.webcapture --port 9443 --http-port 8765
```

- The Mac side (client or browser) connects to `127.0.0.1:8765`. On the **meeting machine's browser**, open `https://<Mac LAN IP>:9443/capture` (self-signed cert: click "Advanced → proceed" the first time).
- **Pairing code**: the terminal prints a 6-digit code at startup. The capture page first shows a pairing screen — enter the code (or open `…/capture?code=<code>` directly). Only a paired device can capture; other LAN devices cannot read your meeting. The full assistant API stays bound to `127.0.0.1` only.
- **Windows meeting machine**: pick "Entire screen" and check "Share system audio" to get the counterpart's voice; the mic track is you. Both tracks stream to the Mac over the LAN.
- Same LAN required; allow 9443 / 8765 through the Mac firewall.

## How it works

```
system audio + microphone (Swift capture helper → NDJSON)
      ↓
VAD segmentation → streaming ASR (local paraformer, Chinese/English bilingual)
      ↓
incremental text (appears while they are still speaking, a median of 4.8s before the final result)
      ↓
term correction (repairs proper nouns chopped up by the segmenter)
      ↓
speaker attribution (voiceprint + three-state decision / online clustering in single-mic mode)
      ↓
does this need a response from me? (A/B cue gating + T1a/T1b/T2/T3 tiers)
      ↓
sources and evidence (S1 this conversation / S2 pre-loaded material / S3 general knowledge; E1–E5 evidence tiers)
      ↓
answer card (suggested answer + gap + phrasing, facts separated from strategy)
      ↓
post-meeting minutes + missed-cue checklist
```

## Key design decisions

**1. A/B cue gating.** A card pops only when the line explicitly targets you (tier A); implicit or group-directed lines are only flagged in the sidebar (tier B). False triggers have a hard budget.

**2. Tiered answers, and "empty output is a valid output".** `T1a` has a definite answer (including arithmetic consistency), `T1b` needs your stance, `T2` is an open question, `T3` does not require a response from you. When a line is judged T3 **the card is not produced at all** — staying silent can be the correct output.

**3. Evidence tiers E1–E5, and every rebuttal must quote verbatim.** E1 the other side contradicts themselves / E2 conflicts with our material / E3 conflicts with what you said earlier / E4 conflicts with external fact / E5 a structural flaw in the argument. Any output claiming "they are wrong" must carry **the original span + speaker + timestamp**; otherwise only question-style phrasing is permitted.

**4. Stance boundaries: strategic phrasing always leaves a trace.** Factual content requires a source; strategic or speculative content (how to concede, how to counter-question) is wrapped in `[square brackets]` so it stays visible alongside the facts.

**5. Two capture modes: dual-track vs single-mic.** When the other side's voice passes through this machine, use dual-track (the track *is* the identity, and it is the most accurate). When it does not (for example a phone on speaker), switch to single-mic: the voiceprint removes you, and the remaining segments are clustered online into "counterpart A/B/C". In single-mic mode the voiceprint only decides identity for segments of **at least 1.5 seconds** (shorter ones carry prosody rather than timbre) and such cards are labelled "attribution = voiceprint verdict".

## Privacy and data

- **Audio never leaves the machine.** There is no upload path for audio at all; the only network request in the code is `llm.py` sending **text** to the answer model.
- **By default only the most recent meeting recording is kept** (dual-track WAV + transcript + card metadata), so problems can be located afterwards; it is replaced when a new meeting starts.
- **Keep no recording at all:** start with `--no-record` and no audio file is written anywhere (verified: 0 files in the data directory in that mode).
- Voiceprint profiles, the term list, the pre-meeting material index and named speakers all live in `~/.wintalk/` — never uploaded, never committed.
- **Text does go to the cloud:** in-meeting transcripts and excerpts of your material are sent as prompts to the answer model (DeepSeek by default). If that is unacceptable, use `--no-llm` to turn answer cards off.
- This repository contains no real recordings, no real transcripts and no real names.

## Status and known limitations

- **v1.0.0-beta.1, usable but not a polished product:** one-click install script, but no disk image, no code signing, no auto-update.
- **macOS only:** the capture layer depends on CoreAudio / AVAudioEngine.
- **Network required:** answer cards are unavailable offline (transcription and attribution stay local).
- **Single-mic mode depends on the voiceprint:** in testing roughly **20% of the other side's questions are missed**, and those cards are labelled "attribution = voiceprint verdict". That figure comes from **one meeting with one female counterpart**; measured against a human transcript, segment length turns out to dominate (two windows of the same 1-second utterance only reach 0.44 similarity, 5 seconds reaches 0.90), and the enrollment template must be recorded with **the same microphone you actually speak into, in the same room** — a different channel drops the discrimination margin from 0.33 to 0.05 (see `docs/adr/0018`).
- **The transcript is rewritten as the speaker goes on:** the incremental text is a streaming-ASR intermediate, whose median similarity to the final text is **0.84** (not a verbatim prefix, especially for short segments). **The final text is the authoritative one**; the incremental text only buys time. `--no-partial` turns it off (saves roughly half the CPU).
- **ASR character agreement is about 83%**, measured against a human transcript of the same meeting. Term-list correction and the `[square brackets]` marking are largely patching that upstream gap.
- **The voiceprint dependencies must be version-matched:** `torchaudio` is frozen at 2.11.1 and requires `torch==2.11.0` (**there is no 2.11.1**); a torch/torchaudio version mismatch is a C++ ABI mismatch, which shows up as `Xbyak::Error` and an abort inside `libtorch_cpu` on `import torch`. `requirements.txt` now pins a working combination.
- **No ASR-side hotword biasing yet:** the current streaming model does not support context biasing, so it is replaced by local term-list correction plus injecting the terms into the answer model.
- **No local fallback answer model:** the local-LLM path measured as feasible but is not wired in.
- **Knowledge-base retrieval is keyword scoring**, not vector search.

## Contributing

```bash
git clone https://github.com/waterwater123/wintalk.git
cd wintalk/prototype && python -m wintalk.cli --source replay --file <your-audio>
```

Issues and PRs are welcome directly. Good places to start:

1. **Windows / Linux capture layer** (WASAPI loopback / PulseAudio monitor); the interface is already decoupled behind NDJSON events
2. **ASR-side hotword biasing** (swap in a model that supports context biasing, or constrain at decode time)
3. **Scenario presets** (a prompt set and thresholds each for interview / review / negotiation)
4. **An English UI and an English ASR path**
5. **Eval set and metrics:** turn coverage / time-to-first-token / attribution accuracy into a reproducible eval
6. **Unit tests:** three-state attribution, cluster merging, answer-card parsing
7. **Local fallback answer model** (offline scenarios)
8. **Better knowledge-base retrieval** (vector or hybrid recall)
9. **Docs and demo assets** (demo GIF, architecture diagram)

## License

MIT, see [LICENSE](LICENSE). Copyright holder: **waterwater123**.
For commercial or dual licensing, open an [issue](https://github.com/waterwater123/wintalk/issues/new).

## Community

Discussed on [LINUX DO](https://linux.do).

## Acknowledgements and references

- Meeting-Me (an MIT open-source meeting assistant) — reference for the capture / AEC layer; this project's code is independent and does not copy their implementation
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) — local streaming ASR and VAD
- [3D-Speaker / CAM++](https://github.com/alibaba-damo-academy/3D-Speaker) — speaker embedding model
- [Silero VAD](https://github.com/snakers4/silero-vad) — voice activity detection
- AVeriTeC / TrustNLP 2026 — reference for the capability ceiling of automated fact-checking (see `docs/adr/0004`)

Design decisions are in [docs/adr/](docs/adr/), terminology in [GLOSSARY.md](GLOSSARY.md) and measurements in [docs/benchmarks/](docs/benchmarks/) — **all of these are currently Chinese-only**; translation PRs are welcome.

Note: ADR number 0024 is not part of this repository, and no file in it references 0024.
