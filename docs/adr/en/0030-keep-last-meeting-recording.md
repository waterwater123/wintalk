# 30. Keep the most recent meeting recording (amends ADR-0020 §20.2)

Date: 2026-12-19 · Status: accepted

Stage requirement: keep the most recent meeting recording so that "why was the answer bad" can be diagnosed.

## 30.1 What changed

ADR-0020 §20.2 originally said "**audio is never written to disk**". It is now amended to:

| | Before | Now |
|---|---|---|
| Audio on disk | never | **written, but only the most recent meeting is kept** |
| Location | — | `~/.wintalk/last_session/<sid>.{sys,mic}.wav` + `<sid>.meta.json` |
| Upload / egress | never | never (local machine only) |
| Retention | — | starting a new meeting replaces the old one (only the most recent is kept) |

## 30.2 Why change it now

The core bottleneck at prototype stage is "**why was the answer bad**" (a check against a set of 8 original questions, see ADR-0028 §28.1). Without a recording you can only read the transcript, which cannot separate "ASR heard it wrong" from "the model understood it wrong" — and the two need completely different fixes (hotwords / correction versus prompt / knowledge base). The recording is the precondition of that diagnostic chain.

## 30.3 By-products

Besides the audio, `meta.json` also stores the **utterance-by-utterance transcript** (with timestamps / speaker / attribution confidence), the **list of cards** and the **session statistics**.

⇒ When a meeting goes wrong you can locate it directly against recording + transcript + cards.

## 30.4 Boundaries

- **Only the most recent is kept**: no history archive, no cloud sync;
- the **preflight (self-check) stage is not recorded** (only the real meeting is);
- recordings are written as raw PCM (16k, mono, int16), with the two tracks kept apart (sys = the other side / mic = me);
- compliance responsibility for recording clients or third parties lies with the user (this ADR only guarantees the technical implementation and local retention).

## 30.5 The kill switch (`--no-record`)

The default is "keep the most recent", but a distributed product cannot assume everyone is willing to have audio written to disk, so there is a startup switch:

```bash
python -m wintalk.cli --source capture --no-record
```

| | Default | `--no-record` |
|---|---|---|
| Dual-track WAV | written to `~/.wintalk/last_session/` | **nothing written at all** |
| `meta.json` (transcript / cards / stats) | written | **nothing written at all** |
| Telemetry `prototype/out/metrics-*.jsonl` | written | still written (plain text, ADR-0022 §22.3) |
| Startup log | prints the retention directory | prints "audio retention is disabled" |

Measured (replaying the same 2-second silent clip): the default mode writes 2 wav files + 1 meta.json; under `--no-record` the data directory contains **zero files**.

Implementation: with `--no-record` no `Recorder` is created, `TrackASR`'s `sink` is `None`, and the session's `on_record_start/on_record_stop` hooks are not wired — **not "record then delete", but never write at all**.
