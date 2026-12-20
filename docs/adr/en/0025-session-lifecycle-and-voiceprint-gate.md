# 25. Repeatable session lifecycle, voiceprint gating on the microphone track, a sound self-check before starting

Date: 2026-12-19 · Status: accepted (three revisions driven by usage feedback)

## 25.1 Sessions can be started and stopped repeatedly; "stop" means really stopped

Symptom: **"once stopped it cannot be started again"**, and **it keeps recording after stopping** (the left pane keeps growing in the `stopped` state).

Root cause: in v0.2 the capture child process was killed when the main loop ended; as soon as a session stopped, the service exited, while turns were still being pushed to the UI.

Revisions:

- **The service stays resident and sessions can be started repeatedly**: `idle → running → stopped → running …`; the capture process **starts and stops with the session** (stopping is a real stop: the microphone is released and the tap is torn down; the next start takes about 0.3s).
- **Turns received while neither in a meeting nor in preflight are discarded** (not shown in the UI, not added to the minutes, not written to telemetry).
- The state machine drives the UI by events: after "stop" the button becomes "start meeting" and both panes are cleared.
- Preflight mode is independent of the session: the capture is brought up temporarily for the self-check and withdrawn when the self-check ends with no session running.

## 25.2 Voiceprint gating on the microphone track ("this here is not me talking")

Symptom: the "me" entries in the left pane contain **content clearly not said by the user** (outside broadcasts / ambient sound picked up through the speaker).

Revision: **the microphone track is no longer treated as "me" unconditionally.**

- Use 3D-Speaker **CAM++** to compute a voiceprint for every utterance and compare it against "my voiceprint template" by cosine similarity;
- below the threshold → label **"environment sound"** and **exclude it from the body of the minutes** (it is not meeting content);
- measured separation (this machine, 2026-12-19): same speaker two segments **0.694** / different people **0.099** / real human vs TTS **-0.090** ⇒ threshold **0.45**;
- with no voiceprint enrolled **no filtering is applied** (prefer labelling "me (unverified)") and the UI asks for a template first;
- this is ADR-0019 ("telling me from the other side first") realised in the dual-track case, and it is what ADR-0018 (S7 voiceprint enrollment) is for.

## 25.3 A sound self-check before starting (requirement: manual start + testable sound before the meeting)

New "test sound" panel:

- two **live level meters** (system audio = the other side / microphone = me), from the RMS the capture helper reports per block;
- a plain explanation of what each track will receive, and **why the microphone track contains things you did not say** (speakerphone / ambient sound);
- **"record my voice (15 seconds)"**: records a sample of your voice to build the voiceprint template, after which non-matching sound is automatically labelled "environment sound";
- **prompt entry**: five built-in prompts covering phonemes and terminology (selectable), **plus your own frequently used phrases** (stored server-side and kept across sessions);
- one click on "start meeting" when the self-check finishes.

## 25.4 Button feedback and a draggable splitter

- every button click has **explicit feedback**: in progress (greyed out + a spinner feel), success (green outline + toast), failure (red outline + toast); key actions additionally write a line of text inside the panel;
- the left and right panes can be **resized with a draggable splitter**, double-click resets to 50/50 (ADR-0023 §22.4: an adjustable implementation choice, not a decision).

## 25.5 Implementation defects fixed along the way

| Defect | Symptom | Fix |
|---|---|---|
| `self.missed` list shadowed a method of the same name | Service crashed on startup | Attribute renamed to `missed_recs` |
| `Session.minimal` was missing | `/state` raised AttributeError | Attribute added + `set_minimal()` |
| Automatic `session.start()` at startup ran before the capture hooks were wired | State = running but nothing was captured | Start in **idle**; a human clicks "start meeting" |
| `/prompts` endpoint was placed in the POST branch | GET returned 404 | Moved to the GET branch |
| `ENROLL_PROMPTS` was not imported | `/prompts` returned 500 | Import added |
