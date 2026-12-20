# 26. Voiceprint gating fixes (three states + duration-adaptive thresholds + a profile library)

Date: 2026-12-19 · Status: accepted (driven by three rounds of usage feedback: ① "the thing labelled as environment was also me" ② "is the voiceprint accurate enough to identify me" ③ "store voiceprints persistently, pick one before a meeting, at most 3")

## 26.1 Feedback and root causes

Symptoms: **"there is stuff here I did not say, can you tell them apart"**, **"question 1, the thing recognised as environment was also me"**.

There are two layers of root cause, both measured:

1. **A fixed threshold of 0.45 kills short utterances.** Same-speaker similarity **decays with segment length** (CAM++ cosine on this machine): `3s=0.694 / 2s=0.468 / 1.5s=0.349 / 1.0s=0.238 / 0.7s=0.304`; different people `0.099`. In a meeting there are many short turns ("mm", "right", "anything else?") in the 1–2s range, and the fixed threshold labels them "environment sound".
2. **The model was never loaded at all.** `modelscope 1.40.3` removed `speaker_verification_pipeline`, so `pipeline(task=Tasks.speaker_verification)` raises `KeyError: 'speaker-verification'` ⇒ `vp=None` in the service and the gate fails silently — exactly the "invisible failure" ADR-0020 §20.5 says to avoid.

## 26.2 Fixes

- **Three states**: `me / me (unconfirmed) / environment sound`. Low confidence **no longer goes straight to "environment sound"** (better to label "me (unconfirmed)" than to label the user as somebody else).
- **Duration-adaptive thresholds**: `dur≥3s→hi .55` / `≥2s→.38` / `≥1.2s→.26` / `≥0.8s→.18` / otherwise `.15`; `lo ≈ 0.6×hi`, all above the "different people" baseline of 0.099; anything with `dur<0.6s` is always "unconfirmed".
- **Model-loading fallback**: if the pipeline fails, instantiate `SpeakerVerificationCAMPPlus` directly (the model class still lives in modelscope). Measured same speaker 0.667 / different people 0.067, unchanged from the old numbers ⇒ fixing the load path does not move the metrics.
- **Manual correction**: click the speaker label on a microphone-track turn in the left pane → choose "this is me / this is not me"; the correction is fed back (my sample → the current profile; not me → a negative sample), making later decisions more accurate.
- **Automatic feedback of high-confidence long turns** (`dur≥2.5s` and above threshold) → the template tracks your state as the meeting goes on.

## 26.3 Voiceprint profile library (at most 3)

Requirement: voiceprints are **stored persistently**, at most 3 profiles, and one is picked before a meeting as the current template.

- A profile is `{id, name, refs[]}`, stored at `~/.wintalk/voiceprints/profiles.json` (local machine only);
- "create and record" makes a profile, "append recording" adds to the current profile (samples more than 0.92 similar to an existing reference are skipped automatically), "select" switches the current template, "delete" removes one;
- **segments shorter than 1.5s do not enter the template** (at 1.0s the same speaker only reaches 0.238 — inherently unstable);
- decisions use **max over multiple references**, not "one averaged template" (an average gets dragged down by short segments).

## 26.4 Prompts changed from "covering sentence count" to "covering speaking states"

`ENROLL_PROMPTS` grew from 5 to 8 prompts, adding three **speaking states**: clarifying a follow-up / speaking slowly step by step / taking a position (you cannot decide for other people).

Reason: CAM++ consumes speaker features (timbre, pitch, rhythm), not phonemes; **speaking rate, emotion and interrogative intonation affect the embedding more than the sentence content does**.

## 26.5 Additional measurements (2026-12-19, one 36-minute real meeting recording, material not committed)

Running the voiceprint evaluation over the two tracks of that real recording produced two facts that **have to be known**:

1. **The model itself separates fine**: on the official sample audio, same speaker 0.667 / different people 0.067.
2. **But in that meeting the microphone track and the system track contained the same person's voice**: the voiceprint similarity of simultaneous dual-track speech was **0.774**; after building a template from 6 microphone-track segments, the "me" test segments scored 0.641 and the "other side" test segments 0.610 — **essentially inseparable**.
   ⇒ The cause is not the threshold but **the microphone picking up the other side's voice from the speaker**.
   ⇒ **In this scenario voiceprint cannot save you; wearing a headset is the fix** (ADR-0007 v3's conclusion confirmed on real material).
3. The length decay holds on real material as well (3s 0.64 / 2s 0.57 / 1.5s 0.53 / 1.0s 0.46 / 0.7s 0.36), consistent with the §26.1 curve ⇒ adaptive thresholds and three states are necessary, not a nicety.

## 26.6 Known boundaries (not promised)

- FAR/FRR in the single-mic far-field case still cannot be promised (ADR-0007 v3 stands); this ADR only changes the cost of a mistake from "the user labelled as environment sound" to "labelled unconfirmed + one-click correction".
- Coverage of speaking rate / emotion can only be improved by recording a few more profiles and appending recordings; it **cannot be improved by reading from a script** (ADR-0018 §18.3);
- **in a speakerphone scenario (the other side's voice enters the mic through the speaker) the microphone-track gate is fundamentally unable to tell "me" from "them"** (measured in §26.5) ⇒ the product line must be "wear a headset to be sure of attribution", not "voiceprint solves it".

## Notes (2026-12-20)

- The thresholds above were calibrated on the synthetic/short-sample regime. A fresh measurement on a 36-minute real recording (2026-12-20, material not committed) gives the length-stability curve `1.0s → 0.440 / 1.5s → 0.567 / 2.0s → 0.663 / 3.0s → 0.781 / 5.0s → 0.897` (two windows of the *same* utterance compared), and a channel penalty: a template recorded on a different device scores 0.153 against the same person's meeting segments versus 0.876 for a same-channel template (discrimination margin +0.054 versus +0.33). See `docs/adr/0018` §18.6.
- Consequently `MIN_DECIDE_DUR` was raised from 0.6s to 1.5s, and `VAD_MAX_SPEECH` from 20.0s to 5.0s.
